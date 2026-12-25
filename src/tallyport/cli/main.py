# SPDX-License-Identifier: Apache-2.0
"""The console CLI (D10). It's a console build because MCP over stdio and `query`
need standard input and output.

    <cli> mcp                     the MCP server over stdio (MCP clients launch this)
    <cli> mcp-http                the MCP server over Streamable HTTP (the tray runs it)
    <cli> tray                    the Linux tray presence (SNI icon, dashboard on click)
    <cli> autostart enable|disable  the tray at login (XDG autostart folder, Linux)
    <cli> query "SQL" [...]       read-only SQL over the views (tallyport.reader.cli)
    <cli> describe [NAME]         what a view and its columns mean
    <cli> views                   the view names

File logging (scrubbed) is set up first (rule 19). In `mcp` mode, standard output
carries protocol messages only: `sys.stdout` is pointed at a sink before anything
else runs, and the protocol writes to the original stream's buffer (rule 24).
"""

from __future__ import annotations

import contextlib
import logging
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO, Final, TextIO

from tallyport.branding import Identity, identity
from tallyport.contracts.platform import SecretStore
from tallyport.mcp import child, data, stdio
from tallyport.mcp.server import build_server, reader_opener
from tallyport.reader import SqlReader, open_reader
from tallyport.reader import cli as reader_cli
from tallyport.secrets.logsetup import setup_logging

log = logging.getLogger(__name__)

EXIT_OK: Final = 0
EXIT_USAGE: Final = 64
EXIT_INTERNAL: Final = 70
READER_COMMANDS: Final = ("query", "describe", "views")


class _Sink:
    """Stands in for sys.stdout in mcp mode: stray writes are dropped and noted."""

    encoding = "utf-8"

    def __init__(self) -> None:
        self.noted = False

    def write(self, text: str) -> int:
        if text and not self.noted:
            self.noted = True
            log.warning("a stray write to standard output was dropped (MCP mode)")
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


def _usage(ident: Identity) -> str:
    prog = ident.exe_cli.removesuffix(".exe")
    return (
        f"usage: {prog} {{mcp,mcp-http,tray,autostart,query,describe,views}} ...\n"
        "  mcp                  serve the read-only MCP server over stdio\n"
        "  mcp-http             serve it over Streamable HTTP until stopped (the tray runs this)\n"
        "  tray                 the Linux tray presence: icon, dashboard on click, menu with Quit\n"
        "  autostart enable|disable  run the tray at login (XDG autostart folder, Linux)\n"
        '  query "SQL"          read-only SQL over the views (see query --help)\n'
        "  describe [NAME]      what a view and its columns mean\n"
        "  views                list the views\n"
    )


TRAY_POLL_S: Final = 0.25


def _run_tray(
    args: Sequence[str],
    *,
    ident: Identity,
    local_appdata: str | None,
    stop: threading.Event | None,
    err: TextIO,
) -> int:
    """The Linux tray presence: the MCP HTTP child plus an SNI tray icon.

    The icon opens the dashboard on click; the context menu's Quit item ends
    the tray, as do Ctrl+C, the quit signal file and the `stop` event.
    Windows keeps the wx tray (tallyport.ui): no SNI there.
    """
    if sys.platform != "linux":
        err.write("tray is Linux-only: on Windows the tray is the wx app (the ui module)\n")
        return EXIT_USAGE
    if args:
        err.write("tray takes no arguments\n")
        return EXIT_USAGE

    from tallyport.mcp import child as child_mod
    from tallyport.platform.linux import FileLock, state_dir
    from tallyport.platform.sni import JeepneyBus, TrayApp, TrayError
    from tallyport.ui.platform import QuitSignal

    lock = FileLock(state_dir(ident) / "tray.lock")
    if not lock.acquire():
        err.write("another tray is already running\n")
        return EXIT_OK
    stop_event = stop if stop is not None else threading.Event()
    quit_signal = QuitSignal(ident, create=True)
    bus = JeepneyBus()
    child = child_mod.HttpChild(ident=ident, local_appdata=local_appdata)

    def open_dashboard() -> None:
        port = child.port
        if port is None:
            log.warning("dashboard not up yet; click ignored")
            return
        import webbrowser

        webbrowser.open(f"http://127.0.0.1:{port}/")

    app = TrayApp(ident, bus=bus, on_activate=open_dashboard, on_quit=stop_event.set)

    def watch() -> None:
        """Mirror the child into the icon: Active/Passive and the dashboard URL."""
        applied: tuple[str | None, str] = (None, "")
        while not stop_event.is_set():
            if quit_signal.is_set():
                stop_event.set()
                return
            port = child.port
            status = "Active" if port is not None else "Passive"
            text = f"Dashboard: http://127.0.0.1:{port}/" if port is not None else "starting\u2026"
            if status != applied[0] or text != applied[1]:
                app.set_status(status)
                app.set_tooltip(ident.display_name, text)
                applied = (status, text)
            stop_event.wait(TRAY_POLL_S)

    import signal

    def _stop(signum: int, frame: object) -> None:
        stop_event.set()

    previous: dict[int, object] = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(ValueError, OSError):  # not the main thread: skip
            previous[sig] = signal.signal(sig, _stop)
    watcher = threading.Thread(target=watch, name="tray-watch", daemon=True)
    try:
        try:
            app.start()
        except TrayError as ex:
            log.error("tray could not start: %s", ex)
            return EXIT_INTERNAL
        child.start()
        watcher.start()
        log.info("tray running: click the icon for the dashboard")
        app.run(stop_event)
        return EXIT_OK
    finally:
        stop_event.set()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        child.stop()
        bus.close()
        lock.release()


def _run_autostart(
    args: Sequence[str],
    *,
    ident: Identity,
    directory: Path | None,
    out: TextIO,
    err: TextIO,
) -> int:
    """`autostart enable|disable`: the tray in the XDG autostart folder (Linux only).

    The entry runs `env PYTHONPATH=<src> <python> -m tallyport.cli tray`, the same
    command the tray runs by hand from a checkout, so nothing needs installing.
    """
    if sys.platform != "linux":
        err.write("autostart is Linux-only: on Windows the installer offers startup\n")
        return EXIT_USAGE
    if len(args) != 1 or args[0] not in ("enable", "disable"):
        err.write("usage: autostart enable|disable\n")
        return EXIT_USAGE
    from tallyport.platform import autostart

    if args[0] == "enable":
        path = autostart.enable(ident, directory=directory)
        out.write(f"the tray will start at login: {path}\n")
    elif autostart.disable(ident, directory=directory):
        out.write("removed the startup entry\n")
    else:
        out.write("no startup entry was installed\n")
    return EXIT_OK


def _default_store(ident: Identity) -> SecretStore:
    from tallyport.platform import make_secret_store  # platform import, kept late

    return make_secret_store(ident)


def main(
    argv: Sequence[str] | None = None,
    *,
    store: SecretStore | None = None,
    db_path: Path | None = None,
    ident: Identity | None = None,
    local_appdata: str | None = None,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    stop: threading.Event | None = None,
    autostart_dir: Path | None = None,
) -> int:
    ident = ident or identity()
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else ""
    real_stdout = sys.stdout
    if command == "mcp":
        protocol_out = stdout if stdout is not None else sys.stdout.buffer
        protocol_in = stdin if stdin is not None else sys.stdin.buffer
        real_stdout.flush()  # anything printed earlier goes out before the protocol
        sys.stdout = _Sink()  # nothing but protocol messages on the real stdout
    setup = setup_logging("cli", identity=ident, local_appdata=local_appdata)
    try:
        the_store = store if store is not None else _default_store(ident)
        if command == "mcp":
            if len(args) > 1:
                (err or sys.stderr).write("mcp takes no arguments\n")
                return EXIT_USAGE
            data.enable_heap_cap()  # this process serves MCP only (see data.enable_heap_cap)
            server = build_server(reader_opener(the_store, path=db_path, ident=ident), ident=ident)
            stdio.serve(server, protocol_in, protocol_out)
            return EXIT_OK
        if command == child.COMMAND:
            options = args[1:]
            instances = [
                a.removeprefix(child.INSTANCE) for a in options if a.startswith(child.INSTANCE)
            ]
            extra = [
                a for a in options if a != child.WATCH_STDIN and not a.startswith(child.INSTANCE)
            ]
            if (
                extra
                or len(instances) > 1
                or not all(i.isalnum() and len(i) <= 32 for i in instances)
            ):
                (err or sys.stderr).write(
                    f"{child.COMMAND} takes only {child.WATCH_STDIN} and {child.INSTANCE}ID\n"
                )
                return EXIT_USAGE
            watch = (stdin or sys.stdin.buffer) if child.WATCH_STDIN in args else None
            return child.run_http_child(
                the_store,
                db_path=db_path,
                ident=ident,
                local_appdata=local_appdata,
                watch=watch,
                stop=stop,
                instance=instances[0] if instances else "",
            )
        if command == "tray":
            return _run_tray(
                args[1:],
                ident=ident,
                local_appdata=local_appdata,
                stop=stop,
                err=err or sys.stderr,
            )
        if command == "autostart":
            return _run_autostart(
                args[1:],
                ident=ident,
                directory=autostart_dir,
                out=out or sys.stdout,
                err=err or sys.stderr,
            )
        if command in READER_COMMANDS:

            def factory() -> SqlReader:
                return open_reader(the_store, path=db_path, ident=ident)

            return reader_cli.main(args, factory, out=out, err=err)
        help_wanted = command in ("-h", "--help", "help")
        stream = (out or sys.stdout) if help_wanted else (err or sys.stderr)
        stream.write(_usage(ident))
        return EXIT_OK if help_wanted else EXIT_USAGE
    except Exception as ex:
        log.exception("cli %s failed", command[:16])
        (err or sys.stderr).write(f"internal error ({type(ex).__name__}); details in the log\n")
        return EXIT_INTERNAL
    finally:
        setup.restore()
        sys.stdout = real_stdout


if __name__ == "__main__":
    raise SystemExit(main())

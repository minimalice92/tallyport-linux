# SPDX-License-Identifier: Apache-2.0
"""The console CLI (D10). It's a console build because MCP over stdio and `query`
need standard input and output.

    <cli> mcp                     the MCP server over stdio (MCP clients launch this)
    <cli> mcp-http                the MCP server over Streamable HTTP (the tray runs it)
    <cli> tray                    the Linux tray presence (SNI icon, dashboard on click)
    <cli> autostart enable|disable  the tray at login (XDG autostart folder, Linux)
    <cli> menu-entry enable|disable  the window in the apps menu (XDG applications folder, Linux)
    <cli> keys status|set [...]     the Plaid keys in the secret store (prompts)
    <cli> notify SUMMARY [--body]   one desktop notification (Linux)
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
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import FrameType
from typing import Any, BinaryIO, Final, TextIO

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
_PACKAGE: Final = __name__.split(".", 1)[0]  # the package, never spelled out (child.py's rule)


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
        f"usage: {prog} {{mcp,mcp-http,tray,gui,autostart,menu-entry,"
        "keys,notify,query,describe,views}} ...\n"
        "  mcp                  serve the read-only MCP server over stdio\n"
        "  mcp-http             serve it over Streamable HTTP until stopped (the tray runs this)\n"
        "  tray                 the Linux tray presence: icon, window on click, menu with Quit\n"
        "  gui                  the Linux window: status, connections, accounts, settings (Qt)\n"
        "  autostart enable|disable  run the tray at login (XDG autostart folder, Linux)\n"
        "  menu-entry enable|disable  the apps-menu entry that opens the window (Linux)\n"
        "  keys status|set       the Plaid keys in the secret store (prompts, never arguments)\n"
        "  notify SUMMARY [--body TEXT]  one desktop notification (Linux)\n"
        '  query "SQL"          read-only SQL over the views (see query --help)\n'
        "  describe [NAME]      what a view and its columns mean\n"
        "  views                list the views\n"
    )


TRAY_POLL_S: Final = 0.25
TRAY_STATE_POLL_S: Final = 12.0  # how often the tray re-reads the child's summary
TRAY_ACTION_HEALTH: Final = frozenset({"login_required", "needs_action", "disconnected"})


def gui_lock_path(ident: Identity) -> Path:
    """The lock the window process holds while it is open (the tray's click probe)."""
    from tallyport.platform.linux import state_dir

    return state_dir(ident) / "gui.lock"


def _launch_gui() -> bool:
    """Start the window as its own process; False when Qt isn't installed."""
    import importlib.util
    import subprocess

    if importlib.util.find_spec("PySide6") is None:
        log.info("PySide6 is not installed; the click falls back to the dashboard")
        return False
    try:
        subprocess.Popen(  # noqa: S603 (fixed executable, list arguments)
            [sys.executable, "-m", f"{_PACKAGE}.cli", "gui"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        log.warning("the window could not be started")
        return False
    return True


def compute_tray_state(
    *,
    child_up: bool,
    child_running: bool,
    was_up: bool,
    summary: Mapping[str, Any] | None,
    sync_held: bool,
) -> str:
    """The tray icon state, in the Windows wx tray's order (ui/traystate.py):
    syncing wins, then error, then warning, else ok. `summary` is the child's
    dashboard JSON (None when the poll can't read it); `sync_held` is the worker's
    sync lock held by another process."""
    if child_up and sync_held:
        return "syncing"
    if child_up and summary is not None:
        connections = summary.get("connections") or []
        if summary.get("overall_health") == "error" or any(
            c.get("health") == "error" for c in connections
        ):
            return "error"
        if any(c.get("needs_action") or c.get("health") in TRAY_ACTION_HEALTH for c in connections):
            return "warning"
    if not child_up and was_up and not child_running:
        return "error"
    return "ok"


def tray_tooltip(state: str, port: int | None) -> str:
    """The tooltip text for one state: what's happening, plus the URL when up."""
    if port is None:
        return "dashboard stopped unexpectedly" if state == "error" else "starting\u2026"
    url = f"Dashboard: http://127.0.0.1:{port}/"
    if state == "syncing":
        return f"Syncing\u2026 {url}"
    if state == "warning":
        return f"Needs attention. {url}"
    if state == "error":
        return f"Sync error. {url}"
    return url


def _fetch_summary(port: int) -> dict[str, Any] | None:
    """The child's dashboard summary, or None when it can't be read (the tray
    keeps the state it last could see and tries again on the next poll)."""
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/summary", timeout=2.0) as res:
            value = json.loads(res.read().decode("utf-8"))
    except Exception as ex:
        log.debug("dashboard summary poll failed: %s", type(ex).__name__)
        return None
    return value if isinstance(value, dict) else None


def _run_tray(
    args: Sequence[str],
    *,
    ident: Identity,
    local_appdata: str | None,
    stop: threading.Event | None,
    err: TextIO,
) -> int:
    """The Linux tray presence: the MCP HTTP child plus an SNI tray icon.

    The icon opens the Qt window on click — the web dashboard when Qt isn't
    installed; the context menu's Quit item ends the tray, as do Ctrl+C, the quit
    signal file and the `stop` event. Windows keeps the wx tray (tallyport.ui):
    no SNI there.
    """
    if sys.platform != "linux":
        err.write("tray is Linux-only: on Windows the tray is the wx app (the ui module)\n")
        return EXIT_USAGE
    if args:
        err.write("tray takes no arguments\n")
        return EXIT_USAGE

    from tallyport.mcp import child as child_mod
    from tallyport.platform.linux import FileLock, state_dir, sync_lock_path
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

    def open_window() -> None:
        """The click: the Qt window when it isn't open, else the web dashboard."""
        port = child.port
        if port is None:
            log.warning("dashboard not up yet; click ignored")
            return
        if FileLock(gui_lock_path(ident)).is_held_elsewhere():
            log.info("the window is already open")
            return
        if _launch_gui():
            return
        import webbrowser

        webbrowser.open(f"http://127.0.0.1:{port}/")

    app = TrayApp(ident, bus=bus, on_activate=open_window, on_quit=stop_event.set)

    def watch() -> None:
        """Mirror the child into the icon: status, state colour and the URL.

        The sync lock is probed every tick (it is one flock syscall); the child's
        summary is read over loopback every TRAY_STATE_POLL_S and feeds the
        warning/error states. A poll that can't be read changes nothing."""
        applied: tuple[str | None, str] = (None, "")
        was_up = False
        notified = False
        summary: dict[str, Any] | None = None
        sync_held = False
        next_poll = 0.0
        while not stop_event.is_set():
            if quit_signal.is_set():
                stop_event.set()
                return
            port = child.port
            child_up = port is not None
            status = "Active" if child_up else "Passive"
            if port is not None:
                if not was_up:
                    next_poll = 0.0  # just came up: read the summary at once
                was_up, notified = True, False
                sync_held = FileLock(sync_lock_path(ident, local_appdata)).is_held_elsewhere()
                if time.monotonic() >= next_poll:
                    next_poll = time.monotonic() + TRAY_STATE_POLL_S
                    summary = _fetch_summary(port)
            else:
                summary, sync_held = None, False
                if was_up and not child.running and not notified:
                    # the dashboard came up once and is gone now: say so once
                    notified = True
                    try:
                        from tallyport.platform.notify import notify

                        notify(
                            bus,
                            ident=ident,
                            summary=f"{ident.display_name} dashboard stopped",
                            body=(
                                "The local dashboard is not running. "
                                "Restart the tray to bring it back."
                            ),
                        )
                    except Exception as ex:
                        log.warning("desktop notification failed: %s", type(ex).__name__)
            state = compute_tray_state(
                child_up=child_up,
                child_running=child.running,
                was_up=was_up,
                summary=summary,
                sync_held=sync_held,
            )
            app.set_state(state)
            text = tray_tooltip(state, port)
            if status != applied[0] or text != applied[1]:
                app.set_status(status)
                app.set_tooltip(ident.display_name, text)
                applied = (status, text)
            stop_event.wait(TRAY_POLL_S)

    import signal

    def _stop(signum: int, frame: object) -> None:
        stop_event.set()

    # signal.signal's handler union is private in typeshed (_HANDLER); spell it out.
    Handler = Callable[[int, FrameType | None], Any] | int | signal.Handlers | None
    previous: dict[signal.Signals, Handler] = {}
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
            if handler is not None:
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


def _run_menu_entry(
    args: Sequence[str],
    *,
    ident: Identity,
    directory: Path | None,
    out: TextIO,
    err: TextIO,
) -> int:
    """`menu-entry enable|disable`: the window's apps-menu entry (Linux only).

    The entry runs `env PYTHONPATH=<src> <python> -m <pkg>.cli gui`, so the apps menu
    opens the window straight from a checkout with nothing installed.
    """
    if sys.platform != "linux":
        err.write("menu-entry is Linux-only: on Windows the installer adds the Start menu\n")
        return EXIT_USAGE
    if len(args) != 1 or args[0] not in ("enable", "disable"):
        err.write("usage: menu-entry enable|disable\n")
        return EXIT_USAGE
    from tallyport.platform import autostart

    if args[0] == "enable":
        path = autostart.enable_menu(ident, directory=directory)
        out.write(f"the apps-menu entry is installed: {path}\n")
    elif autostart.disable_menu(ident, directory=directory):
        out.write("removed the apps-menu entry\n")
    else:
        out.write("no apps-menu entry was installed\n")
    return EXIT_OK


def _run_keys(
    args: Sequence[str],
    *,
    store: SecretStore,
    ident: Identity,
    out: TextIO,
    err: TextIO,
) -> int:
    """`keys status|set`: the Plaid keys in the platform secret store.

    `set` prompts for the client ID and secret — never arguments, so secrets stay
    off the command line and out of the shell history — and writes them to the
    store's client-id and secret targets. An existing value is replaced only after
    an explicit yes, and both targets are written together or not at all.
    """
    import getpass

    if not args or args[0] not in ("status", "set"):
        err.write("usage: keys status|set [--environment sandbox|production]\n")
        return EXIT_USAGE
    if args[0] == "status":
        rows = (
            ("client id", ident.cred_client_id),
            ("sandbox secret", ident.cred_secret("sandbox")),
            ("production secret", ident.cred_secret("production")),
            ("database key", ident.cred_db_key),
        )
        for label, target in rows:
            try:
                value = store.get(target)
            except Exception:  # unreadable is a state too: say so, never leak
                out.write(f"{label}: unreadable\n")
                continue
            out.write(f"{label}: {'set' if value else 'not set'}\n")
        return EXIT_OK

    options = args[1:]
    environment = ""
    if options:
        if len(options) == 2 and options[0] == "--environment":
            environment = options[1]
        else:
            err.write("usage: keys set [--environment sandbox|production]\n")
            return EXIT_USAGE
    if not environment:
        environment = input("Environment (sandbox/production): ").strip()
    if environment not in ("sandbox", "production"):
        err.write("environment must be sandbox or production\n")
        return EXIT_USAGE
    client_id = input("Plaid client ID: ").strip()
    secret = getpass.getpass("Plaid secret: ").strip()
    if not client_id or not secret:
        err.write("keys set needs a client ID and a secret\n")
        return EXIT_USAGE
    targets = ((ident.cred_client_id, client_id), (ident.cred_secret(environment), secret))
    for target, _ in targets:
        try:
            existing = store.get(target)
        except Exception:
            existing = None
        if existing:
            answer = input(f"{target} already has a value; overwrite? [y/N] ").strip().lower()
            if answer != "y":
                err.write(f"{target} already set; nothing written\n")
                return EXIT_OK
    for target, value in targets:
        store.set(target, value)
    out.write(f"stored the client ID and the {environment} secret\n")
    return EXIT_OK


def _run_gui(
    args: Sequence[str],
    *,
    store: SecretStore,
    ident: Identity,
    db_path: Path | None,
    local_appdata: str | None,
    err: TextIO,
) -> int:
    """`gui`: the Linux window (Qt). Windows keeps the wx window (the ui module).

    The guards run before anything imports PySide6, so the command's usage and
    the platform guard work everywhere, including where Qt is not installed.
    """
    if sys.platform != "linux":
        err.write("gui is Linux-only: on Windows the window is the wx app (the ui module)\n")
        return EXIT_USAGE
    if args:
        err.write("gui takes no arguments\n")
        return EXIT_USAGE
    from tallyport.gui import run

    return run(ident=ident, store=store, db_path=db_path, local_appdata=local_appdata)


def _run_notify(args: Sequence[str], *, ident: Identity, out: TextIO, err: TextIO) -> int:
    """`notify SUMMARY [--body TEXT]`: one freedesktop desktop notification (Linux).

    Opens the session bus for the call and closes it again; a missing bus or
    notification server is a reported failure, not a crash.
    """
    if sys.platform != "linux":
        err.write("notify is Linux-only: on Windows the tray notifies through wx\n")
        return EXIT_USAGE
    summary = ""
    body = ""
    i = 0
    while i < len(args):
        if args[i] == "--body" and i + 1 < len(args):
            body = args[i + 1]
            i += 2
        elif summary:
            err.write("notify takes one summary and at most --body TEXT\n")
            return EXIT_USAGE
        else:
            summary = args[i]
            i += 1
    if not summary:
        err.write("usage: notify SUMMARY [--body TEXT]\n")
        return EXIT_USAGE
    from tallyport.platform.notify import notify
    from tallyport.platform.sni import JeepneyBus

    bus = JeepneyBus()
    try:
        bus.open()
        notify(bus, ident=ident, summary=summary, body=body)
    except Exception:
        log.exception("notification failed")
        err.write("could not send the notification: no session bus or notification server?\n")
        return EXIT_INTERNAL
    finally:
        with contextlib.suppress(Exception):
            bus.close()
    out.write("notification sent\n")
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
    menu_dir: Path | None = None,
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
        if command == "gui":
            return _run_gui(
                args[1:],
                store=the_store,
                ident=ident,
                db_path=db_path,
                local_appdata=local_appdata,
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
        if command == "menu-entry":
            return _run_menu_entry(
                args[1:],
                ident=ident,
                directory=menu_dir,
                out=out or sys.stdout,
                err=err or sys.stderr,
            )
        if command == "keys":
            return _run_keys(
                args[1:],
                store=the_store,
                ident=ident,
                out=out or sys.stdout,
                err=err or sys.stderr,
            )
        if command == "notify":
            return _run_notify(args[1:], ident=ident, out=out or sys.stdout, err=err or sys.stderr)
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

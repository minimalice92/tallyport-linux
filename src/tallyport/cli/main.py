# SPDX-License-Identifier: Apache-2.0
"""The console CLI (D10). It's a console build because MCP over stdio and `query`
need standard input and output.

    <cli> mcp                     the MCP server over stdio (MCP clients launch this)
    <cli> mcp-http                the MCP server over Streamable HTTP
    <cli> tray [--quit]           the Linux tray presence (the app without its window)
    <cli> gui [--tab NAME]        the Linux window (Qt), or the running app's window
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
        "  mcp-http             serve it over Streamable HTTP until stopped\n"
        "  tray [--quit]        the Linux tray presence (app without window); --quit ends it\n"
        "  gui [--tab NAME]     the Linux window (Qt); --tab opens one of the named tabs\n"
        "  autostart enable|disable  run the tray at login (XDG autostart folder, Linux)\n"
        "  menu-entry enable|disable  the apps-menu entry that opens the window (Linux)\n"
        "  keys status|set       the Plaid keys in the secret store (prompts, never arguments)\n"
        "  notify SUMMARY [--body TEXT]  one desktop notification (Linux)\n"
        '  query "SQL"          read-only SQL over the views (see query --help)\n'
        "  describe [NAME]      what a view and its columns mean\n"
        "  views                list the views\n"
    )


def _run_tray(args: Sequence[str], *, ident: Identity, err: TextIO) -> int:
    """`tray`: the Linux app without its window; `tray --quit` ends a running one.

    Windows keeps the wx tray (tallyport.ui): neither the Qt app nor SNI runs there.
    """
    if sys.platform != "linux":
        err.write("tray is Linux-only: on Windows the tray is the wx app (the ui module)\n")
        return EXIT_USAGE
    if args and args != ["--quit"]:
        err.write("tray takes no arguments, or --quit\n")
        return EXIT_USAGE
    if args:  # --quit: end the running app and leave
        from tallyport.ui.platform import QuitSignal

        QuitSignal(ident, create=False).set()
        return EXIT_OK

    from tallyport import gui
    from tallyport.ui.wiring import setup_logging

    setup_logging()  # after the checks, before the app (rule 19)
    return gui.run(ident, tab=None, err=err.write)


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


def _run_gui(args: Sequence[str], *, ident: Identity, err: TextIO) -> int:
    """`gui`: the Linux window (Qt), or the window of the running app. Windows
    keeps the wx window (the ui module).

    The guards run before anything imports tallyport.gui.app or PySide6, so the
    command's usage and the platform guard work everywhere, including where Qt
    is not installed.
    """
    if sys.platform != "linux":
        err.write("gui is Linux-only: on Windows the window is the wx app (the ui module)\n")
        return EXIT_USAGE
    from tallyport.gui import TABS

    tab = "general"
    if not args:
        pass
    elif args[0] == "--tab":
        if len(args) != 2 or args[1] not in TABS:
            err.write(f"gui --tab needs one of: {', '.join(TABS)}\n")
            return EXIT_USAGE
        tab = args[1]
    else:
        err.write("gui takes no arguments, or --tab NAME\n")
        return EXIT_USAGE

    from tallyport import gui
    from tallyport.ui.wiring import setup_logging

    setup_logging()  # after the checks, before the app (rule 19)
    return gui.run(ident, tab=tab, err=err.write)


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
    from tallyport.platform import bus
    from tallyport.platform.notify import notify

    connection = bus.JeepneyBus()
    try:
        connection.open()
        notify(connection, ident=ident, summary=summary, body=body)
    except Exception:
        log.exception("notification failed")
        err.write("could not send the notification: no session bus or notification server?\n")
        return EXIT_INTERNAL
    finally:
        with contextlib.suppress(Exception):
            connection.close()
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
            return _run_tray(args[1:], ident=ident, err=err or sys.stderr)
        if command == "gui":
            return _run_gui(args[1:], ident=ident, err=err or sys.stderr)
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

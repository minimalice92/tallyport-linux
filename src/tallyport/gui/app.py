# SPDX-License-Identifier: Apache-2.0
"""The Linux app: tray icon and window in one process, the counterpart of `ui.app` and
`ui.pages`. It never calls Plaid: every bank action starts the worker (rule 5).
"""

from __future__ import annotations

import logging
import signal
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from tallyport.branding import Identity
from tallyport.gui import TABS, forms, schedule
from tallyport.gui.about import AboutDialog
from tallyport.gui.helpview import show_help
from tallyport.gui.platform import DesktopStartup, SingleInstance, WakeWatch, tray_ready
from tallyport.gui.theme import Theme
from tallyport.gui.tray import Tray
from tallyport.gui.widgets import show_message
from tallyport.gui.window import MainWindow
from tallyport.platform.linux import state_dir
from tallyport.ui import pages, wiring, wizard
from tallyport.ui.aiaccess import AiHost, Tokens, lane_i_factory
from tallyport.ui.app import split_action
from tallyport.ui.controller import TrayController
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t
from tallyport.ui.notifications import NotificationCenter
from tallyport.ui.pause import PauseChoice
from tallyport.ui.platform import QuitSignal, app_icon_path
from tallyport.ui.services import Services
from tallyport.ui.traystate import Action
from tallyport.ui.updates import UpdateWatcher

log = logging.getLogger(__name__)

TRAY_WAIT_MS: Final = 500
TRAY_WAIT_TRIES: Final = 40  # 20 s: at sign-in the panel can come up after the app


class _Later(QObject):
    """Runs a callable on the UI thread, from any thread."""

    call = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.call.connect(lambda fn: fn())


class App:
    """One run on one set of open services; a restore ends it and starts a new one."""

    def __init__(self, qt: QApplication, theme: Theme, services: Services) -> None:
        self.qt = qt
        self.theme = theme
        self.services = services
        self.closed = False
        self.restarted: Callable[[App], None] = lambda _app: None
        self.later = _Later()
        self.tray = Tray(self.on_action)
        self.controller = c = TrayController(services, self.tray)
        self.has_tray = QSystemTrayIcon.isSystemTrayAvailable()
        self.window = MainWindow(
            c,
            theme,
            close_to_tray=self._close_to_tray,
            on_quit=self.quit,
            on_help=lambda: show_help(self.window, c),
            on_about=lambda: AboutDialog(self.window, services).show(),
        )
        c.listeners.append(self.window)
        c.listeners.append(self)
        self.state_file = pages.ui_state_file(services)
        self.notifications = NotificationCenter(c, self.tray, self.state_file, self.on_action)
        c.listeners.append(self.notifications)
        if services.secrets is not None:
            c.ai = AiHost(
                services.settings,
                lane_i_factory(services.identity),
                Tokens(services.secrets, services.identity),
                on_port=lambda _port: self.later.call.emit(c.emit_status),
            )
            c.listeners.append(c.ai)
            c.ai.apply()
        self.updates = UpdateWatcher(
            c, self.state_file, self.tray, self.on_action, state=self.notifications.state
        )
        c.listeners.append(self.updates)
        c.on_recovery = lambda: QTimer.singleShot(0, self._recover)
        c.on_restore = lambda: QTimer.singleShot(0, self._restore)
        self.wake = WakeWatch()
        self.quit_signal = QuitSignal(services.identity, create=False)  # `run` made it
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._tick)

    def start(self, tab: str | None) -> None:
        """`tab` None: stay in the tray, unless there is none or set-up is still due."""
        self.controller.refresh_status()
        self._tick()
        setup = wizard.needed(self.state_file.load())
        if tab or setup or not self.has_tray:
            self.window.show_tab(tab or "general")
        if setup:
            QTimer.singleShot(0, self._set_up)

    def _tick(self) -> None:
        if self.closed:
            return
        if self.quit_signal.is_set():
            self.quit()
            return
        try:
            if self.wake.woke():
                self.controller.on_wake()
            delay = self.controller.tick()
        except Exception:
            log.exception("tray tick failed")
            delay = 1000
        self.timer.start(delay)

    def _close_to_tray(self) -> bool:
        if self.closed or not self.has_tray:
            return False  # without an icon a hidden window could not be opened again
        try:
            return bool(self.services.settings.get("startup.close_to_tray"))
        except Exception:
            return True

    def on_action(self, action: str) -> None:
        name, arg = split_action(action)
        c = self.controller
        do: dict[str, Callable[[], object]] = {
            Action.SYNC_NOW: c.sync_now,
            Action.CANCEL: c.cancel_sync,
            Action.STOP_LINK: self._stop_link,
            Action.RELOGIN: lambda: c.relogin(arg),
            Action.OPEN: lambda: self.window.show_tab(self.window.shown.tab),
            Action.TAB: lambda: self.window.show_tab(arg),
            Action.HELP: lambda: show_help(None, c),
            Action.PAUSE: lambda: c.pause(PauseChoice(arg)),
            Action.RESUME: c.resume,
            Action.EXIT: self.quit,
        }
        if name in do:
            do[name]()

    def _stop_link(self) -> None:
        self.window.show_tab("connections")
        self.window.connections.stop_link()

    # --- controller.Listener ------------------------------------------------------------------
    def status_changed(self) -> None:
        pass

    def progress_changed(self) -> None:
        pass

    def message(self, msg: UserMessage) -> None:
        """In the window when it is open, else (a tray menu action) as a dialog."""
        dialog = QApplication.activeModalWidget()
        if dialog is None and self.window.isVisible():
            self.window.show_message(msg)
        else:
            QTimer.singleShot(0, lambda: show_message(dialog, msg))

    # --- set-up, recovery and restore ------------------------------------------------------------
    def _set_up(self) -> None:
        from tallyport.gui.wizard import SetupWizard

        state = self.state_file.load()  # the notifications may have saved since
        add_bank = SetupWizard(self.window, self.controller, state).run()
        if self.closed or not state.wizard_done:
            return
        current = self.state_file.load()
        current.wizard_done = True
        self.state_file.save(current)
        self.notifications.state.wizard_done = True
        self.controller.refresh_status()
        if add_bank:
            self.window.show_tab("connections")
            self.window.connections.start_add()

    def _folder(self) -> str:
        try:
            return str(self.services.settings.get("backup.folder") or "")
        except Exception:
            log.exception("could not read the backup folder")
            return ""

    def _recover(self) -> None:
        """The worker could not read the keys: close the data, offer the ways out, then
        start again and sync."""
        folder, ident = self._folder(), self.services.identity
        self.shutdown()
        again = forms.ask_recovery(None, wiring.recovery_kit(ident), folder)
        if again is forms.Outcome.RETRY:
            self._again(sync=True)
        else:
            self.qt.quit()

    def _restore(self) -> None:
        """The restore replaces the database, so the app closes it first."""
        folder, ident = self._folder(), self.services.identity
        self.shutdown()
        done = forms.RestoreDialog(None, wiring.recovery_kit(ident), folder).ask()
        self._again(tab="general")
        if done:
            show_message(None, UserMessage(t("restore.done"), "", is_error=False))

    def _again(self, *, tab: str | None = None, sync: bool = False) -> None:
        services = open_services(self.services.identity)
        if services is None:
            self.qt.quit()
            return
        app = App(self.qt, self.theme, services)
        app.restarted = self.restarted
        self.restarted(app)
        app.start(tab)
        if sync:
            app.controller.sync_now()

    # --- the end ---------------------------------------------------------------------------------
    def quit(self) -> None:
        if not self.closed:
            self.shutdown()
            self.qt.quit()  # ends an open dialog's loop too

    def shutdown(self) -> None:
        """Put away the icon, the window and the database; the process goes on."""
        self.closed = True
        self.timer.stop()
        if self.controller.ai is not None:
            self.controller.ai.stop()
        self.theme.forget()
        self.tray.close()
        self.window.hide()
        self.window.deleteLater()
        try:
            self.services.close()
        except Exception:
            log.exception("closing the services failed")


def open_services(ident: Identity) -> Services | None:
    """Open the data. When the keys can't be read, the recovery screen until it works or
    the user quits (None)."""
    from tallyport.storage.cipher import DatabaseBusy
    from tallyport.storage.migrator import SchemaTooNew

    while True:
        try:
            services = wiring.build_services(
                ident,
                startup=DesktopStartup(ident),
                worker_path=str(schedule.wrapper_path(ident)),
            )
        except SchemaTooNew:
            log.error("the database is from a newer version")
            show_message(None, UserMessage(t("worker.schema_too_new"), "", "SCHEMA_TOO_NEW"))
            return None
        except DatabaseBusy:
            log.error("the database stayed busy at start")
            show_message(None, UserMessage(t("worker.database_in_use"), "", "DATABASE_IN_USE"))
            return None
        except pages.recovery_errors() as ex:
            log.error("keys unavailable at start: %s", type(ex).__name__)
            kit = wiring.recovery_kit(ident)
            if forms.ask_recovery(None, kit) is not forms.Outcome.RETRY:
                return None
            continue
        try:
            schedule.repair(ident, services.settings, scheduler=services.scheduler)
        except Exception:
            log.exception("could not check the timer")
        return services


def run(ident: Identity, *, tab: str | None, err: Callable[[str], object]) -> int:
    """`tab` None starts in the tray; a second start opens the first one's window."""
    qt = QApplication.instance() or QApplication([ident.app_id])
    assert isinstance(qt, QApplication)
    qt.setApplicationName(ident.app_id)
    qt.setApplicationDisplayName(ident.display_name)
    qt.setDesktopFileName(ident.app_id)
    qt.setQuitOnLastWindowClosed(False)
    qt.setWindowIcon(QIcon(str(app_icon_path())))
    one = SingleInstance(ident)
    if not one.claim():
        if tab is not None and not one.tell_running(f"tab:{tab}"):
            err(t("gui.old_running"))
            return 1
        return 0
    running: list[App] = []

    def message(action: str) -> None:
        """From a second start. Until the data is open, only remember what to show."""
        nonlocal tab
        if running:
            running[-1].on_action(action)
            return
        name, arg = split_action(action)
        if name == Action.TAB and arg in TABS:
            tab = arg
        dialog = qt.activeModalWidget()
        if dialog is not None:
            dialog.raise_()
            dialog.activateWindow()

    # Before the data opens: the keyring may keep us waiting, and a second start must
    # not take that for an old version.
    one.listen(message)
    quit_signal = QuitSignal(ident, create=True)
    early = QTimer()
    early.timeout.connect(lambda: qt.quit() if quit_signal.is_set() else None)
    early.start(500)
    theme = Theme(qt, state_dir(ident) / "theme")
    # While the keyring keeps this thread waiting, no handler of ours could end it.
    ends = (signal.SIGTERM, signal.SIGINT)
    for number in ends:
        signal.signal(number, signal.SIG_DFL)
    code = 0

    def begin() -> None:
        nonlocal code
        services = open_services(ident)
        if services is None:
            code = 1
            qt.quit()
            return
        app = App(qt, theme, services)

        def replaced(new: App) -> None:
            running[:] = [new]

        app.restarted = replaced
        running.append(app)
        early.stop()  # the app's own tick looks from here on
        for number in ends:
            signal.signal(number, lambda *_: qt.quit())
        app.start(tab)

    def wait_for_tray(left: int) -> None:
        if tray_ready() or not left or tab is not None:
            begin()
        else:
            QTimer.singleShot(TRAY_WAIT_MS, lambda: wait_for_tray(left - 1))

    QTimer.singleShot(0, lambda: wait_for_tray(TRAY_WAIT_TRIES))
    try:
        qt.exec()
    finally:
        for app in running:
            if not app.closed:
                app.shutdown()
        one.close()
    return code


__all__ = ["App", "open_services", "run"]

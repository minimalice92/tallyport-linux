# SPDX-License-Identifier: Apache-2.0
"""The Linux window: a Qt port of the wx app's one Properties-style window.

Four tabs mirror the wx window — General, Connections, Accounts, Settings. Data
comes from the same read-only dashboard summary the web dashboard serves, over a
read session of its own; every action that touches Plaid goes through the worker
subprocess (rule 5), started with ui.workerclient.WorkerClient exactly as the wx
tray starts it. The first-run wizard (gui.wizard) and the update check
(gui.updates) run from here, and the tray opens this window on click.
"""

from __future__ import annotations

import datetime as dt
import logging
import sys
import webbrowser
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from tallyport import money
from tallyport.branding import Identity
from tallyport.contracts.platform import SecretStore
from tallyport.contracts.settings import SettingsStore
from tallyport.contracts.worker import Command, Trigger
from tallyport.mcp import dashboard
from tallyport.mcp.server import reader_opener
from tallyport.platform.linux import FileLock, state_dir
from tallyport.ui import formatting, glossary
from tallyport.ui import wizard as uiwizard
from tallyport.ui.glossary import t
from tallyport.ui.workerclient import JobResult, WorkerClient, item_args, sync_args

log = logging.getLogger(__name__)

REFRESH_MS: Final = 15_000  # how often the window re-reads the summary
POLL_MS: Final = 500  # how often finished worker jobs are collected

TABS: Final = ("general", "connections", "accounts", "settings")


class _UpdateThread(QThread):
    """The update check off the UI thread; the result arrives as `done`."""

    done = Signal(object)

    def __init__(self, settings: SettingsStore, *, force: bool) -> None:
        super().__init__()
        self._settings = settings
        self._force = force

    def run(self) -> None:
        from tallyport.gui import updates

        try:
            self.done.emit(updates.check(self._settings, force=self._force))
        except Exception as ex:  # network and feed problems are answers too
            log.warning("update check failed: %s", type(ex).__name__)
            self.done.emit(None)


def _money(value: object, currency: object) -> str:
    """A balance the way the wx app shows it; the raw value if that fails."""
    if value is None:
        return ""
    try:
        exponent = money.exponent_for(str(currency or ""))
        return money.format_minor(money.to_minor(Decimal(str(value)), exponent), exponent)
    except Exception:
        return str(value)


def _when(value: object) -> str:
    """`formatting.when` over an ISO string the summary carries; '' if unusable."""
    if not value:
        return ""
    try:
        return formatting.when(dt.datetime.fromisoformat(str(value)))
    except ValueError:
        return str(value)


def _table(headers: Sequence[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    return table


def _fill(table: QTableWidget, rows: Sequence[Sequence[object]]) -> None:
    table.setRowCount(0)
    for values in rows:
        row = table.rowCount()
        table.insertRow(row)
        for col, value in enumerate(values):
            table.setItem(row, col, QTableWidgetItem(str(value)))
    table.resizeColumnsToContents()


class Window(QMainWindow):
    """The one window: General, Connections, Accounts and Settings tabs."""

    def __init__(
        self,
        *,
        ident: Identity,
        store: SecretStore,
        db_path: Path | None = None,
        local_appdata: str | None = None,
        settings: SettingsStore | None = None,
    ) -> None:
        super().__init__()
        self.ident = ident
        self._store = store
        self._opener = reader_opener(store, path=db_path, ident=ident)
        if settings is None:
            from tallyport.config.settings_store import DbSettingsStore
            from tallyport.worker.wiring import open_app_database

            self._settings: SettingsStore = DbSettingsStore(
                open_app_database(store, ident, local_appdata)
            )
        else:
            self._settings = settings
        self._client = WorkerClient(ident)
        self._connection_rows: list[dict[str, Any]] = []
        self._update_thread: _UpdateThread | None = None
        # The tray probes this lock before launching a window, so a click never
        # opens a second one; flock releases it if this process dies.
        self._gui_lock = FileLock(state_dir(ident) / "gui.lock")
        self._gui_lock.acquire()
        self.setWindowTitle(t("gui.window.title"))

        tabs = QTabWidget()
        tabs.addTab(self._general_tab(), t("gui.tab.general"))
        tabs.addTab(self._connections_tab(), t("gui.tab.connections"))
        tabs.addTab(self._accounts_tab(), t("gui.tab.accounts"))
        tabs.addTab(self._settings_tab(), t("gui.tab.settings"))
        self.setCentralWidget(tabs)

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._client.poll)
        self._poll_timer.start(POLL_MS)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self.refresh)
        self._refresh_timer.start(REFRESH_MS)
        self.refresh()
        QTimer.singleShot(0, lambda: self._check_updates(force=False))

    # --- the tabs -------------------------------------------------------------------------

    def _general_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self._status = QLabel("")
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self._status)
        row = QHBoxLayout()
        self._sync_button = QPushButton(t("gui.sync_now"))
        self._sync_button.clicked.connect(self._sync_now)
        row.addWidget(self._sync_button)
        self._refresh_button = QPushButton(t("gui.refresh"))
        self._refresh_button.clicked.connect(self.refresh)
        row.addWidget(self._refresh_button)
        row.addStretch(1)
        layout.addLayout(row)
        self._message = QLabel("")
        layout.addWidget(self._message)
        updates_row = QHBoxLayout()
        self._update_button = QPushButton(t("gui.check_updates"))
        self._update_button.clicked.connect(lambda: self._check_updates(force=True))
        updates_row.addWidget(self._update_button)
        updates_row.addStretch(1)
        layout.addLayout(updates_row)
        self._update_label = QLabel("")
        layout.addWidget(self._update_label)
        layout.addStretch(1)
        return page

    def _connections_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self._connections = _table(("Connection", "Bank", "Health", "Needs action", "Data as of"))
        layout.addWidget(self._connections)
        row = QHBoxLayout()
        self._link_button = QPushButton(t("gui.link_bank"))
        self._link_button.clicked.connect(self._link_bank)
        row.addWidget(self._link_button)
        self._relogin_button = QPushButton(t("gui.relogin"))
        self._relogin_button.clicked.connect(self._relogin)
        row.addWidget(self._relogin_button)
        self._remove_button = QPushButton(t("gui.remove"))
        self._remove_button.clicked.connect(self._remove)
        row.addWidget(self._remove_button)
        row.addStretch(1)
        layout.addLayout(row)
        return page

    def _accounts_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self._accounts = _table(("Account", "Bank", "Type", "Balance", "Currency", "Data as of"))
        layout.addWidget(self._accounts)
        return page

    def _settings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QHBoxLayout()
        form.addWidget(QLabel(t("gui.schedule_times")))
        self._times = QLineEdit("")
        try:
            current = self._settings.get("schedule.times")
        except Exception:
            current = None
        default = "00:00, 06:00, 12:00, 18:00"
        self._times.setText(", ".join(str(v) for v in current or []) or default)
        form.addWidget(self._times)
        apply_button = QPushButton(t("gui.apply"))
        apply_button.clicked.connect(self._apply_schedule)
        form.addWidget(apply_button)
        layout.addLayout(form)
        self._settings_message = QLabel("")
        layout.addWidget(self._settings_message)
        layout.addStretch(1)
        return page

    # --- data -------------------------------------------------------------------------------

    def refresh(self) -> None:
        """Re-read the dashboard summary and refill the window."""
        try:
            summary = dashboard.summary(self._opener, ident=self.ident)
        except Exception as ex:
            log.warning("dashboard summary failed: %s", type(ex).__name__)
            self._status.setText(t("gui.unreadable"))
            return
        connections = summary.get("connections") or []
        accounts = summary.get("accounts") or []
        self._connection_rows = [dict(c) for c in connections]
        if not connections:
            self._status.setText(t("gui.no_data"))
        else:
            lines = [
                t("gui.health", health=summary.get("overall_health", "unknown")),
                t("gui.data_as_of", when=_when(summary.get("as_of")) or "—"),
                t("gui.account_count", count=len(accounts)),
            ]
            self._status.setText("\n".join(lines))
        _fill(
            self._connections,
            [
                (
                    c.get("name", ""),
                    c.get("bank", ""),
                    c.get("health", ""),
                    "yes" if c.get("needs_action") else "no",
                    _when(c.get("data_as_of")),
                )
                for c in self._connection_rows
            ],
        )
        _fill(
            self._accounts,
            [
                (
                    a.get("nickname", ""),
                    a.get("bank", ""),
                    a.get("type", ""),
                    _money(a.get("balance"), a.get("currency")),
                    a.get("currency", ""),
                    _when(a.get("balance_as_of")),
                )
                for a in accounts
            ],
        )

    # --- worker actions (rule 5: only through the worker) -----------------------------------

    def _on_worker_done(self, result: JobResult) -> None:
        self._sync_button.setEnabled(True)
        self._sync_button.setText(t("gui.sync_now"))
        key = result.message_key
        if key and glossary.has(key):
            self._message.setText(t(key))
        else:
            self._message.setText(t("gui.worker_done", command=result.command))
        self.refresh()

    def _sync_now(self) -> None:
        self._sync_button.setEnabled(False)
        self._sync_button.setText(t("gui.sync_running"))
        job = self._client.start(sync_args(Trigger.MANUAL), on_done=self._on_worker_done)
        if job is None:
            self._sync_button.setEnabled(True)
            self._sync_button.setText(t("gui.sync_now"))
            self._message.setText(t("gui.worker_start_failed"))

    def _link_bank(self) -> None:
        job = self._client.start([Command.LINK.value], on_done=self._on_worker_done)
        if job is None:
            self._message.setText(t("gui.worker_start_failed"))

    def _selected_connection(self) -> dict[str, Any] | None:
        row = self._connections.currentRow()
        return self._connection_rows[row] if 0 <= row < len(self._connection_rows) else None

    def _relogin(self) -> None:
        row = self._selected_connection()
        if row is None:
            return
        self._client.start(
            item_args(Command.RELOGIN, str(row.get("connection_id", ""))),
            on_done=self._on_worker_done,
        )

    def _remove(self) -> None:
        row = self._selected_connection()
        if row is None:
            return
        answer = QMessageBox.question(
            self,
            t("gui.tab.connections"),
            t("gui.remove_confirm", bank=row.get("name", "")),
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._client.start(
                item_args(Command.REMOVE, str(row.get("connection_id", ""))),
                on_done=self._on_worker_done,
            )

    # --- settings ---------------------------------------------------------------------------

    def _apply_schedule(self) -> None:
        from tallyport.gui import schedule

        try:
            times = schedule.parse_times_text(self._times.text())
        except ValueError:
            self._settings_message.setText(t("gui.schedule_bad"))
            return
        try:
            self._settings.set("schedule.times", times)
            registered = schedule.register(self.ident, self._settings)
        except Exception as ex:
            log.warning("schedule registration failed: %s", type(ex).__name__)
            self._settings_message.setText(t("gui.schedule_failed", error=type(ex).__name__))
            return
        times_text = ", ".join(f"{stamp.hour:02d}:{stamp.minute:02d}" for stamp in registered.times)
        self._settings_message.setText(t("gui.schedule_applied", times=times_text))

    # --- updates ------------------------------------------------------------------------------

    def _check_updates(self, *, force: bool) -> None:
        if self._update_thread is not None and self._update_thread.isRunning():
            return
        self._update_button.setEnabled(False)
        self._update_label.setText(t("gui.checking_updates"))
        thread = _UpdateThread(self._settings, force=force)
        thread.done.connect(self._on_update_done)
        self._update_thread = thread
        thread.start()

    def _on_update_done(self, release: object) -> None:
        from tallyport.contracts.services import ReleaseInfo
        from tallyport.gui import updates

        self._update_button.setEnabled(True)
        found = release if isinstance(release, ReleaseInfo) else None
        if found is None:
            self._update_label.setText(t("gui.no_update"))
            return
        self._update_label.setText(t("update.available", version=found.version))
        updates.notify(self.ident, found)
        box = QMessageBox(self)
        box.setText(t("update.available", version=found.version))
        whats_new = box.addButton(t("update.whats_new"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is whats_new:
            webbrowser.open(found.url)


def run_window(
    *,
    ident: Identity,
    store: SecretStore,
    db_path: Path | None = None,
    local_appdata: str | None = None,
) -> int:
    """The whole window process: the wizard when it is needed, then the window."""
    from tallyport.config.settings_store import DbSettingsStore
    from tallyport.ui.uistate import FILE_NAME, UiStateFile
    from tallyport.worker.wiring import open_app_database

    app = QApplication.instance() or QApplication(sys.argv[:1])
    conn = open_app_database(store, ident, local_appdata)
    settings = DbSettingsStore(conn)
    state_file = UiStateFile(ident.data_dir(local_appdata) / FILE_NAME)
    state = state_file.load()
    if uiwizard.needed(state):
        from tallyport.gui import wizard

        wizard.run_wizard(
            ident=ident, store=store, settings=settings, state=state, state_file=state_file
        )
    window = Window(
        ident=ident, store=store, db_path=db_path, local_appdata=local_appdata, settings=settings
    )
    window.show()
    return int(app.exec())  # the event loop's exit code; Any where PySide6 is unresolved

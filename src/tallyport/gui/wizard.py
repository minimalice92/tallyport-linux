# SPDX-License-Identifier: Apache-2.0
"""The first-run wizard (F29), Qt pages over the wx wizard's plain logic.

The step order, the choices and what `finish()` stores all live in ui/wizard.py
(shared with the wx wizard and tested without a display); this module only builds
the pages and collects the answers into the same Choices object. Secrets go
through ui.wiring.KeysAdapter, so the scrubber sees every typed value, and the
first bank goes through the worker (rule 5), never Plaid directly.
"""

from __future__ import annotations

import logging

from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QWizard,
    QWizardPage,
)

from tallyport.branding import Identity
from tallyport.contracts.platform import SecretStore
from tallyport.contracts.settings import SettingsStore
from tallyport.contracts.worker import Command
from tallyport.secrets import keys as secret_keys
from tallyport.ui import wizard as uiwizard
from tallyport.ui.glossary import t
from tallyport.ui.uistate import UiState, UiStateFile
from tallyport.ui.wiring import KeysAdapter
from tallyport.ui.workerclient import WorkerClient

log = logging.getLogger(__name__)


class _Page(QWizardPage):
    """A title, a body and a form layout — the wx wizard's shape."""

    def __init__(self, title: str, body: str = "") -> None:
        super().__init__()
        self.setTitle(title)
        self._form = QFormLayout(self)
        if body:
            self._form.addRow(QLabel(body))

    def add_row(self, label: str, field: QLineEdit | QComboBox) -> None:
        self._form.addRow(QLabel(label), field)


class Wizard(QWizard):
    """The steps uiwizard.steps() lists, each page collecting into one Choices."""

    def __init__(
        self,
        *,
        ident: Identity,
        store: SecretStore,
        settings: SettingsStore,
        state: UiState,
        state_file: UiStateFile,
    ) -> None:
        super().__init__()
        self.ident = ident
        self._store = store
        self._settings = settings
        self._state = state
        self._state_file = state_file
        self._keys = KeysAdapter(secret_keys, store, ident)
        self._choices = uiwizard.Choices()
        self._client = WorkerClient(ident)
        self.setWindowTitle(t("wizard.title"))

        self.addPage(_Page(t("wizard.welcome.title"), t("wizard.welcome.body")))
        steps = uiwizard.steps(self._keys, settings)
        if uiwizard.Step.PLAID_KEYS in steps:
            self._add_keys_page(uiwizard.environment(settings))
        if uiwizard.Step.PASSPHRASE in steps:
            self._add_passphrase_page()
        self._add_backup_page()
        self._add_schedule_page()
        self._add_finish_page()

    # --- the pages --------------------------------------------------------------------------

    def _add_keys_page(self, environment: str) -> None:
        page = _Page(t("gui.wizard_keys_title"), t("gui.wizard_keys_body"))
        self._env = QComboBox()
        for name in ("sandbox", "production"):
            self._env.addItem(name, name)
        self._env.setCurrentIndex(max(0, self._env.findData(environment)))
        self._client_id = QLineEdit()
        self._secret = QLineEdit()
        self._secret.setEchoMode(QLineEdit.EchoMode.Password)
        page.add_row(t("gui.wizard_keys_env"), self._env)
        page.add_row(t("gui.wizard_keys_client_id"), self._client_id)
        page.add_row(t("gui.wizard_keys_secret"), self._secret)
        self.addPage(page)

    def _add_passphrase_page(self) -> None:
        page = _Page(t("gui.wizard_passphrase_title"), t("gui.wizard_passphrase_body"))
        self._passphrase = QLineEdit()
        self._passphrase.setEchoMode(QLineEdit.EchoMode.Password)
        self._passphrase_again = QLineEdit()
        self._passphrase_again.setEchoMode(QLineEdit.EchoMode.Password)
        page.add_row(t("gui.wizard_passphrase"), self._passphrase)
        page.add_row(t("gui.wizard_passphrase_again"), self._passphrase_again)
        self.addPage(page)

    def _add_backup_page(self) -> None:
        page = _Page(t("wizard.backup.title"), t("wizard.backup.body"))
        self._folder = QLineEdit(str(uiwizard.default_backup_folder()))
        choose = QPushButton(t("gui.wizard_choose"))
        choose.clicked.connect(self._choose_folder)
        row = QFormLayout()  # the folder and its Choose button share one row
        row.addRow(self._folder, choose)
        page._form.addRow(row)
        self._backup_schedule = QComboBox()
        for value in ("daily", "weekly", "off"):
            self._backup_schedule.addItem(t(f"setting.backup.schedule.{value}"), value)
        page.add_row(t("setting.backup.schedule"), self._backup_schedule)
        self.addPage(page)

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, t("gui.wizard_backup_folder"))
        if folder:
            self._folder.setText(folder)

    def _add_schedule_page(self) -> None:
        page = _Page(t("wizard.schedule.title"), t("gui.wizard_schedule_body"))
        self._times = QLineEdit(", ".join(self._choices.times))
        page.add_row(t("gui.schedule_times"), self._times)
        self.addPage(page)

    def _add_finish_page(self) -> None:
        page = _Page(t("wizard.finish.title"), t("wizard.finish.body"))
        add_bank = QPushButton(t("gui.wizard_add_bank"))
        add_bank.clicked.connect(self._link_then_finish)
        page._form.addRow(add_bank)
        self.addPage(page)

    # --- collecting the answers ---------------------------------------------------------------

    def _save_keys(self) -> bool:
        if not hasattr(self, "_env"):  # the step was skipped: the keys are stored
            return True
        client_id = self._client_id.text().strip()
        secret = self._secret.text().strip()
        if not client_id or not secret:
            return True  # nothing typed: leave the keys as they are
        try:
            self._keys.save_plaid_keys(str(self._env.currentData()), client_id, secret)
        except Exception as ex:
            log.warning("could not store the Plaid keys: %s", type(ex).__name__)
            QMessageBox.warning(self, t("gui.wizard_keys_title"), t("gui.save_failed"))
            return False
        return True

    def _save_passphrase(self) -> bool:
        if not hasattr(self, "_passphrase"):
            return True
        passphrase = self._passphrase.text()
        if not passphrase:
            return True  # nothing typed: the step can be redone later
        if passphrase != self._passphrase_again.text():
            QMessageBox.warning(
                self, t("gui.wizard_passphrase_title"), t("gui.wizard_passphrase_mismatch")
            )
            return False
        try:
            self._keys.save_backup_passphrase(passphrase)
        except ValueError:
            QMessageBox.warning(
                self, t("gui.wizard_passphrase_title"), t("gui.wizard_passphrase_short")
            )
            return False
        return True

    def accept(self) -> None:
        """Save the answers; stay open (with a word about it) when they don't fit."""
        if not self._save_keys() or not self._save_passphrase():
            return
        from tallyport.gui import schedule

        try:
            self._choices.times = schedule.parse_times_text(self._times.text())
        except ValueError:
            QMessageBox.warning(self, t("wizard.schedule.title"), t("gui.schedule_bad"))
            return
        self._choices.backup_folder = self._folder.text().strip()
        self._choices.backup_schedule = str(self._backup_schedule.currentData())
        problems = self._choices.problems()
        if problems:
            QMessageBox.warning(self, t("wizard.title"), "\n".join(problems))
            return
        uiwizard.finish(self._settings, self._state, self._choices)
        try:
            schedule.register(self.ident, self._settings)
        except Exception as ex:
            log.warning("schedule registration failed: %s", type(ex).__name__)
            QMessageBox.warning(
                self, t("wizard.schedule.title"), t("gui.schedule_failed", error=type(ex).__name__)
            )
        self._state_file.save(self._state)
        super().accept()

    def _link_then_finish(self) -> None:
        """The finish page's button: the worker's link (the browser page it opens),
        then done. The worker keeps running after the wizard closes."""
        job = self._client.start([Command.LINK.value])
        if job is None:
            log.warning("could not start the worker for link")
        self.accept()


def run_wizard(
    *,
    ident: Identity,
    store: SecretStore,
    settings: SettingsStore,
    state: UiState,
    state_file: UiStateFile,
) -> int:
    """Run the wizard modally; returns when it is done or cancelled."""
    wizard = Wizard(ident=ident, store=store, settings=settings, state=state, state_file=state_file)
    wizard.exec()
    return 0

# SPDX-License-Identifier: Apache-2.0
"""The dialogs that take a secret (Plaid keys, backup passphrase, restore) and the
recovery screen. The rules live in `ui.secretforms`; what is typed goes to the
scrubber as it is typed, then straight to the keyring, never to a file or a log.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QLineEdit, QVBoxLayout, QWidget

from tallyport.gui.widgets import (
    Combo,
    Dialog,
    button,
    confirm,
    label,
    plain,
    row,
    show_message,
)
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t
from tallyport.ui.secretforms import (
    ENVIRONMENTS,
    PassphraseForm,
    PlaidKeysForm,
    RestoreForm,
)
from tallyport.ui.services import SecretContext

log = logging.getLogger(__name__)


@contextmanager
def wait_cursor() -> Iterator[None]:
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


class SecretEdit(QLineEdit):
    """A hidden field. Every value typed is made known to the log scrubber."""

    def __init__(self, s: SecretContext) -> None:
        super().__init__()
        self.setEchoMode(QLineEdit.EchoMode.Password)
        self.setInputMethodHints(
            Qt.InputMethodHint.ImhSensitiveData | Qt.InputMethodHint.ImhNoPredictiveText
        )
        keys = s.keys
        if keys is not None:
            self.textChanged.connect(lambda text: keys.note_typed_secret(text) if text else None)


class Fields(QWidget):
    """A few labelled fields that save themselves: used in a dialog and in the set-up."""

    title = ""
    intro = ""

    def __init__(self, s: SecretContext) -> None:
        super().__init__()
        self.s = s
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(6)

    def add(self, key: str, field: QWidget, **args: object) -> None:
        text = t(key, **args)
        title = label(plain(text))
        field.setAccessibleName(plain(text).rstrip(":"))
        self.box.addWidget(title)
        self.box.addWidget(field)
        self.box.addSpacing(4)

    def save(self) -> UserMessage | None:
        """None when saved, else what to tell the user."""
        raise NotImplementedError


class PlaidKeysFields(Fields):
    def __init__(self, s: SecretContext) -> None:
        super().__init__(s)
        self.client_id = SecretEdit(s)
        self.secret = SecretEdit(s)
        self.env = Combo()
        for e in ENVIRONMENTS:
            self.env.addItem(t(f"keys.env.{e}"), e)
        try:
            current = str(s.settings.get("plaid.environment")) if s.settings else ENVIRONMENTS[0]
        except Exception:
            current = ENVIRONMENTS[0]
        self.env.setCurrentIndex(max(0, self.env.findData(current)))
        self.add("keys.client_id", self.client_id)
        self.add("keys.secret", self.secret)
        self.add("keys.environment", self.env)

    def save(self) -> UserMessage | None:
        if self.s.keys is None:
            return None
        form = PlaidKeysForm(self.client_id.text(), self.secret.text(), self.env.currentData())
        return form.save(self.s.keys, self.s.settings)


class PassphraseFields(Fields):
    def __init__(self, s: SecretContext) -> None:
        super().__init__(s)
        self.n = s.keys.min_passphrase_length if s.keys else 12
        self.first = SecretEdit(s)
        self.again = SecretEdit(s)
        self.add("passphrase.new", self.first, n=self.n)
        self.add("passphrase.confirm", self.again)

    def save(self) -> UserMessage | None:
        if self.s.keys is None:
            return None
        return PassphraseForm(self.first.text(), self.again.text(), self.n).save(self.s.keys)


class _FieldsDialog(Dialog):
    def __init__(self, parent: QWidget | None, title: str, texts: list[str], f: Fields) -> None:
        super().__init__(parent, title)
        for text in texts:
            self.add_text(text, "muted")
        self.fields = f
        self.body.addWidget(f)
        self.add_button(t("button.cancel"), self.reject)
        self.add_button(t("button.ok"), self._ok, kind="primary", default=True)

    def _ok(self) -> None:
        msg = self.fields.save()
        if msg is None:
            self.accept()
        elif msg.is_error:
            show_message(self, msg)  # with Copy details
        else:
            self.show_problem(msg.text)


def plaid_keys_dialog(parent: QWidget | None, s: SecretContext) -> _FieldsDialog:
    return _FieldsDialog(
        parent, t("keys.title"), [t("keys.intro"), t("keys.warning")], PlaidKeysFields(s)
    )


def passphrase_dialog(parent: QWidget | None, s: SecretContext) -> _FieldsDialog:
    return _FieldsDialog(
        parent, t("passphrase.title"), [t("passphrase.intro")], PassphraseFields(s)
    )


class RestoreDialog(Dialog):
    def __init__(self, parent: QWidget | None, s: SecretContext, folder: str = "") -> None:
        super().__init__(parent, t("restore.title"))
        self.s = s
        self.folder = folder or str(Path.home())
        self.add_text(t("restore.intro"), "muted")
        self.file = QLineEdit()
        self.file.setAccessibleName(plain(t("restore.file")).rstrip(":"))
        self.body.addWidget(label(plain(t("restore.file"))))
        self.body.addLayout(row(self.file, button(t("gui.settings.choose"), self._choose)))
        self.passphrase = SecretEdit(s)
        self.add_field(t("restore.passphrase"), self.passphrase)
        self.add_button(t("button.cancel"), self.reject)
        self.add_button(t("restore.title"), self._restore, kind="primary", default=True)

    def _choose(self) -> None:
        path, _kind = QFileDialog.getOpenFileName(self, t("restore.title"), self.folder)
        if path:
            self.file.setText(path)

    def _restore(self) -> None:
        form = RestoreForm(self.file.text().strip(), self.passphrase.text())
        with wait_cursor():
            out = form.restore(self.s.backup, self.s.keys)
        if out.confirm is not None:  # newer connections would be lost: Cancel is the default
            yes = plain(t("restore.anyway"))
            if not confirm(self, t("restore.title"), out.confirm, yes, danger=True):
                return
            with wait_cursor():
                out = form.restore(self.s.backup, self.s.keys, drop_newer_connections=True)
        if out.message is not None:
            if out.message.is_error:
                show_message(self, out.message)
            else:
                self.show_problem(out.message.text)
            return
        for warning in out.warnings:
            show_message(self, warning)
        self.accept()


class Outcome(StrEnum):
    RETRY = "retry"  # something changed: try opening again
    QUIT = "quit"


class RecoveryDialog(Dialog):
    """The keys can't be read: restore, enter the Plaid keys again, retry or quit.
    Nothing is deleted here."""

    def __init__(self, parent: QWidget | None, kit: SecretContext, folder: str = "") -> None:
        super().__init__(parent, t("recovery.title"))
        self.kit = kit
        self.folder = folder
        self.outcome = Outcome.QUIT
        for part in t("recovery.body").split("\n\n"):
            self.add_text(part)
        retry = button(t("recovery.retry"), self._retry, kind="primary")
        retry.setDefault(True)  # on Linux the keyring was most likely just locked
        restore = button(t("recovery.restore"), self._restore)
        restore.setEnabled(kit.backup is not None)
        keys = button(t("recovery.keys"), self._keys)
        keys.setEnabled(kit.keys is not None)
        for b in (retry, restore, keys):
            self.body.addWidget(b)
        self.add_button(t("recovery.quit"), self.reject)

    def _retry(self) -> None:
        self.outcome = Outcome.RETRY
        self.accept()

    def _restore(self) -> None:
        if RestoreDialog(self, self.kit, self.folder).ask():
            self._retry()

    def _keys(self) -> None:
        if plaid_keys_dialog(self, self.kit).ask():
            self._retry()


def ask_recovery(parent: QWidget | None, kit: SecretContext, folder: str = "") -> Outcome:
    dlg = RecoveryDialog(parent, kit, folder)
    dlg.exec()
    return dlg.outcome

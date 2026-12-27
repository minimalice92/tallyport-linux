# SPDX-License-Identifier: Apache-2.0
"""AI access (F35) as Qt dialogs: the connection details (address, masked token with
reveal, copy and regenerate) and the set-up snippet for each AI app."""

from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QWidget

from tallyport.branding import Identity
from tallyport.gui.widgets import (
    Combo,
    Dialog,
    button,
    confirm,
    copy_to_clipboard,
    label,
    plain,
    row,
    show_message,
)
from tallyport.ui import aiaccess
from tallyport.ui.aiaccess import AiHost, Client
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t


class ConnectionDialog(Dialog):
    """The address and the token: masked until revealed, copyable, regenerable."""

    def __init__(self, parent: QWidget | None, ai: AiHost) -> None:
        super().__init__(parent, t("ai.details_title"))
        self.ai = ai
        self.revealed = False
        self.address = QLineEdit()
        self.address.setReadOnly(True)
        self.add_field(plain(t("ai.url")), self.address)
        self.token_field = QLineEdit()
        self.token_field.setReadOnly(True)
        self.token_field.setEchoMode(QLineEdit.EchoMode.Password)
        self.add_field(plain(t("ai.token")), self.token_field)
        self.body.addLayout(
            row(
                button(t("ai.reveal"), self._reveal),
                button(t("ai.copy"), self._copy),
                button(t("ai.rotate"), self._rotate),
                1,
            )
        )
        self.add_button(t("button.close"), self.accept, kind="primary", default=True)
        self._show()

    def _show(self) -> None:
        url = self.ai.url()
        self.address.setText(url or t("ai.not_running"))
        self.token_field.setEchoMode(
            QLineEdit.EchoMode.Normal if self.revealed else QLineEdit.EchoMode.Password
        )
        if url is None:
            self.token_field.setText("")
        else:
            self.token_field.setText(self.ai.token() if self.revealed else aiaccess.MASK)

    def _reveal(self) -> None:
        self.revealed = not self.revealed
        self._show()

    def _copy(self) -> None:
        url = self.ai.url()
        if url is not None:
            copy_to_clipboard(aiaccess.url_and_token(url, self.ai.token()))

    def _rotate(self) -> None:
        if self.ai.url() is None:
            return
        yes = plain(t("ai.rotate"))
        if confirm(self, yes, t("ai.rotate_confirm"), yes, danger=True):
            self.ai.rotate_token()
            self._show()


class SetupDialog(Dialog):
    """Each AI app in turn: its steps, the snippet it needs, and a copy button."""

    def __init__(self, parent: QWidget | None, ai: AiHost | None, identity: Identity) -> None:
        super().__init__(parent, t("ai.setup_title"))
        self.ai = ai
        self.identity = identity
        self.choice = Combo()
        self.choice.setAccessibleName(plain(t("ai.setup")))
        for client in Client:
            self.choice.addItem(t(f"ai.client.{client.value}"), client.value)
        self.body.addWidget(self.choice)
        self.steps = label("", "muted", wrap=True)
        self.body.addWidget(self.steps)
        self.snippet = QPlainTextEdit()
        self.snippet.setReadOnly(True)
        self.snippet.setFont(QFont("Monospace"))  # glossary: ok
        self.body.addWidget(self.snippet)
        self.body.addLayout(row(button(t("ai.copy_setup"), self._copy), 1))
        self.add_button(t("button.close"), self.accept, kind="primary", default=True)
        self.choice.currentIndexChanged.connect(lambda _index: self._show())
        self._show()

    def _url(self) -> str | None:
        return self.ai.url() if self.ai is not None else None

    def _token(self) -> str:
        url = self._url()
        return self.ai.token() if self.ai is not None and url else ""

    def _show(self) -> None:
        client = Client(self.choice.currentData())
        self.steps.setText(t(f"ai.client.{client.value}.steps"))
        snippet = aiaccess.snippet(client, self.identity, self._url(), self._token())
        self.snippet.setPlainText(snippet)

    def _copy(self) -> None:
        client = Client(self.choice.currentData())
        url = self._url()
        if client is Client.OPEN_WEBUI and url is None:
            show_message(self, UserMessage(t("ai.http_off"), "", is_error=False))
            return
        copy_to_clipboard(aiaccess.snippet(client, self.identity, url, self._token()))
        show_message(self, UserMessage(t("ai.copied"), "", is_error=False))

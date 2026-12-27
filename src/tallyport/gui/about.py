# SPDX-License-Identifier: Apache-2.0
"""About box: the rendered About text and the third-party notices (F36)."""

from __future__ import annotations

from PySide6.QtWidgets import QPlainTextEdit, QTabWidget, QTextBrowser, QWidget

from tallyport.gui.widgets import Dialog
from tallyport.ui import about
from tallyport.ui.glossary import t
from tallyport.ui.services import Services


class AboutDialog(Dialog):
    def __init__(self, parent: QWidget | None, s: Services) -> None:
        super().__init__(parent, "", width=560)
        self.setWindowTitle(t("about.title"))
        self.setMinimumHeight(460)
        page = QTextBrowser()
        page.setOpenExternalLinks(True)
        page.setHtml(about.about_html(s.identity, s.versions, s.provider_name))
        notices = QPlainTextEdit()
        notices.setReadOnly(True)
        notices.setPlainText(about.notices_text())
        tabs = QTabWidget()
        tabs.addTab(page, t("about.tab"))
        tabs.addTab(notices, t("about.notices"))
        self.body.addWidget(tabs, 1)
        self.add_button(t("button.close"), self.close, default=True)

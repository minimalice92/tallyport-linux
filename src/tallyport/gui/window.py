# SPDX-License-Identifier: Apache-2.0
"""The main window: a sidebar with the four tabs, Help and About below it, and a place
at the top of the page for messages."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any, Final

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from tallyport.gui.activity import ActivityPage
from tallyport.gui.connections import ConnectionsPage
from tallyport.gui.general import GeneralPage
from tallyport.gui.settings import SettingsPage
from tallyport.gui.theme import Colors, Theme, icon
from tallyport.gui.widgets import Banner, button, copy_to_clipboard, label, plain
from tallyport.ui.controller import TrayController
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t
from tallyport.ui.platform import app_icon_path

SIDE_WIDTH: Final = 200
SIZE: Final = (1040, 760)
SMALLEST: Final = (860, 560)
KEEP_MESSAGES: Final = 3
INFO_MS: Final = 8000  # an "it worked" line goes away by itself; a problem stays


class MainWindow(QMainWindow):
    """controller.Listener: the page in front follows the status and the progress."""

    def __init__(
        self,
        c: TrayController,
        theme: Theme,
        *,
        close_to_tray: Callable[[], bool],
        on_quit: Callable[[], None],
        on_help: Callable[[], None],
        on_about: Callable[[], None],
    ) -> None:
        super().__init__()
        self.c = c
        self.close_to_tray = close_to_tray
        self.on_quit = on_quit
        self.setWindowTitle(t("window.title"))
        self.setWindowIcon(QIcon(str(app_icon_path())))
        self.setMinimumSize(*SMALLEST)
        self.resize(*SIZE)

        side = QWidget()
        side.setObjectName("side")
        side.setFixedWidth(SIDE_WIDTH)
        menu = QVBoxLayout(side)
        menu.setContentsMargins(12, 18, 12, 14)
        menu.setSpacing(4)
        brand = QHBoxLayout()
        brand.setContentsMargins(8, 0, 0, 12)
        brand.setSpacing(10)
        mark = label()
        mark.setPixmap(QIcon(str(app_icon_path())).pixmap(28, 28))
        brand.addWidget(mark)
        brand.addWidget(label(t("window.title"), "brand"), 1)
        menu.addLayout(brand)

        self.general = GeneralPage(c)
        self.connections = ConnectionsPage(c)
        self.activity = ActivityPage(c)
        self.settings = SettingsPage(c)
        self.pages: list[Any] = [self.general, self.connections, self.activity, self.settings]
        self.stack = QStackedWidget()
        self.nav: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for i, page in enumerate(self.pages):
            self.stack.addWidget(page)
            b = button(t(f"tab.{page.tab}"), partial(self.show_tab, page.tab), kind="nav")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            keys = f"Ctrl+{i + 1}"  # glossary: ok
            b.setToolTip(QKeySequence(keys).toString())
            group.addButton(b)
            menu.addWidget(b)
            self.nav[page.tab] = b
            self._key(keys, partial(self.show_tab, page.tab))
        menu.addStretch(1)
        self.extra = {
            "help": button(t("gui.help"), on_help, kind="nav"),
            "about": button(t("gui.about"), on_about, kind="nav"),
        }
        for b in self.extra.values():
            menu.addWidget(b)
        self._key("F1", on_help)
        self._key("Ctrl+W", self.close)
        self._key("Ctrl+Q", on_quit)

        self.messages = QVBoxLayout()
        self.messages.setContentsMargins(28, 0, 28, 0)
        self.messages.setSpacing(8)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right.addLayout(self.messages)
        right.addWidget(self.stack, 1)
        middle = QWidget()
        middle.setObjectName("page")
        whole = QHBoxLayout(middle)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(side)
        whole.addLayout(right, 1)
        self.setCentralWidget(middle)

        self.general.go.connect(self.show_tab)
        self.general.stop_link.connect(self.connections.stop_link)
        self.connections.wanted.connect(lambda: self.show_tab("connections"))
        theme.on_change(self._icons)
        self.nav["general"].setChecked(True)

    def _key(self, keys: str, do: Callable[[], Any]) -> None:
        QShortcut(QKeySequence(keys), self).activated.connect(lambda: do())

    def _icons(self, c: Colors) -> None:
        for name, b in {**self.nav, **self.extra}.items():
            b.setIcon(icon(name, c, checked=c.info))

    # --- pages ------------------------------------------------------------------------------
    def page(self, tab: str) -> Any:
        return next((p for p in self.pages if p.tab == tab), self.general)

    def show_tab(self, tab: str = "general") -> None:
        page = self.page(tab)
        self.nav[page.tab].setChecked(True)
        self.stack.setCurrentWidget(page)
        page.refresh()
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        page.setFocus()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.close_to_tray():
            event.ignore()
            self.hide()
            return
        event.accept()
        self.on_quit()

    @property
    def shown(self) -> Any:
        """The page that shows."""
        return self.pages[self.stack.currentIndex()]

    # --- controller.Listener ------------------------------------------------------------------
    def status_changed(self) -> None:
        if self.isVisible():
            page = self.shown
            getattr(page, "status_changed", page.refresh)()

    def progress_changed(self) -> None:
        if self.isVisible():
            self.shown.progress_changed()

    def message(self, msg: UserMessage) -> None:
        """The app decides where a message goes; see `show_message`."""

    def show_message(self, msg: UserMessage) -> None:
        while self.messages.count() >= KEEP_MESSAGES:
            oldest: Any = self.messages.itemAt(0)
            self._drop(oldest.widget())
        actions = []
        if msg.details:
            copy = button(
                plain(t("button.copy_details")), lambda: copy_to_clipboard(msg.details), kind="link"
            )
            actions.append(copy)
        banner = Banner(
            msg.body.replace("\n\n", "\n"),
            "error" if msg.is_error else "info",
            actions=actions,
            closable=True,
        )
        banner.closed.connect(lambda: self._drop(banner))
        self.messages.addWidget(banner)
        self.messages.setContentsMargins(28, 14, 28, 0)
        if not msg.is_error:
            QTimer.singleShot(INFO_MS, banner, lambda: self._drop(banner))

    def _drop(self, banner: QWidget | None) -> None:
        if banner is None or self.messages.indexOf(banner) < 0:
            return
        self.messages.removeWidget(banner)
        banner.hide()
        banner.deleteLater()
        if not self.messages.count():
            self.messages.setContentsMargins(28, 0, 28, 0)

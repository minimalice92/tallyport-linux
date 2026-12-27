# SPDX-License-Identifier: Apache-2.0
"""The tray icon (F1): icon, tooltip and menu straight from `ui.traystate`, plus the
notifications, which belong to the icon. The menu keeps its entries while only their
words change, so it doesn't close under the pointer during a sync."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from tallyport.contracts.platform import NotificationKind
from tallyport.ui.glossary import t
from tallyport.ui.platform import tray_icon_path
from tallyport.ui.traystate import IconState, MenuEntry, TrayModel

log = logging.getLogger(__name__)

NOTICE_MS = 10_000


def shape(entries: Sequence[MenuEntry]) -> tuple[object, ...]:
    """What makes one menu a different menu: its entries, not their words."""
    return tuple((e.action, shape(e.children)) for e in entries)


class Tray:
    """controller.TraySink and the platform's Notifier."""

    def __init__(self, on_action: Callable[[str], None]) -> None:
        self.on_action = on_action
        self.icon = QSystemTrayIcon()
        self.menu = QMenu()
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._activated)
        self.icon.messageClicked.connect(self._message_clicked)
        self._icons: dict[IconState, QIcon] = {}
        self._state: IconState | None = None
        self._shape: tuple[object, ...] | None = None
        self._actions: list[QAction] = []
        self._clicked: Callable[[], None] | None = None

    # --- the icon and its menu ------------------------------------------------------------
    def show(self, tray: TrayModel) -> None:
        if tray.icon is not self._state:
            self._state = tray.icon
            if tray.icon not in self._icons:
                self._icons[tray.icon] = QIcon(str(tray_icon_path(tray.icon.value)))
            self.icon.setIcon(self._icons[tray.icon])
        self.icon.setToolTip(tray.tooltip)
        new = shape(tray.menu)
        if new != self._shape:
            self._shape = new
            self.menu.clear()
            self._actions = []
            self._build(self.menu, tray.menu)
        self._update(iter(self._actions), tray.menu)
        if not self.icon.isVisible():
            self.icon.show()

    def _build(self, menu: QMenu, entries: Sequence[MenuEntry]) -> None:
        for e in entries:
            if e.separator:
                self._actions.append(menu.addSeparator())
            elif e.children:
                sub = menu.addMenu(e.label)
                self._actions.append(sub.menuAction())
                self._build(sub, e.children)
            else:
                action: Any = menu.addAction(e.label)
                action.triggered.connect(lambda _on=False, name=e.action: self.on_action(name))
                self._actions.append(action)

    def _update(self, actions: object, entries: Sequence[MenuEntry]) -> None:
        for e in entries:
            action: QAction = next(actions)  # type: ignore[call-overload]
            if e.separator:
                continue
            if action.text() != e.label:
                action.setText(e.label)
            if action.isEnabled() != e.enabled:
                action.setEnabled(e.enabled)
            if e.children:
                self._update(actions, e.children)

    def _activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.on_action("open")

    # --- notifications ----------------------------------------------------------------------
    def notify(
        self,
        kind: NotificationKind,
        title_key: str,
        body_key: str,
        args: dict[str, str],
        on_click: Callable[[], None] | None = None,
    ) -> None:
        icon = {
            NotificationKind.ERROR: QSystemTrayIcon.MessageIcon.Critical,
            NotificationKind.NEEDS_ACTION: QSystemTrayIcon.MessageIcon.Warning,
        }.get(kind, QSystemTrayIcon.MessageIcon.Information)
        self._clicked = on_click  # Qt doesn't say which one was clicked: the newest
        self.icon.showMessage(t(title_key, **args), t(body_key, **args), icon, NOTICE_MS)
        log.info("notified: %s", kind.value)

    def _message_clicked(self) -> None:
        if self._clicked is not None:
            self._clicked()

    def close(self) -> None:
        self.icon.hide()
        self.icon.deleteLater()
        self.menu.deleteLater()

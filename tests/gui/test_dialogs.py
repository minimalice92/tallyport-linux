# SPDX-License-Identifier: Apache-2.0
"""The dialogs as the user gets them: really open, clicked and typed into. The other
tests put a stand-in there, and so missed a name dialog that opened with no height."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

pytest.importorskip("PySide6")

try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton
except ImportError:
    pytest.skip("PySide6's native libraries are unavailable", allow_module_level=True)

from tallyport.gui.about import AboutDialog
from tallyport.gui.connections import ConnectionsPage
from tallyport.gui.helpview import HelpDialog
from tallyport.gui.widgets import Combo, Dialog, NameEdit, ask_text, confirm, show_message
from tallyport.ui.controller import TrayController
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t

from .test_connections import CHK, CHK_KEY, account_widget, page, pump

__all__ = ["page"]  # the fixture
TRIES = 40


def when_open(act: Callable[[Dialog], None]) -> None:
    """Run `act` once a dialog is on the screen, then make sure that it closes."""

    def look(left: int = TRIES) -> None:
        open_ = [w for w in QApplication.topLevelWidgets() if isinstance(w, Dialog)]
        dlg = next((w for w in open_ if w.isVisible()), None)
        if dlg is None:
            assert left, "no dialog opened"
            QTimer.singleShot(25, lambda: look(left - 1))
            return
        try:
            act(dlg)
        finally:
            if dlg.isVisible():  # an answered one keeps its answer
                dlg.reject()

    QTimer.singleShot(0, look)


def cut_off(dlg: Dialog) -> list[str]:
    """What the user can't see or click: outside the dialog, or squeezed to nothing."""
    shown = [w for w in dlg.findChildren(QPushButton) + dlg.findChildren(QLineEdit)]
    return [
        w.accessibleName() or getattr(w, "text", str)()
        for w in shown
        if w.isVisible()
        and w.parentWidget() is dlg
        and (not dlg.rect().contains(w.geometry()) or w.height() < w.minimumSizeHint().height())
    ]


def type_name(name: str, how: str) -> Callable[[Dialog], None]:
    def act(dlg: Dialog) -> None:
        assert cut_off(dlg) == []
        field = dlg.findChild(QLineEdit)
        QTest.keyClicks(field, name)
        if how == "enter":
            QTest.keyClick(field, Qt.Key.Key_Return)
            return
        key = "button.ok" if how == "ok" else "button.cancel"
        b = next(b for b in dlg.findChildren(QPushButton) if b.text() == t(key))
        QTest.mouseClick(b, Qt.MouseButton.LeftButton)

    return act


@pytest.mark.parametrize("how", ["ok", "enter"])
def test_add_a_group_with_the_button(
    qapp: Any, ctl: TrayController, page: ConnectionsPage, how: str
) -> None:
    when_open(type_name("Trips", how))
    add = next(b for b in page.findChildren(QPushButton) if b.text() == t("gui.groups.add"))
    QTest.mouseClick(add, Qt.MouseButton.LeftButton)
    pump(qapp)
    assert "Trips" in ctl.s.data.groups()
    assert "Trips" in [e.text() for e in page.findChildren(NameEdit)]


@pytest.mark.parametrize("how", ["ok", "enter"])
def test_put_an_account_in_a_new_group(
    qapp: Any, ctl: TrayController, page: ConnectionsPage, how: str
) -> None:
    when_open(type_name("Trips", how))
    combo = account_widget(page, CHK, Combo, "group")
    combo.activated.emit(combo.count() - 1)  # "New group…"
    pump(qapp)
    assert next(a for a in ctl.s.data.accounts() if a.account_key == CHK_KEY).group == "Trips"


def test_cancel_adds_nothing(qapp: Any, ctl: TrayController, page: ConnectionsPage) -> None:
    before = ctl.s.data.groups()
    when_open(type_name("Trips", "cancel"))
    add = next(b for b in page.findChildren(QPushButton) if b.text() == t("gui.groups.add"))
    QTest.mouseClick(add, Qt.MouseButton.LeftButton)
    pump(qapp)
    assert ctl.s.data.groups() == before


@pytest.mark.parametrize("words", ["Short.", "Long. " * 80])
def test_shared_dialogs_show_all_of_themselves(qapp: Any, words: str) -> None:
    seen: list[list[str]] = []

    def check(dlg: Dialog) -> None:
        seen.append(cut_off(dlg))

    for ask in (
        lambda: show_message(None, UserMessage(words, "", is_error=False)),
        lambda: confirm(None, "Title", words, "Yes"),
        lambda: ask_text(None, words),
    ):
        when_open(check)
        ask()
    assert seen == [[], [], []]


def test_help_and_about_show_all_of_themselves(qapp: Any, ctl: TrayController) -> None:
    for dlg in (HelpDialog(None, ctl), AboutDialog(None, ctl.s)):
        dlg.show()
        pump(qapp)
        assert cut_off(dlg) == []
        dlg.close()

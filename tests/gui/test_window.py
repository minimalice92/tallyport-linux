# SPDX-License-Identifier: Apache-2.0
"""The main window: the four tabs, show_tab, closing (hide or quit), the message
banners with Copy details and Dismiss, and the General page's sync button, the
re-login button and the update banner."""

from __future__ import annotations

import os
from typing import Any

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget
except ImportError:  # The wheel needs libEGL, which a bare runner lacks even offscreen.
    pytest.skip("PySide6's native libraries are unavailable", allow_module_level=True)

from tallyport.contracts.services import ReleaseInfo
from tallyport.contracts.worker import Command
from tallyport.gui.theme import Theme
from tallyport.gui.window import MainWindow
from tallyport.ui.controller import TrayController
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t

from .conftest import FIXTURE_NOW, pump


def window(
    ctl: TrayController,
    qapp: QApplication,
    tmp_path: Any,
    *,
    close_to_tray: Any = lambda: True,
    on_quit: Any = lambda: None,
) -> tuple[MainWindow, list[str]]:
    quits: list[str] = []
    w = MainWindow(
        ctl,
        Theme(qapp, tmp_path / "icons"),
        close_to_tray=close_to_tray,
        on_quit=lambda: (on_quit(), quits.append("quit")),
        on_help=lambda: None,
        on_about=lambda: None,
    )
    ctl.listeners.append(w)
    return w, quits


def button_with(widget: QWidget, text: str) -> QPushButton:
    return next(b for b in widget.findChildren(QPushButton) if b.text() == text)


def banners(w: MainWindow) -> list[QWidget]:
    return [w.messages.itemAt(i).widget() for i in range(w.messages.count())]


def test_the_four_tabs_and_show_tab(qapp: QApplication, ctl: TrayController, tmp_path: Any) -> None:
    w, _ = window(ctl, qapp, tmp_path)
    assert set(w.nav) == {"general", "connections", "activity", "options"}
    for tab in w.nav:
        assert button_with(w, t(f"tab.{tab}")) is not None
    w.show_tab("connections")
    assert w.stack.currentWidget() is w.connections
    assert w.nav["connections"].isChecked()
    w.show_tab("options")
    assert w.stack.currentWidget() is w.settings


def test_closing_hides_when_close_to_tray_says_so(
    qapp: QApplication, ctl: TrayController, tmp_path: Any
) -> None:
    w, quits = window(ctl, qapp, tmp_path, close_to_tray=lambda: True)
    w.show()
    w.close()
    assert w.isHidden()
    assert quits == []


def test_closing_quits_when_close_to_tray_says_no(
    qapp: QApplication, ctl: TrayController, tmp_path: Any
) -> None:
    w, quits = window(ctl, qapp, tmp_path, close_to_tray=lambda: False)
    w.show()
    w.close()
    assert quits == ["quit"]


def test_a_problem_stays_with_copy_details(
    qapp: QApplication, ctl: TrayController, tmp_path: Any
) -> None:
    w, _ = window(ctl, qapp, tmp_path)
    msg = UserMessage("It broke", "", "ERR_X")
    w.show_message(msg)
    banner = banners(w)[-1]
    copy = button_with(banner, t("button.copy_details").replace("&", ""))
    copy.click()
    assert QApplication.clipboard().text() == msg.details
    assert "ERR_X" in QApplication.clipboard().text()


def test_good_news_has_no_copy_button(
    qapp: QApplication, ctl: TrayController, tmp_path: Any
) -> None:
    w, _ = window(ctl, qapp, tmp_path)
    w.show_message(UserMessage("All well", "", is_error=False))
    banner = banners(w)[-1]
    assert not banner.findChildren(QPushButton) or all(
        b.text() == t("gui.dismiss") for b in banner.findChildren(QPushButton)
    )


def test_at_most_three_messages_and_dismiss_removes_one(
    qapp: QApplication, ctl: TrayController, tmp_path: Any
) -> None:
    w, _ = window(ctl, qapp, tmp_path)
    for i in range(4):
        w.show_message(UserMessage(f"problem {i}", "", "ERR"))
    assert w.messages.count() == 3
    first = banners(w)[0]
    button_with(first, t("gui.dismiss")).click()
    assert w.messages.count() == 2


def test_sync_now_starts_one_sync_and_hides_while_syncing(
    qapp: QApplication, ctl: TrayController, tmp_path: Any, spawner: Any
) -> None:
    w, _ = window(ctl, qapp, tmp_path)
    w.show()
    w.show_tab("general")
    sync = button_with(w.general, t("gui.sync_now"))
    cancel = button_with(w.general, t("general.cancel").replace("&", ""))
    sync.click()
    pump(qapp)
    assert len(spawner.started) == 1
    assert spawner.last.args[1] == Command.SYNC.value
    assert ctl.syncing
    assert sync.isHidden() and not cancel.isHidden()
    assert w.general.headline.text() == t("gui.general.syncing")
    spawner.last.finish(0)
    ctl.tick()
    pump(qapp)
    assert not ctl.syncing
    assert not sync.isHidden() and cancel.isHidden()
    assert w.general.headline.text() != t("gui.general.syncing")


def test_the_relogin_button_is_only_for_a_bank_that_needs_it(
    qapp: QApplication, ctl: TrayController, tmp_path: Any
) -> None:
    w, _ = window(ctl, qapp, tmp_path)
    needed = [b for b in ctl.status.active_banks if b.health in ("login_required", "needs_action")]
    assert needed  # the fixture has one
    buttons = [
        b for b in w.general.findChildren(QPushButton) if b.text() == t("gui.general.relogin")
    ]
    assert len(buttons) == len(needed)


def test_the_update_banner_when_a_release_is_set(
    qapp: QApplication, ctl: TrayController, tmp_path: Any
) -> None:
    w, _ = window(ctl, qapp, tmp_path)
    ctl.release = ReleaseInfo(
        version="9.9.9",
        url="https://example.invalid",
        published_at=FIXTURE_NOW,
        installer_sha256=None,
        notes_markdown="",
    )
    w.general.refresh()
    assert any(
        lbl.text() == t("update.available", version="9.9.9")
        for lbl in w.general.findChildren(QLabel)
    )

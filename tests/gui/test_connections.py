# SPDX-License-Identifier: Apache-2.0
"""The Connections page against the fixture database: cards per bank, names and
groups saved at once through the real UserDataStore, the worker-backed actions
(remove, add a bank, purge) behind patched confirmations, and the browser wait."""

from __future__ import annotations

import dataclasses
import os
from typing import Any

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLabel, QPushButton, QWidget
except ImportError:  # The wheel needs libEGL, which a bare runner lacks even offscreen.
    pytest.skip("PySide6's native libraries are unavailable", allow_module_level=True)

from tallyport.contracts.provider import Limits
from tallyport.contracts.worker import Command
from tallyport.gui.connections import ConnectionsPage
from tallyport.gui.widgets import Card, Combo, NameEdit, Switch
from tallyport.testing.fakes import FakeMutex
from tallyport.ui import connections as model
from tallyport.ui.controller import TrayController
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t
from tallyport.ui.services import Services
from tallyport.worker import activity

from .conftest import pump


class Heard:
    """The controller's messages, as the user would see them."""

    def __init__(self, c: TrayController) -> None:
        self.items: list[UserMessage] = []
        c.listeners.append(self)

    def message(self, msg: UserMessage) -> None:
        self.items.append(msg)


@pytest.fixture
def page(ctl: TrayController) -> ConnectionsPage:
    return ConnectionsPage(ctl)


def bank_edits(page: ConnectionsPage) -> list[NameEdit]:
    return [e for e in page.findChildren(NameEdit) if e.property("role") == "bank"]


def bank_edit(page: ConnectionsPage, name: str) -> NameEdit:
    return next(e for e in bank_edits(page) if e.text() == name)


def card_of(w: QWidget) -> Card:
    p = w.parentWidget()
    while p is not None and not p.property("card"):
        p = p.parentWidget()
    assert p is not None
    return p


def card_button(page: ConnectionsPage, bank_name: str, key: str) -> QPushButton:
    card = card_of(bank_edit(page, bank_name))
    return next(b for b in card.findChildren(QPushButton) if b.text() == t(key))


def account_widget(page: ConnectionsPage, label: str, kind: type, column: str) -> Any:
    name = f"{t(f'gui.connections.col_{column}')}: {label}"
    return next(w for w in page.findChildren(kind) if w.accessibleName() == name)


def rename(edit: NameEdit, text: str) -> None:
    edit.setText(text)
    edit.editingFinished.emit()


CHK = "Everyday checking ••0000"  # acc_chk (acct_checking01) on the active Platypus connection
CHK_KEY = "acct_checking01"


def test_a_card_per_bank_with_its_accounts(
    qapp: Any, ctl: TrayController, page: ConnectionsPage
) -> None:
    banks = {b.name for b in ctl.status.active_banks}
    assert banks == {"First Platypus Bank", "Family login", "Houndstooth Bank"}
    assert {e.text() for e in bank_edits(page)} == banks
    accounts = ctl.s.data.accounts()
    labels = [model.mask_label(a.nickname, a.mask) for a in accounts]
    shown = {
        w.accessibleName() for w in page.findChildren(NameEdit) if w.property("role") != "bank"
    }
    for label in labels:
        assert any(name.endswith(f": {label}") for name in shown)


def test_rename_bank_writes_and_shows(
    qapp: Any, ctl: TrayController, page: ConnectionsPage
) -> None:
    rename(bank_edit(page, "First Platypus Bank"), "My Platypi")
    pump(qapp)
    bank = ctl.s.data.status().bank("item_platypus")
    assert bank is not None and bank.name == "My Platypi"
    assert bank_edit(page, "My Platypi") is not None


def test_empty_bank_name_goes_back_to_the_bank(
    qapp: Any, ctl: TrayController, page: ConnectionsPage
) -> None:
    rename(bank_edit(page, "First Platypus Bank"), "My Platypi")
    pump(qapp)
    rename(bank_edit(page, "My Platypi"), "")
    pump(qapp)
    bank = ctl.s.data.status().bank("item_platypus")
    assert bank is not None and bank.name == "First Platypus Bank"


def test_rename_account_writes_and_shows(
    qapp: Any, ctl: TrayController, page: ConnectionsPage
) -> None:
    rename(account_widget(page, CHK, NameEdit, "name"), "Daily spending")
    pump(qapp)
    acc = next(a for a in ctl.s.data.accounts() if a.account_key == CHK_KEY)
    assert acc.nickname == "Daily spending"
    assert account_widget(page, "Daily spending ••0000", NameEdit, "name") is not None


def test_choose_a_group_for_an_account(
    qapp: Any, ctl: TrayController, page: ConnectionsPage
) -> None:
    combo = account_widget(page, CHK, Combo, "group")
    combo.activated.emit(combo.findText("Family"))
    pump(qapp)
    acc = next(a for a in ctl.s.data.accounts() if a.account_key == CHK_KEY)
    assert acc.group == "Family"


def test_new_group_through_ask_text(
    qapp: Any, ctl: TrayController, page: ConnectionsPage, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tallyport.gui.connections as gui_conn

    asked: list[str] = []
    monkeypatch.setattr(
        gui_conn, "ask_text", lambda parent, prompt, *a, **k: asked.append(prompt) or "Trips"
    )
    combo = account_widget(page, CHK, Combo, "group")
    combo.activated.emit(combo.count() - 1)  # "New group…"
    pump(qapp)
    assert asked == [t("gui.connections.new_group_prompt")]
    assert "Trips" in ctl.s.data.groups()
    acc = next(a for a in ctl.s.data.accounts() if a.account_key == CHK_KEY)
    assert acc.group == "Trips"


def test_rename_a_group_and_its_accounts_follow(
    qapp: Any, ctl: TrayController, page: ConnectionsPage
) -> None:
    edit = next(
        e
        for e in page.findChildren(NameEdit)
        if e.accessibleName() == t("connections.rename_group_prompt", group="Family")
    )
    rename(edit, "Household")
    pump(qapp)
    groups = ctl.s.data.groups()
    assert "Household" in groups and "Family" not in groups
    moved = {a.account_key for a in ctl.s.data.accounts() if a.group == "Household"}
    assert moved == {"acct_family0001", "acct_mortgage01"}


def test_a_group_name_that_exists_is_told(
    qapp: Any, ctl: TrayController, page: ConnectionsPage
) -> None:
    heard = Heard(ctl)
    edit = next(
        e
        for e in page.findChildren(NameEdit)
        if e.accessibleName() == t("connections.rename_group_prompt", group="Family")
    )
    rename(edit, "Personal")
    pump(qapp)
    assert [m.text for m in heard.items] == [t("gui.connections.duplicate_group", group="Personal")]
    assert "Family" in ctl.s.data.groups()


def test_an_empty_group_can_be_removed(
    qapp: Any, ctl: TrayController, page: ConnectionsPage
) -> None:
    ctl.s.user_data.add_group("Spare")
    page.refresh()
    pump(qapp)
    removes = [b for b in page.findChildren(QPushButton) if b.text() == t("gui.groups.remove")]
    enabled = [b for b in removes if b.isEnabled()]
    assert len(enabled) == 1  # only the empty group may be removed
    enabled[0].click()
    pump(qapp)
    assert "Spare" not in ctl.s.data.groups()


def test_a_group_with_accounts_cannot_be_removed(
    qapp: Any, ctl: TrayController, page: ConnectionsPage
) -> None:
    removes = [b for b in page.findChildren(QPushButton) if b.text() == t("gui.groups.remove")]
    assert len(removes) == 2  # Personal and Family, both with accounts
    assert not any(b.isEnabled() for b in removes)


def test_track_off_writes_and_offers_to_delete_history(
    qapp: Any,
    ctl: TrayController,
    page: ConnectionsPage,
    monkeypatch: pytest.MonkeyPatch,
    spawner: Any,
) -> None:
    import tallyport.gui.connections as gui_conn

    asked: list[tuple[str, str, bool]] = []

    def fake_confirm(parent: Any, title: str, text: str, yes: str, **kw: Any) -> bool:
        asked.append((title, text, yes == t("gui.connections.purge")))
        return False  # no

    monkeypatch.setattr(gui_conn, "confirm", fake_confirm)
    acc = next(a for a in ctl.s.data.accounts() if a.account_key == CHK_KEY)
    track = account_widget(page, model.account_label(acc), Switch, "track")
    track.click()
    pump(qapp)
    assert [a.included for a in ctl.s.data.accounts() if a.account_key == CHK_KEY] == [False]
    assert asked and asked[0][2]  # the purge question was offered
    assert spawner.started == []  # a "no" starts nothing


def test_only_a_yes_starts_the_purge(
    qapp: Any,
    ctl: TrayController,
    page: ConnectionsPage,
    monkeypatch: pytest.MonkeyPatch,
    spawner: Any,
) -> None:
    import tallyport.gui.connections as gui_conn

    monkeypatch.setattr(gui_conn, "confirm", lambda *a, **k: True)
    acc = next(a for a in ctl.s.data.accounts() if a.account_key == CHK_KEY)
    account_widget(page, model.account_label(acc), Switch, "track").click()
    pump(qapp)
    assert len(spawner.started) == 1
    want = model.purge_args(CHK_KEY)
    args = spawner.last.args
    assert args[1 : args.index("--status-file")] == want  # all of it: nothing extra


def test_remove_bank_cancel_starts_nothing(
    qapp: Any,
    ctl: TrayController,
    page: ConnectionsPage,
    monkeypatch: pytest.MonkeyPatch,
    spawner: Any,
) -> None:
    import tallyport.gui.connections as gui_conn

    monkeypatch.setattr(gui_conn, "confirm_option", lambda *a, **k: None)
    card_button(page, "First Platypus Bank", "gui.connections.remove").click()
    pump(qapp)
    assert spawner.started == []


@pytest.mark.parametrize("keep", [True, False])
def test_remove_bank_runs_remove_with_the_choice(
    qapp: Any,
    ctl: TrayController,
    page: ConnectionsPage,
    monkeypatch: pytest.MonkeyPatch,
    spawner: Any,
    keep: bool,
) -> None:
    import tallyport.gui.connections as gui_conn

    monkeypatch.setattr(gui_conn, "confirm_option", lambda *a, **k: keep)
    card_button(page, "First Platypus Bank", "gui.connections.remove").click()
    pump(qapp)
    assert len(spawner.started) == 1
    want = model.remove_args("item_platypus", keep_data=keep)
    args = spawner.last.args
    assert args[1 : args.index("--status-file")] == want  # all of it: nothing extra


def test_add_bank_no_starts_nothing(
    qapp: Any,
    ctl: TrayController,
    page: ConnectionsPage,
    monkeypatch: pytest.MonkeyPatch,
    spawner: Any,
) -> None:
    import tallyport.gui.connections as gui_conn

    monkeypatch.setattr(gui_conn, "confirm", lambda *a, **k: False)
    page.add.click()
    pump(qapp)
    assert spawner.started == []


def test_add_bank_yes_starts_exactly_one_link(
    qapp: Any,
    ctl: TrayController,
    page: ConnectionsPage,
    monkeypatch: pytest.MonkeyPatch,
    spawner: Any,
) -> None:
    import tallyport.gui.connections as gui_conn

    monkeypatch.setattr(gui_conn, "confirm", lambda *a, **k: True)
    page.add.click()
    pump(qapp)
    assert len(spawner.started) == 1
    assert spawner.last.args[1] == Command.LINK.value


def test_nothing_starts_when_the_budget_is_used_up(
    qapp: Any,
    ctl: TrayController,
    services: Services,
    monkeypatch: pytest.MonkeyPatch,
    spawner: Any,
) -> None:
    import tallyport.gui.connections as gui_conn

    used = ctl.status.overall.connections_used
    services.limits = Limits(
        max_connections=used,
        slots_returned_on_removal=False,
        warn_when_remaining=2,
        production_request_is_one_way=True,
    )
    page = ConnectionsPage(ctl)
    heard = Heard(ctl)
    monkeypatch.setattr(gui_conn, "confirm", lambda *a, **k: pytest.fail("must not be asked"))
    page.add.click()
    assert spawner.started == []
    assert [m.text for m in heard.items] == [t("connections.budget_none")]


def test_while_a_link_waits(
    qapp: Any,
    ctl: TrayController,
    services: Services,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tallyport.gui.connections as gui_conn

    FakeMutex.held.add("sync-test")
    services.activity_path = tmp_path / "activity.json"
    activity.announce(services.activity_path, "link", 7)
    ctl.tick()
    assert ctl.linking
    page = ConnectionsPage(ctl)
    assert any(w.text() == t("gui.link.waiting") for w in page.findChildren(QLabel))
    assert not page.add.isEnabled()
    for key in ("relogin", "accounts", "replace", "remove"):
        for b in page.findChildren(QPushButton):
            if b.text() == t(f"gui.connections.{key}"):
                assert not b.isEnabled()
    calls: list[bool] = []
    monkeypatch.setattr(ctl, "cancel_link", lambda: (calls.append(True), True)[1])
    monkeypatch.setattr(gui_conn, "confirm", lambda *a, **k: False)
    stop = next(b for b in page.findChildren(QPushButton) if b.text() == t("gui.link.stop"))
    stop.click()
    assert calls == []  # no, so cancel_link was not called
    monkeypatch.setattr(gui_conn, "confirm", lambda *a, **k: True)
    stop.click()
    assert calls == [True]  # yes: cancel_link runs


def test_a_refresh_while_a_name_is_typed_keeps_the_text(
    qapp: Any, ctl: TrayController, page: ConnectionsPage, monkeypatch: pytest.MonkeyPatch
) -> None:
    edit = bank_edit(page, "First Platypus Bank")
    monkeypatch.setattr(page, "focusWidget", lambda: edit)
    monkeypatch.setattr(edit, "hasFocus", lambda: True)
    QTest.keyClicks(edit, "x")
    ctl.s.user_data.add_group("XYZ")  # something to rebuild for
    page.refresh()
    assert edit.text() == "x" + "First Platypus Bank"
    assert any(e is edit for e in page.findChildren(NameEdit))  # the card was not rebuilt


def test_accounts_of_a_removed_bank_are_named_as_such(
    qapp: Any, ctl: TrayController, page: ConnectionsPage
) -> None:
    """They keep their names and groups, but no bank on the page has them."""
    rows = [a for a in ctl.s.data.accounts() if a.group == "Personal"]
    ctl.status = dataclasses.replace(ctl.status, banks=())
    page.refresh()
    pump(qapp)
    texts = [w.text() for w in page.findChildren(QLabel) if not w.isHidden()]
    assert t("gui.groups.count_removed", count=len(rows)) in texts

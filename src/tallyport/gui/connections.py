# SPDX-License-Identifier: Apache-2.0
"""Connections: one card per bank with its accounts, all editable in place, and the
groups the accounts are sorted into.

What each action means is decided in `ui.connections`; Plaid work goes to the worker
(rule 5). A bank is added only by a click and a confirmation, once per click (rule 3).
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable, Container, Sequence
from functools import partial
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from tallyport.contracts.worker import Command, Trigger
from tallyport.gui.widgets import (
    Banner,
    Card,
    Combo,
    Dialog,
    NameEdit,
    Page,
    Pill,
    Switch,
    as_of,
    ask_text,
    button,
    clear,
    confirm,
    confirm_option,
    label,
    line,
    plain,
)
from tallyport.ui import connections as model
from tallyport.ui.connections import AssignModel, BankAction, BankNode, LinkFlow
from tallyport.ui.controller import TrayController
from tallyport.ui.data import AccountRow, BankRow
from tallyport.ui.errors import UserMessage, bank_error
from tallyport.ui.general import bank_health
from tallyport.ui.glossary import t

log = logging.getLogger(__name__)

TONES = {"ok": "ok", "error": "error"}  # every other health needs the user: a warning


def health_pill(b: BankRow, now: Any) -> tuple[str, str]:
    """The words and the tone of a bank's status pill."""
    text = bank_health(b, now)
    if b.health == "ok" and text == t("health.history_loading"):
        return text, "info"
    if b.health == "ok" and text != t("health.ok"):
        return text, "warn"
    return text, TONES.get(b.health, "warn")


def note(text: str) -> UserMessage:
    return UserMessage(text, "", is_error=False)


class AssignDialog(Dialog):
    """After a link: which accounts to track, and each one's name and group."""

    def __init__(self, parent: QWidget | None, m: AssignModel) -> None:
        super().__init__(parent, t("assign.title", bank=m.bank), width=680)
        self.m = m
        self.add_text(t("assign.intro"), "muted")
        self.conn_name = QLineEdit(m.connection_name)
        self.conn_name.setPlaceholderText(m.bank)
        self.add_field(t("assign.connection_name"), self.conn_name)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        for col, key in enumerate(
            ("assign.col_include", "assign.col_account", "assign.col_nickname", "assign.col_group")
        ):
            grid.addWidget(label(t(key), "column"), 0, col)
        self.fields: list[tuple[Switch, QLineEdit, Combo]] = []
        for i, r in enumerate(m.rows, 1):
            at_bank = model.mask_label(r.plaid_name, r.mask)
            track = Switch(at_bank, r.included)
            name = QLineEdit(r.nickname)
            name.setAccessibleName(f"{t('assign.col_nickname')}: {at_bank}")
            group = Combo()
            group.setEditable(True)
            group.addItems(m.groups)
            group.setCurrentText(r.group)
            group.setAccessibleName(f"{t('assign.col_group')}: {at_bank}")
            for col, w in enumerate((track, label(at_bank), name, group)):
                grid.addWidget(w, i, col)
            self.fields.append((track, name, group))
        grid.setColumnStretch(2, 1)
        self.body.addLayout(grid)
        self.add_button(t("button.cancel"), self.reject)
        self.add_button(t("button.ok"), self._ok, kind="primary", default=True)

    def _ok(self) -> None:
        self.m.connection_name = self.conn_name.text()
        for r, (track, name, group) in zip(self.m.rows, self.fields, strict=True):
            r.included, r.nickname, r.group = track.isChecked(), name.text(), group.currentText()
        problems = self.m.validate()
        if problems:
            self.show_problem(problems[0])
            return
        self.accept()


class MatchDialog(Dialog):
    """Which new account carries on each old account's history (F38). It can't be
    cancelled: the new connection already exists, so the replacement is always applied."""

    def __init__(self, parent: QWidget | None, m: model.ReplaceModel) -> None:
        super().__init__(parent, t("replace.title"), width=560)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.m = m
        self.add_text(t("replace.intro"), "muted")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.addWidget(label(t("replace.col_old"), "column"), 0, 0)
        grid.addWidget(label(t("replace.col_new"), "column"), 0, 1)
        grid.setColumnStretch(1, 1)
        self.choices: list[Combo] = []
        for i, r in enumerate(m.rows, 1):
            grid.addWidget(label(r.old_label), i, 0)
            combo = Combo()
            combo.addItems(m.choice_labels())
            combo.setCurrentIndex(m.selection(r))
            combo.setAccessibleName(r.old_label)
            grid.addWidget(combo, i, 1)
            self.choices.append(combo)
        self.body.addLayout(grid)
        self.add_button(t("button.ok"), self._ok, kind="primary", default=True)

    def reject(self) -> None:
        """Escape does nothing here."""

    def _ok(self) -> None:
        for i, combo in enumerate(self.choices):
            self.m.choose(i, combo.currentIndex())
        problems = self.m.problems()
        if problems:
            self.show_problem(problems[0])
            return
        self.accept()


class ConnectionsPage(Page):
    tab = "connections"
    wanted = Signal()  # a dialog of this page is about to open: bring the window up

    def __init__(self, c: TrayController) -> None:
        super().__init__(t("tab.connections"))
        self.c = c
        self.link = LinkFlow(
            c.run_command, self._sync, self.open_assign, c.hold_syncs, c.release_syncs
        )
        self.replacing = model.ReplaceFlow(c, self.open_matches)
        self._before_link: dict[str, list[AccountRow]] = {}
        self._doing = ""  # what the running command does, in words
        self._shown: Any = None  # what the cards were built from
        c.on_job_done.append(self._job_done)

        self.used = label("", "muted")
        self.add = button(t("gui.connections.add"), self.start_add, kind="primary")
        self.head.addWidget(self.used)
        self.head.addWidget(self.add)
        self.notice = QVBoxLayout()
        self.cards = QVBoxLayout()
        self.cards.setSpacing(14)
        self.body.addLayout(self.notice)
        self.body.addLayout(self.cards)
        self.body.addStretch(1)
        self.refresh()

    # --- showing ---------------------------------------------------------------------------
    def refresh(self) -> None:
        """Rebuild the cards when something they show has changed. Never under the
        user's hands: a name being typed keeps its field until it is saved."""
        typing = self.focusWidget()
        if isinstance(typing, QLineEdit) and typing.hasFocus() and typing.isModified():
            return
        try:
            accounts = self.c.s.data.accounts()
            groups = self.c.s.data.groups()
        except Exception:
            log.exception("could not read accounts")
            return
        now = self.c.now()
        busy = self.c.is_busy()
        nodes = model.tree(self.c.status, accounts, worker_busy=busy)
        budget = model.budget(self.c.status, self.c.s.limits)
        state = (self.c.linking, self.c.syncing, busy, self._doing if busy else "")
        whens = tuple(as_of(n.bank.data_as_of, now) for n in nodes)
        pills = tuple(health_pill(n.bank, now) for n in nodes)
        shown = (tuple(nodes), tuple(groups), budget, state, whens, pills)
        if shown == self._shown:
            return
        self._shown = shown
        at = self.verticalScrollBar().value()
        self.used.setText(
            t("gui.connections.used", used=budget.used, limit=budget.limit)
            if budget.limit is not None
            else t("general.connections_unlimited", used=budget.used)
        )
        self.add.setEnabled(not busy)
        self._show_notice(busy)
        clear(self.cards)
        for node, when, pill in zip(nodes, whens, pills, strict=True):
            self.cards.addWidget(self._bank_card(node, groups, when, pill))
        if not nodes:
            self.cards.addWidget(self._empty_card(busy))
        self.cards.addWidget(
            self._groups_card(groups, accounts, {n.bank.connection_id for n in nodes})
        )
        QTimer.singleShot(0, lambda: self.verticalScrollBar().setValue(at))

    def progress_changed(self) -> None:
        """Syncing started or ended: the buttons follow."""
        self.refresh()

    def _show_notice(self, busy: bool) -> None:
        clear(self.notice)
        if self.c.linking:
            stop = button(t("gui.link.stop"), self.stop_link)
            self.notice.addWidget(
                Banner(t("gui.link.waiting"), title=t("gui.link.waiting_title"), actions=[stop])
            )
        elif self.c.syncing:
            self.notice.addWidget(Banner(t("gui.syncing"), "muted"))
        elif busy:
            self.notice.addWidget(Banner(self._doing or t("gui.busy"), "muted"))

    def _empty_card(self, busy: bool) -> Card:
        card = Card()
        card.body.setSpacing(12)
        card.body.addSpacing(18)
        for text, role in (
            (t("gui.connections.empty_title"), "headline"),
            (t("gui.connections.empty"), "muted"),
        ):
            w = label(text, role, wrap=True)
            w.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            card.body.addWidget(w)
        add = button(t("gui.connections.add"), self.start_add, kind="primary")
        add.setEnabled(not busy)
        card.body.addWidget(add, 0, Qt.AlignmentFlag.AlignHCenter)
        card.body.addSpacing(18)
        return card

    def _bank_card(
        self, node: BankNode, groups: Sequence[str], when: str, pill: tuple[str, str]
    ) -> Card:
        b = node.bank
        card = Card()
        name = NameEdit(
            b.name,
            plain(t("connections.rename_prompt")),
            allow_empty=True,  # empty goes back to the bank's own name
            hint=t("gui.connections.name_hint"),
        )
        name.setProperty("role", "bank")
        name.renamed.connect(lambda text, b=b: self._rename_bank(b, text))
        top = QHBoxLayout()
        top.addWidget(name, 1)
        top.addWidget(Pill(*pill))
        card.body.addLayout(top)
        sub = label(when if b.name == b.bank else f"{b.bank} · {when}", "muted")
        card.body.addWidget(sub)
        if b.health != "ok" and b.error_code:
            msg = bank_error(b.error_code, b.name)
            card.body.addWidget(Banner(msg.body.replace("\n\n", "\n"), pill[1]))
        card.body.addWidget(line())
        if node.accounts:
            card.body.addLayout(self._accounts(node, groups))
        else:
            card.body.addWidget(label(t("gui.connections.no_accounts"), "muted"))
        card.body.addWidget(line())
        card.body.addLayout(self._actions(node))
        return card

    def _accounts(self, node: BankNode, groups: Sequence[str]) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        heads = ("col_track", "col_name", "col_account", "col_group")
        for col, key in enumerate(heads):
            head = label(t(f"gui.connections.{key}"), "column")
            if key == "col_name":
                head.setContentsMargins(2, 0, 0, 0)
            if key == "col_track":
                head.setToolTip(t("gui.connections.track.help"))
            grid.addWidget(head, 0, col)
        for i, n in enumerate(node.accounts, 1):
            a = n.account
            track = Switch(f"{t('gui.connections.col_track')}: {n.label}", a.included)
            track.setToolTip(t("gui.connections.track.help"))
            track.clicked.connect(lambda _on=False, a=a: self._toggle(a))
            name = NameEdit(
                a.nickname,
                f"{t('gui.connections.col_name')}: {n.label}",
                hint=t("gui.connections.name_hint"),
            )
            name.renamed.connect(lambda text, a=a: self._rename_account(a, text))
            at_bank = label(model.mask_label(a.plaid_name, a.mask), "muted")
            grid.addWidget(track, i, 0)
            grid.addWidget(name, i, 1)
            grid.addWidget(at_bank, i, 2)
            grid.addWidget(self._group_combo(a, n.label, groups), i, 3)
            if a.closed:
                grid.addWidget(Pill(t("connections.closed")), i, 4)
            elif model.can_purge(a):
                purge = button(
                    t("gui.connections.purge"), partial(self.offer_purge, [a]), kind="link"
                )
                purge.setEnabled(bool(node.actions & {BankAction.DISCONNECT}))
                grid.addWidget(purge, i, 4)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 2)
        grid.setColumnMinimumWidth(3, 150)
        return grid

    def _group_combo(self, a: AccountRow, name: str, groups: Sequence[str]) -> Combo:
        combo = Combo()
        combo.setAccessibleName(f"{t('gui.connections.col_group')}: {name}")
        if not a.group:
            combo.addItem(t("connections.no_group"))
        combo.addItems(list(groups))
        if a.group and a.group not in groups:
            combo.addItem(a.group)
        combo.insertSeparator(combo.count())
        combo.addItem(t("gui.connections.new_group"))
        current = a.group or t("connections.no_group")
        combo.setCurrentText(current)
        last = combo.count() - 1

        def chosen(index: int) -> None:
            if index == last:
                name = ask_text(self, t("gui.connections.new_group_prompt"))
                if not name:
                    combo.setCurrentText(current)
                    return
            else:
                name = combo.itemText(index)
            if name != current:
                self._write(lambda: model.set_group(self.c.s.user_data, [a.account_key], name))

        combo.activated.connect(chosen)
        return combo

    def _actions(self, node: BankNode) -> QHBoxLayout:
        b = node.bank
        box = QHBoxLayout()
        box.setSpacing(8)
        urgent = b.health in ("login_required", "needs_action")
        for text, action, handler, kind, tip in (
            ("relogin", BankAction.RELOGIN, self._relogin, "primary" if urgent else "", ""),
            ("accounts", BankAction.ACCOUNTS, self._update_accounts, "", ""),
            (
                "replace",
                BankAction.REPLACE,
                self._replace,
                "",
                t("gui.connections.replace.help"),
            ),
            ("remove", BankAction.DISCONNECT, self._remove, "danger", ""),
        ):
            if action is BankAction.DISCONNECT:
                box.addStretch(1)
            w = button(t(f"gui.connections.{text}"), partial(handler, b), kind=kind, tip=tip)
            w.setEnabled(action in node.actions)
            box.addWidget(w)
        return box

    def _groups_card(
        self, groups: Sequence[str], accounts: Sequence[AccountRow], banks: Container[str]
    ) -> Card:
        card = Card(t("gui.groups.title"), t("gui.groups.help"))
        card.head.addWidget(button(t("gui.groups.add"), self._add_group))
        grid = QGridLayout()
        grid.setVerticalSpacing(4)
        grid.setHorizontalSpacing(12)
        for i, g in enumerate(groups):
            count = sum(a.group == g for a in accounts)
            now = sum(a.group == g and a.connection_id in banks for a in accounts)
            name = NameEdit(
                g,
                t("connections.rename_group_prompt", group=g),
                hint=t("gui.connections.name_hint"),
            )
            name.renamed.connect(lambda text, g=g: self._rename_group(g, text))
            words = t("gui.groups.count_one") if now == 1 else t("gui.groups.count", count=now)
            if count and not now:  # kept with their names, in case the bank comes back
                words = t("gui.groups.count_removed", count=count)
            remove = button(
                t("gui.groups.remove"),
                partial(self._write, partial(self._remove_group, g)),
                kind="link",
                tip=t("gui.groups.remove.help"),
            )
            remove.setEnabled(count == 0 and len(groups) > 1)
            grid.addWidget(name, i, 0)
            grid.addWidget(label(words, "muted"), i, 1)
            grid.addWidget(remove, i, 2)
        grid.setColumnStretch(0, 1)
        card.body.addLayout(grid)
        return card

    # --- names, groups and tracking: saved at once ------------------------------------------
    def _write(self, change: Callable[[], object], failed: str = "") -> None:
        try:
            change()
        except KeyError, ValueError:
            log.warning("a name or group could not be saved")
            self.c.tell(note(failed or t("gui.connections.edit_failed")))
            self._shown = None  # put the old value back
        self.c.refresh_status()
        QTimer.singleShot(0, self.refresh)  # not while the edited field still runs

    def _rename_bank(self, b: BankRow, text: str) -> None:
        name = text if text != b.bank else ""
        self._write(
            lambda: self.c.s.user_data.set_connection_nickname(b.connection_id, name or None)
        )

    def _rename_account(self, a: AccountRow, text: str) -> None:
        self._write(lambda: self.c.s.user_data.set_account_fields(a.account_key, nickname=text))

    def _rename_group(self, old: str, new: str) -> None:
        self._write(
            lambda: model.rename_group(self.c.s.user_data, old, new),
            t("gui.connections.duplicate_group", group=new),
        )

    def _add_group(self) -> None:
        name = ask_text(self, t("gui.connections.new_group_prompt"))
        if name:
            store: Any = self.c.s.user_data
            self._write(lambda: store.add_group(name))

    def _remove_group(self, name: str) -> None:
        store: Any = self.c.s.user_data
        store.remove_group(name)

    def _toggle(self, a: AccountRow) -> None:
        self._write(lambda: model.toggle_included(self.c.s.user_data, a))
        if a.included:  # just switched off: its history can go too
            self.offer_purge([dataclasses.replace(a, included=False)])

    # --- worker-backed actions --------------------------------------------------------------
    def _sync(self, trigger: Trigger) -> bool:
        return self.c.sync_now(trigger=trigger)

    def _job_done(self, _result: object) -> None:
        self._doing = ""
        QTimer.singleShot(0, self.refresh)

    def _began(self, doing: str = "") -> None:
        self._doing = doing
        self.c.poll_state()
        self.refresh()

    def _may_link(self) -> model.Budget | None:
        """The budget, or None after telling why no link can start now."""
        if self.c.busy():
            return None
        b = model.budget(self.c.status, self.c.s.limits)
        if b.exhausted:
            self.c.tell(note(t("connections.budget_none")))
            return None
        return b

    def start_add(self) -> None:
        """Add a bank: also the first-run set-up's last step."""
        b = self._may_link()
        if b is None:
            return
        text = model.add_bank_confirmation(b)
        yes = t("gui.connections.add")
        if confirm(self, t("gui.connections.add_title"), text, yes) and self.link.begin():
            self._began()

    def _replace(self, bank: BankRow) -> None:
        b = self._may_link()
        if b is None:
            return
        text = model.add_bank_confirmation(b, replacing=bank.name)
        title = t("gui.connections.replace_title", bank=bank.name)
        if confirm(self, title, text, t("gui.connections.replace")) and self.replacing.begin(
            bank.connection_id
        ):
            self._began()

    def _relogin(self, bank: BankRow) -> None:
        if self.c.relogin(bank.connection_id):
            self._began()

    def _update_accounts(self, bank: BankRow) -> None:
        if self.c.busy():
            return
        try:  # some may be de-selected at the bank: compared afterwards
            self._before_link[bank.connection_id] = self.c.s.data.accounts(bank.connection_id)
        except Exception:
            log.exception("could not read accounts")
        if self.link.begin(Command.UPDATE_ACCOUNTS, ["--item", bank.connection_id]):
            self._began()

    def stop_link(self) -> None:
        yes = t("gui.link.stop")
        if (
            confirm(self, t("gui.link.waiting_title"), t("gui.link.stop_confirm"), yes, danger=True)
            and not self.c.cancel_link()
        ):
            self.c.tell(note(t("gui.link.starting")))

    def _remove(self, bank: BankRow) -> None:
        if self.c.busy():
            return
        keep = confirm_option(
            self,
            t("gui.connections.remove_title", bank=bank.name),
            t("gui.connections.remove_confirm"),
            t("gui.connections.remove"),
            t("gui.connections.keep_data"),
            t("gui.connections.keep_data.help"),
            checked=True,
        )
        if keep is None:
            return

        def done(result: Any) -> None:
            if result.ok:
                self.c.tell(note(t("gui.connections.removed", bank=bank.name)))

        if self.c.run_command(model.remove_args(bank.connection_id, keep_data=keep), done):
            self._began(t("gui.connections.removing", bank=bank.name))

    # --- after a link -------------------------------------------------------------------------
    def open_assign(self, item_id: str) -> None:
        before = self._before_link.pop(item_id, None)
        bank = self.c.status.bank(item_id)
        if bank is None:
            self.c.refresh_status()
            bank = self.c.status.bank(item_id)
        if bank is None:
            return
        self.wanted.emit()
        data = self.c.s.data
        m = AssignModel.build(bank, data.accounts(item_id), data.groups())
        if AssignDialog(self.window(), m).ask():
            self._write(lambda: m.save(self.c.s.user_data))
        if before is None:
            return  # a new link: nothing stored yet, so nothing to delete
        excluded = model.newly_excluded(before, data.accounts(item_id))
        if excluded:
            self.offer_purge(excluded)

    def open_matches(self, m: model.ReplaceModel) -> None:
        self.wanted.emit()
        MatchDialog(self.window(), m).ask()

        def done(result: Any) -> None:
            if result.ok:
                self.c.sync_now(trigger=Trigger.LINK)

        self.replacing.apply(m, done)

    # --- deleting an untracked account's history ----------------------------------------------
    def offer_purge(self, accounts: Sequence[AccountRow]) -> None:
        """One question per account: deleting history is permanent. The confirmed ones
        run one after another, one worker command at a time."""
        self._purge_next(
            [
                a.account_key
                for a in accounts
                if confirm(
                    self,
                    t("gui.connections.purge_title"),
                    model.purge_confirmation(a).partition("? ")[2],
                    t("gui.connections.purge"),
                    danger=True,
                )
            ]
        )

    def _purge_next(self, keys: list[str]) -> None:
        if not keys:
            return

        def done(result: Any) -> None:
            if result.ok:
                self.c.tell(note(t("worker.account_purged")))
                self._purge_next(keys[1:])

        if self.c.run_command(model.purge_args(keys[0]), done):
            self._began()


__all__ = ["AssignDialog", "ConnectionsPage", "MatchDialog", "health_pill", "note"]

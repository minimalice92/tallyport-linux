# SPDX-License-Identifier: Apache-2.0
"""General: how things stand, syncing with its progress, and each bank at a glance."""

from __future__ import annotations

import logging
from functools import partial
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QGridLayout, QHBoxLayout, QProgressBar, QVBoxLayout

from tallyport.contracts.worker import Command
from tallyport.gui.connections import health_pill
from tallyport.gui.helpview import show_notes
from tallyport.gui.widgets import Banner, Card, Page, Pill, as_of, button, clear, label, plain, row
from tallyport.ui import pause
from tallyport.ui.controller import TrayController
from tallyport.ui.errors import UserMessage
from tallyport.ui.general import general_model
from tallyport.ui.glossary import t
from tallyport.ui.updates import open_release_page

log = logging.getLogger(__name__)

GAUGE_RANGE = 1000


class GeneralPage(Page):
    tab = "general"
    go = Signal(str)  # open another tab
    stop_link = Signal()

    def __init__(self, c: TrayController) -> None:
        super().__init__(t("tab.general"))
        self.c = c
        self.pills: dict[str, Pill] = {}
        self._was_syncing = False

        self.notice = QVBoxLayout()
        self.body.addLayout(self.notice)

        hero = Card()
        hero.body.setSpacing(4)
        self.headline = label("", "headline", wrap=True)
        self.sync = button(t("gui.sync_now"), self._sync, kind="primary")
        self.cancel = button(plain(t("general.cancel")), self._cancel)
        self.resume = button(plain(t("menu.resume")), c.resume)
        top = QHBoxLayout()
        top.addWidget(self.headline, 1)
        for b in (self.resume, self.cancel, self.sync):
            top.addWidget(b)
        hero.body.addLayout(top)
        self.lines = [label("", "muted", wrap=True) for _ in range(3)]
        for w in self.lines:
            hero.body.addWidget(w)
        self.gauge = QProgressBar()
        self.gauge.setRange(0, GAUGE_RANGE)
        self.gauge.setTextVisible(False)
        self.gauge.setAccessibleName(t("general.col_progress"))
        self.doing = label("", "muted", wrap=True)
        hero.body.addSpacing(6)
        hero.body.addWidget(self.gauge)
        hero.body.addWidget(self.doing)
        self.newest = QCheckBox(plain(t("general.refresh")))
        hero.body.addWidget(self.newest)
        self.body.addWidget(hero)

        self.banks = Card(t("gui.general.banks"))
        self.banks.head.addWidget(
            button(t("gui.general.open_connections"), lambda: self.go.emit("connections"))
        )
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(10)
        self.grid.setColumnStretch(0, 1)
        self.banks.body.addLayout(self.grid)
        self.used = label("", "muted", wrap=True)
        self.banks.body.addWidget(self.used)
        self.body.addWidget(self.banks)

        self.check = button(t("gui.general.check_updates"), self._check, kind="link")
        self.checked = label("", "muted")
        self.body.addLayout(row(self.check, self.checked, 1))
        self.body.addStretch(1)
        self.refresh()

    # --- showing ---------------------------------------------------------------------------
    def refresh(self) -> None:
        c = self.c
        now = c.now()
        next_run = None
        if c.s.scheduler is not None:
            try:
                next_run = c.s.scheduler.next_run()
            except Exception:
                log.exception("could not read the next run time")
        try:
            paused = str(c.s.settings.get(pause.KEY) or "")
        except Exception:
            paused = ""
        m = general_model(c.status, c.last_run, next_run, paused, c.s.limits, now)
        self.headline.setText(m.headline)
        for w, text in zip(self.lines, (m.data_as_of, m.next_sync, m.last_result), strict=True):
            w.setText(text)
            w.setVisible(bool(text))
        self.resume.setVisible(c.paused())
        self._show_notice()
        clear(self.grid)
        self.pills = {}
        for i, b in enumerate(c.status.active_banks):
            pill = Pill(*health_pill(b, now))
            self.pills[b.connection_id] = pill
            self.grid.addWidget(label(b.name, "heading"), i, 0)
            self.grid.addWidget(
                label(as_of(b.data_as_of, now), "muted"),
                i,
                1,
            )
            self.grid.addWidget(pill, i, 2)
            if b.health in ("login_required", "needs_action"):
                item = b.connection_id
                again = button(t("gui.general.relogin"), partial(c.relogin, item))
                again.setEnabled(not c.is_busy())
                self.grid.addWidget(again, i, 3)
        self.used.setText("\n".join(x for x in (m.connections, m.connections_warning) if x))
        self.progress_changed()

    def _show_notice(self) -> None:
        clear(self.notice)
        if self.c.linking:
            stop = button(t("gui.link.stop"), self.stop_link.emit)
            self.notice.addWidget(
                Banner(t("gui.link.waiting"), title=t("gui.link.waiting_title"), actions=[stop])
            )
        release = self.c.release
        if release is not None:
            self.notice.addWidget(
                Banner(
                    t("update.available", version=release.version),
                    actions=[
                        button(
                            plain(t("update.whats_new")),
                            lambda: show_notes(self, release, lambda: open_release_page(release)),
                        ),
                        button(plain(t("update.download")), lambda: open_release_page(release)),
                    ],
                )
            )

    def progress_changed(self) -> None:
        p, syncing = self.c.progress, self.c.syncing
        busy = self.c.is_busy()
        self.sync.setVisible(not syncing)
        self.sync.setEnabled(not busy)
        self.cancel.setVisible(syncing)
        self.cancel.setEnabled(syncing and not (p is not None and p.cancel_requested))
        self.gauge.setVisible(syncing)
        self.doing.setVisible(syncing)
        may = self.c.refresh_allowed()
        self.newest.setVisible(not syncing)
        self.newest.setEnabled(not busy and may)
        self.newest.setToolTip("" if may else t("general.refresh_wait"))
        if syncing:
            self.headline.setText(t("gui.general.syncing"))
            self.gauge.setValue(p.gauge if p is not None else 0)
            self.doing.setText(p.label if p is not None else "")
            names = {b.connection_id: b.name for b in self.c.status.active_banks}
            for line in p.banks if p is not None else ():
                pill = self.pills.get(line.connection_id)
                if pill is not None:
                    # The row already names the bank.
                    text = line.text.removeprefix(f"{names.get(line.connection_id)}: ")
                    pill.set(f"{text[:1].upper()}{text[1:]} ({round(line.percent)}%)", "info")
        elif self._was_syncing:
            self._was_syncing = False
            self.refresh()  # the banks' own words come back
        self._was_syncing = syncing

    # --- actions ---------------------------------------------------------------------------
    def _sync(self) -> None:
        newest = self.newest.isChecked() and self.c.refresh_allowed()
        if self.c.sync_now(refresh=newest):
            self.newest.setChecked(False)
        self.c.poll_state()
        self.progress_changed()

    def _cancel(self) -> None:
        if self.c.cancel_sync():
            self.cancel.setEnabled(False)

    def _check(self) -> None:
        def done(result: Any) -> None:
            self.check.setEnabled(True)
            self.c.refresh_status()  # the update watcher reads the answer
            if not result.ok:
                self.checked.setText("")
                self.c.tell(
                    UserMessage(t("gui.general.check_failed"), "", result.error_code or "UPDATE")
                )
            elif self.c.release is None:
                self.checked.setText(t("gui.general.newest"))
            else:
                self.checked.setText("")

        if self.c.busy():
            return
        if self.c.run_command([Command.CHECK_UPDATE.value], done, quiet=True):
            self.check.setEnabled(False)
            self.checked.setText(t("gui.general.checking"))

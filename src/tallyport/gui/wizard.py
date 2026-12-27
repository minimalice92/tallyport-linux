# SPDX-License-Identifier: Apache-2.0
"""First-run set-up: Plaid keys, backup passphrase, backups, sync times, first bank.

The steps and what they store are `ui.wizard`'s; keys and passphrase that are already
in the keyring are skipped. Nothing here creates a bank connection: the last step only
opens "Add a bank", which asks first (rule 3).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtWidgets import QCheckBox, QStackedWidget, QVBoxLayout, QWidget

from tallyport.gui.forms import Fields, PassphraseFields, PlaidKeysFields
from tallyport.gui.settings import FolderPick
from tallyport.gui.times import TimesEdit
from tallyport.gui.widgets import Combo, Dialog, label, plain, show_message
from tallyport.ui import options
from tallyport.ui import wizard as model
from tallyport.ui.controller import TrayController
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t
from tallyport.ui.uistate import UiState

log = logging.getLogger(__name__)

Leave = Callable[[], UserMessage | None]


class SetupWizard(Dialog):
    def __init__(self, parent: QWidget | None, c: TrayController, state: UiState) -> None:
        super().__init__(parent, "", width=560)
        self.setWindowTitle(t("wizard.title"))
        self.c = c
        self.state = state
        self.choices = model.Choices(backup_folder=str(model.default_backup_folder()))
        try:
            self.choices.times = list(c.s.settings.get("schedule.times"))
        except Exception:
            log.exception("could not read the sync times")
        self.titles: list[str] = []
        self.leave: list[Leave] = []
        self.stack = QStackedWidget()
        self.body.addWidget(self.stack, 1)
        for step in model.steps(c.s.keys, c.s.settings):
            getattr(self, f"_{step.value}")()
        self.back = self.add_button(t("gui.wizard.back"), self._back)
        self.next = self.add_button(t("gui.wizard.next"), self._next, kind="primary", default=True)
        self._show(0)

    # --- steps ------------------------------------------------------------------------------
    def _page(self, title: str, texts: list[str], *parts: QWidget, leave: Leave) -> None:
        page = QWidget()
        page.setObjectName("page")
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        for text in texts:
            box.addWidget(label(text, "muted", wrap=True))
        for w in parts:
            box.addWidget(w)
        box.addStretch(1)
        self.titles.append(title)
        self.leave.append(leave)
        self.stack.addWidget(page)

    def _welcome(self) -> None:
        self._page(t("wizard.welcome.title"), [t("wizard.welcome.body")], leave=lambda: None)

    def _fields(self, title: str, texts: list[str], f: Fields) -> None:
        saved = False

        def leave() -> UserMessage | None:
            nonlocal saved
            if saved:  # back and forth again: already in the keyring
                return None
            msg = f.save()
            saved = msg is None
            if saved:
                f.setEnabled(False)
            return msg

        self._page(title, texts, f, leave=leave)

    def _plaid_keys(self) -> None:
        self._fields(
            t("keys.title"), [t("keys.intro"), t("keys.warning")], PlaidKeysFields(self.c.s)
        )

    def _passphrase(self) -> None:
        self._fields(t("passphrase.title"), [t("passphrase.intro")], PassphraseFields(self.c.s))

    def _backup(self) -> None:
        name = plain(t("setting.backup.folder"))

        def picked(path: str) -> None:
            self.choices.backup_folder = path
            folder.set(path)

        folder = FolderPick(t("gui.settings.not_set"), picked, name)
        folder.set(self.choices.backup_folder)
        often = Combo()
        for value in options.CHOICES["backup.schedule"]:
            often.addItem(options.choice_label("backup.schedule", value), value)
        often.setCurrentIndex(often.findData(self.choices.backup_schedule))
        often.setAccessibleName(plain(t("setting.backup.schedule")))

        def leave() -> UserMessage | None:
            self.choices.backup_schedule = often.currentData()
            return None

        self._page(
            t("wizard.backup.title"),
            [t("wizard.backup.body")],
            label(name),
            folder,
            label(plain(t("setting.backup.schedule"))),
            often,
            leave=leave,
        )

    def _schedule(self) -> None:
        times = TimesEdit(self.choices.times)

        def leave() -> UserMessage | None:
            self.choices.times = list(times.times)
            return None

        self._page(t("wizard.schedule.title"), [t("wizard.schedule.body")], times, leave=leave)

    def _finish(self) -> None:
        add = QCheckBox(plain(t("wizard.finish.add_bank")))
        add.setChecked(True)

        def leave() -> UserMessage | None:
            self.choices.add_bank = add.isChecked()
            return None

        self._page(t("wizard.finish.title"), [t("wizard.finish.body")], add, leave=leave)

    # --- moving on ----------------------------------------------------------------------------
    def _show(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        self.heading.setText(self.titles[i])
        self.heading.show()
        self.show_problem("")
        self.back.setEnabled(i > 0)
        last = i == self.stack.count() - 1
        self.next.setText(t("gui.wizard.done") if last else t("gui.wizard.next"))

    def _back(self) -> None:
        self._show(self.stack.currentIndex() - 1)

    def _next(self) -> None:
        i = self.stack.currentIndex()
        msg = self.leave[i]()
        if msg is not None:
            if msg.is_error:
                show_message(self, msg)
            else:
                self.show_problem(msg.text)
        elif i < self.stack.count() - 1:
            self._show(i + 1)
        else:
            problems = self.choices.problems()
            if problems:
                self.show_problem(problems[0])
            else:
                self.accept()

    def run(self) -> bool:
        """True when finished and the user wants to add a bank now."""
        if not self.ask():
            return False
        s = self.c.s
        effects = model.finish(s.settings, self.state, self.choices)
        for problem in options.apply_effects(
            effects, s.settings, scheduler=s.scheduler, worker_path=s.worker_path, startup=s.startup
        ):
            show_message(self.parentWidget(), UserMessage(problem, "", "OPTIONS_APPLY"))
        return self.choices.add_bank

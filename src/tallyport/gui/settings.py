# SPDX-License-Identifier: Apache-2.0
"""Settings: every setting of the registry as a row in a card, saved the moment it is
changed, with the actions that belong to each group next to it.

A new setting in the registry shows up here by itself, with its label and help from
the glossary (rule 23); only a few need a control of their own.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from tallyport.contracts.settings import Group, Setting
from tallyport.gui import schedule
from tallyport.gui.forms import passphrase_dialog, plaid_keys_dialog, wait_cursor
from tallyport.gui.times import TimesEdit
from tallyport.gui.widgets import (
    Card,
    Combo,
    Page,
    SavedHint,
    SettingRow,
    Spin,
    Switch,
    button,
    clear,
    confirm,
    label,
    line,
    plain,
    row,
)
from tallyport.ui import formatting, pause
from tallyport.ui import options as model
from tallyport.ui.controller import TrayController
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t
from tallyport.ui.secretforms import backup_error

log = logging.getLogger(__name__)

FOLDERS = frozenset({"backup.folder", "export.folder"})
# Most used first; the shared list has the Windows tab's order.
ORDER = (
    Group.SCHEDULE,
    Group.STARTUP,
    Group.NOTIFICATIONS,
    Group.BACKUP,
    Group.EXPORT,
    Group.AI,
    Group.ADVANCED,
)


def note(text: str) -> UserMessage:
    return UserMessage(text, "", is_error=False)


class FolderPick(QWidget):
    """A folder and its Choose button. The folder is only ever picked, never typed."""

    def __init__(self, empty: str, on_pick: Callable[[str], object], name: str) -> None:
        super().__init__()
        self.empty = empty
        self.path = ""
        self.shown = QLabel()
        self.shown.setProperty("role", "muted")
        self.on_pick = on_pick
        choose = button(t("gui.settings.choose"), self._choose)
        choose.setAccessibleName(name)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.shown)
        box.addWidget(choose)
        box.addStretch(1)

    def set(self, path: str) -> None:
        self.path = path
        home = str(Path.home())
        short = "~" + path[len(home) :] if path.startswith(home + "/") else path
        text = short if len(short) < 42 else "…" + short[-40:]
        self.shown.setText(text or self.empty)
        self.shown.setToolTip(path)

    def _choose(self) -> None:
        start = self.path or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, t("gui.settings.choose"), start)
        if folder and folder != self.path:
            self.on_pick(folder)


class SettingsPage(Page):
    tab = "options"

    def __init__(self, c: TrayController) -> None:
        super().__init__(t("tab.options"))
        self.c = c
        self.m = model.OptionsModel(c.s.settings)
        self.show_value: dict[str, Callable[[Any], None]] = {}
        self.cards: list[tuple[Card, list[SettingRow]]] = []
        self._rows: list[SettingRow] = []

        self.saved = SavedHint()
        self.search = QLineEdit()
        self.search.setPlaceholderText(t("gui.settings.search"))
        self.search.setAccessibleName(t("gui.settings.search"))
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(230)
        self.search.textChanged.connect(self._filter)
        self.head.addWidget(self.saved)
        self.head.addWidget(self.search)
        for group in ORDER:
            self._add_card(group)
        self.none = label(t("gui.settings.no_match"), "muted")
        self.none.hide()
        self.body.addWidget(self.none)
        self.body.addStretch(1)
        self.refresh()

    # --- building -------------------------------------------------------------------------
    def _add_card(self, group: Group) -> None:
        card = Card(model.group_title(group))
        card.body.setSpacing(4)
        card.head.addWidget(
            button(t("gui.settings.defaults"), lambda: self._defaults(group), kind="link")
        )
        self._rows = []
        self._card = card
        if group is Group.NOTIFICATIONS:
            always = Switch(t("options.needs_action"), True)
            always.setEnabled(False)
            self._row(t("options.needs_action"), t("options.needs_action.help"), always)
        for s in model.visible_settings(group):
            if s.type is dict:
                continue  # features in preview: a row appears here when there is one
            self._setting(s)
        extras = {
            Group.SCHEDULE: self._schedule_rows,
            Group.BACKUP: self._backup_rows,
            Group.EXPORT: self._export_rows,
            Group.AI: self._ai_rows,
            Group.ADVANCED: self._advanced_rows,
        }
        if group in extras:
            extras[group]()
        self.body.addWidget(card)
        self.cards.append((card, self._rows))

    def _row(
        self,
        title: str,
        help_text: str,
        control: QWidget | QLayout | None,
        *,
        below: bool = False,
    ) -> SettingRow:
        r = SettingRow(plain(title), help_text, control, below=below)
        if self._rows:
            rule = line()
            r.outer.setContentsMargins(0, 8, 0, 8)
            self._card.body.addWidget(rule)
            r.rule = rule
        self._card.body.addWidget(r)
        self._rows.append(r)
        return r

    def _setting(self, s: Setting) -> None:
        title, key = model.label(s), s.key
        below = False
        control: QWidget
        if key == "schedule.times":
            times = TimesEdit()
            times.changed.connect(lambda value: self._save(key, value))
            self.show_value[key] = times.set_times
            control, below = times, True
        elif key == "ai.hidden_groups":
            control, below = self._hidden_groups(key), True
        elif s.type is bool:
            switch = Switch(title)
            switch.clicked.connect(lambda on: self._save(key, on))
            self.show_value[key] = lambda value: switch.setChecked(bool(value))
            control = switch
        elif key in model.CHOICES:
            combo = Combo()
            for value in model.CHOICES[key]:
                combo.addItem(model.choice_label(key, value), value)
            combo.setAccessibleName(plain(title))
            combo.activated.connect(lambda _i: self._save(key, combo.currentData()))
            self.show_value[key] = lambda value: combo.setCurrentIndex(
                max(0, combo.findData(value))
            )
            control = combo
        elif s.type is int:
            spin = Spin(*model.RANGES.get(key, (0, 1_000_000)), 0)
            spin.setAccessibleName(plain(title))
            spin.setFixedWidth(90)
            spin.editingFinished.connect(lambda: self._save(key, spin.value()))
            self.show_value[key] = lambda value: spin.setValue(int(value))
            control = spin
        elif key in FOLDERS:
            empty = "gui.settings.not_set" if key == "backup.folder" else "gui.settings.documents"
            pick = FolderPick(t(empty), lambda path: self._save(key, path), plain(title))
            self.show_value[key] = lambda value: pick.set(str(value or ""))
            control = pick
        else:
            field = QLineEdit()
            field.setAccessibleName(plain(title))
            many = s.type is list
            field.editingFinished.connect(
                lambda: self._save(
                    key,
                    [x.strip() for x in field.text().split(",") if x.strip()]
                    if many
                    else field.text(),
                )
            )
            self.show_value[key] = lambda value: field.setText(
                ", ".join(value) if many else str(value or "")
            )
            control = field
        self._row(title, model.help_text(s), control, below=below)

    def _hidden_groups(self, key: str) -> QWidget:
        """A tick box per group: a typed name with a typo would hide nothing."""
        holder = QWidget()
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)

        def show(value: Any) -> None:
            hidden = list(value or [])
            clear(box)
            try:
                groups = list(self.c.s.data.groups())
            except Exception:
                log.exception("could not read the groups")
                groups = []
            # A hidden group that is gone stays listed, so it can be unticked.
            for name in [*groups, *(g for g in hidden if g not in groups)]:
                tick = QCheckBox(name.replace("&", "&&"))
                tick.setChecked(name in hidden)
                tick.clicked.connect(lambda on, name=name: self._hide_group(key, name, on))
                box.addWidget(tick)

        self.show_value[key] = show
        return holder

    def _hide_group(self, key: str, name: str, on: bool) -> None:
        hidden = [g for g in self.m.stored(key) or [] if g != name]
        self._save(key, [*hidden, name] if on else hidden)

    def _schedule_rows(self) -> None:
        self.timer_button = button(t("gui.settings.timer_set_up"), self._set_up_timer)
        self.timer_row = self._row(t("gui.settings.timer_off"), "", self.timer_button)
        self.pause_box = Combo()
        self.pause_box.setAccessibleName(t("gui.settings.pause"))
        self.pause_box.activated.connect(self._pause)
        self.pause_row = self._row(
            t("gui.settings.pause"), t("gui.settings.pause.help"), self.pause_box
        )

    def _backup_rows(self) -> None:
        now = button(t("gui.settings.backup_now"), self._backup_now)
        restore = button(t("gui.settings.restore_backup"), self._restore_backup)
        self.passphrase = button("", self._passphrase)
        self._row(t("gui.settings.passphrase"), t("gui.settings.passphrase.help"), self.passphrase)
        self._row("", "", row(now, restore, 1), below=True)

    def _export_rows(self) -> None:
        export = button(t("gui.settings.export"), self._export_csv)
        export.setEnabled(self.c.s.csv is not None)
        self._row("", "", row(export, 1), below=True)

    def _ai_rows(self) -> None:
        self.ai_state = label("", "muted")
        self._row(t("gui.settings.ai_status"), "", self.ai_state)
        self.ai_details = button(t("gui.settings.ai_details"), self._ai_details)
        setup = button(t("gui.settings.ai_setup"), self._ai_setup)
        self._row("", "", row(self.ai_details, setup, 1), below=True)

    def _advanced_rows(self) -> None:
        for key, text, handler in (
            ("keys", "keys_change", self._plaid_keys),
            ("data_folder", "open", self._open_data),
            ("db_key", "db_key_change", self._rotate_key),
            ("import", "import_start", self._import_upstream),
        ):
            self._row(
                t(f"gui.settings.{key}"),
                t(f"gui.settings.{key}.help"),
                button(t(f"gui.settings.{text}"), handler),
            )
        self._row(
            t("gui.settings.file"),
            t("gui.settings.file.help"),
            row(
                button(t("gui.settings.export_file"), self._save_file),
                button(t("gui.settings.import_file"), self._load_file),
            ),
        )

    def _filter(self, text: str) -> None:
        words = text.casefold().split()
        found = False
        for card, rows in self.cards:
            in_title = bool(words) and all(w in card.title.casefold() for w in words)
            shown = 0
            for r in rows:
                on = in_title or all(w in r.words for w in words)
                r.setVisible(on)
                rule = getattr(r, "rule", None)
                if rule is not None:
                    rule.setVisible(on and shown > 0)
                shown += on
            card.setVisible(shown > 0)
            found = found or shown > 0
        self.none.setVisible(not found)

    # --- showing and saving -----------------------------------------------------------------
    def refresh(self) -> None:
        for key, show in self.show_value.items():
            show(self.m.stored(key))
        self._show_timer()
        self._show_pause()
        self._show_passphrase()
        self._show_ai()

    def _show_ai(self) -> None:
        ai = self.c.ai
        url = ai.url() if ai is not None else None
        self.ai_state.setText(
            t("gui.settings.ai_running", url=url) if url else t("gui.settings.ai_stopped")
        )
        self.ai_details.setEnabled(url is not None)

    def status_changed(self) -> None:
        """While the page is open: only what the app itself changes, never a field the
        user may be typing in."""
        self._show_timer()
        self._show_ai()
        if not self.pause_box.view().isVisible():
            self._show_pause()

    def progress_changed(self) -> None:
        pass

    def _save(self, key: str, value: Any) -> None:
        """One setting, now. What can't be saved is said, and the old value comes back."""
        if value == self.m.stored(key):
            return
        if (
            key == "ai.allow_other_devices"
            and value
            and not confirm(
                self,
                plain(t("setting.ai.allow_other_devices")),
                t("ai.other_devices_warning", cli=self.c.s.identity.exe_cli),
                plain(t("setting.ai.allow_other_devices")),
                danger=True,
            )
        ):
            self.refresh()
            return
        self.m.set(key, value)
        self._apply()

    def _apply(self) -> None:
        result = self.m.apply()
        if not result.ok:
            self.m.revert()
            self.c.tell(note(result.problems[0]))
        elif self._effects(result.effects):
            self.saved.show_saved()
        QTimer.singleShot(0, self.refresh)  # not while the changed control still runs

    def _effects(self, effects: set[model.Effect]) -> bool:
        s = self.c.s
        problems = model.apply_effects(
            effects, s.settings, scheduler=s.scheduler, worker_path=s.worker_path, startup=s.startup
        )
        for p in problems:
            self.c.tell(UserMessage(p, "", "OPTIONS_APPLY"))
        self.c.refresh_status()
        return not problems

    def _defaults(self, group: Group) -> None:
        name = model.group_title(group)
        text = t("gui.settings.defaults_confirm", group=name)
        if confirm(self, t("gui.settings.defaults"), text, t("gui.settings.defaults")):
            self.m.restore_defaults(group)
            self._apply()

    # --- schedule ---------------------------------------------------------------------------
    def _show_timer(self) -> None:
        on, when = False, None
        scheduler = self.c.s.scheduler
        try:
            if scheduler is not None:
                on = scheduler.is_registered()
                when = scheduler.next_run() if on else None
        except Exception:
            log.exception("could not read the timer")
        text = t("gui.settings.timer_off")
        if on and when is not None:
            text = t("gui.settings.timer_on", when=formatting.when(when, self.c.now()))
        elif on:
            text = t("gui.settings.timer_ready")
        self.timer_row.title.setText(text)
        self.timer_button.setVisible(not on)

    def _set_up_timer(self) -> None:
        s = self.c.s
        try:
            schedule.register(s.identity, s.settings, scheduler=s.scheduler)
        except Exception as ex:
            log.exception("could not set up the timer")
            code = f"TIMER_{type(ex).__name__}"
            self.c.tell(UserMessage(t("gui.settings.timer_failed"), "", code))
        self.c.refresh_status()
        self.refresh()

    def _show_pause(self) -> None:
        now = self.c.now()
        value = str(self.c.s.settings.get(pause.KEY) or "")
        until = pause.paused_until(value, now)
        self.pause_box.clear()
        if until is not None:
            words = (
                t("gui.settings.pause.forever")
                if isinstance(until, str)
                else t("gui.settings.pause.until", when=formatting.when(until, now))
            )
            self.pause_box.addItem(words, "")
            self.pause_box.addItem(t("menu.resume").replace("&", ""), "resume")
        else:
            self.pause_box.addItem(t("gui.settings.pause.none"), "")
            for choice in pause.PauseChoice:
                self.pause_box.addItem(t(f"gui.settings.pause.{choice.value}"), choice.value)

    def _pause(self, _index: int) -> None:
        choice = self.pause_box.currentData()
        if not choice:
            return
        if choice == "resume":
            self.c.resume()
        else:
            self.c.pause(pause.PauseChoice(choice))
        self.saved.show_saved()
        QTimer.singleShot(0, self.refresh)

    # --- backup and export --------------------------------------------------------------------
    def _show_passphrase(self) -> None:
        keys = self.c.s.keys
        self.passphrase.setEnabled(keys is not None)
        try:
            known = keys is not None and keys.has_backup_passphrase()
        except Exception:  # the keyring is locked: the dialog says so when it is used
            log.warning("could not check for a backup passphrase")
            known = True
        self.passphrase.setText(
            t("gui.settings.passphrase_set") if known else t("gui.settings.passphrase_new")
        )

    def _passphrase(self) -> None:
        if passphrase_dialog(self, self.c.s).ask():
            self.saved.show_saved()
            self.refresh()

    def _backup_now(self) -> None:
        s = self.c.s
        folder = str(s.settings.get("backup.folder") or "")
        if s.backup is None or not folder:
            self.c.tell(note(t("backup.no_folder" if s.backup else "backup.unavailable")))
            return
        try:
            with wait_cursor():
                info = s.backup.back_up(Path(folder))
        except Exception as ex:
            log.error("backup failed: %s", type(ex).__name__)
            self.c.tell(backup_error(ex, "backup.failed", "BACKUP"))
            return
        self.c.tell(note(t("backup.done", path=str(info.path))))

    def _restore_backup(self) -> None:
        if self.c.busy():
            return
        title = t("restore.title")
        if self.c.on_restore is not None and confirm(self, title, t("restore.restart"), title):
            self.c.on_restore()  # closes the data, restores, starts again

    def _export_csv(self) -> None:
        from tallyport.gui.export import ExportDialog

        ExportDialog(self, self.c.s).ask()

    # --- AI access ------------------------------------------------------------------------------
    def _ai_details(self) -> None:
        from tallyport.gui.ai import ConnectionDialog

        if self.c.ai is not None and self.c.ai.url() is not None:
            ConnectionDialog(self, self.c.ai).ask()

    def _ai_setup(self) -> None:
        from tallyport.gui.ai import SetupDialog

        SetupDialog(self, self.c.ai, self.c.s.identity).ask()

    # --- advanced ---------------------------------------------------------------------------------
    def _plaid_keys(self) -> None:
        if plaid_keys_dialog(self, self.c.s).ask():
            self.saved.show_saved()

    def _open_data(self) -> None:
        folder = self.c.s.log_dir.parent
        if folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _rotate_key(self) -> None:
        if self.c.busy():
            return
        yes = t("gui.settings.db_key_change").rstrip("…")
        if confirm(self, t("gui.settings.db_key"), t("advanced.rotate_key_confirm"), yes):
            self.c.rotate_key(self._command_done)  # closes this window's data meanwhile

    def _command_done(self, result: Any) -> None:
        if result.ok and result.message_key:
            self.c.tell(note(t(result.message_key)))

    def _import_upstream(self) -> None:
        if self.c.busy():
            return
        ini, _ = QFileDialog.getOpenFileName(self, t("advanced.import_ini"), "", "*.ini")
        if not ini:
            return
        db, _ = QFileDialog.getOpenFileName(self, t("advanced.import_db"), str(Path(ini).parent))
        if not db:
            return
        delete = confirm(
            self,
            t("gui.settings.import"),
            t("advanced.import_delete"),
            plain(t("button.yes")),
            no=plain(t("button.no")),
        )
        args = model.import_args(ini, db, secure_delete=delete)

        def done(result: Any) -> None:
            msg = model.import_message(result, ini, db)
            if msg is not None:
                self.c.tell(msg)

        self.c.run_command(args, done, quiet=True)

    def _save_file(self) -> None:
        name = str(Path.home() / f"{self.c.s.identity.app_id}-settings.json")
        path, _ = QFileDialog.getSaveFileName(self, t("gui.settings.file"), name, "*.json")
        if not path:
            return
        try:
            model.export_settings(self.c.s.settings, Path(path))
        except OSError as ex:
            log.warning("could not save the settings file: %s", type(ex).__name__)
            self.c.tell(note(t("gui.settings.file_failed")))
            return
        self.c.tell(note(t("options.exported", path=path)))

    def _load_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, t("gui.settings.file"), str(Path.home()), "*.json"
        )
        if not path:
            return
        try:
            skipped, effects = model.import_settings(self.c.s.settings, Path(path))
        except model.ImportError_:
            self.c.tell(note(t("options.import_failed")))
            return
        self.m.revert()
        self._effects(effects)
        self.refresh()
        self.c.tell(
            note(t("options.imported_skipped", keys=", ".join(skipped)))
            if skipped
            else note(t("options.imported"))
        )

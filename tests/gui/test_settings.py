# SPDX-License-Identifier: Apache-2.0
"""The Settings page: every registry setting has a control, each change is saved at
once (and re-registers the timer when the times change), the guards around
dangerous ones, search, the timer row, pause, and the settings file."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QTime
    from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton, QWidget
except ImportError:  # The wheel needs libEGL, which a bare runner lacks even offscreen.
    pytest.skip("PySide6's native libraries are unavailable", allow_module_level=True)

from tallyport.gui.settings import ORDER, SettingsPage
from tallyport.gui.times import TimesEdit
from tallyport.gui.widgets import Card, Combo, SettingRow, Spin, Switch, plain
from tallyport.ui import formatting
from tallyport.ui import options as model
from tallyport.ui.controller import TrayController
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t
from tallyport.ui.services import Services

from .conftest import FIXTURE_NOW, FakeScheduler, pump


class Heard:
    def __init__(self, c: TrayController) -> None:
        self.items: list[UserMessage] = []
        c.listeners.append(self)

    def message(self, msg: UserMessage) -> None:
        self.items.append(msg)


@pytest.fixture
def page(ctl: TrayController) -> SettingsPage:
    return SettingsPage(ctl)


def row(page: SettingsPage, setting_key: str) -> SettingRow:
    title = plain(model.label(model.BY_KEY[setting_key]))
    return next(r for r in page.findChildren(SettingRow) if r.title.text() == title)


def control(page: SettingsPage, setting_key: str, kind: type) -> Any:
    name = plain(model.label(model.BY_KEY[setting_key]))
    return next(w for w in page.findChildren(kind) if w.accessibleName() == name)


def button_with(page: QWidget, key: str) -> QPushButton:
    return next(b for b in page.findChildren(QPushButton) if b.text() == t(key))


def test_every_visible_setting_has_a_control(page: SettingsPage) -> None:
    for group in ORDER:
        for s in model.visible_settings(group):
            if s.type is dict:
                continue  # features in preview: no row yet
            assert s.key in page.show_value, s.key


def test_a_switch_is_saved_at_once(qapp: Any, ctl: TrayController, page: SettingsPage) -> None:
    assert ctl.s.settings.get("schedule.at_logon") is True
    control(page, "schedule.at_logon", Switch).click()
    pump(qapp)
    assert ctl.s.settings.get("schedule.at_logon") is False


def test_a_number_is_saved_at_once(qapp: Any, ctl: TrayController, page: SettingsPage) -> None:
    spin = control(page, "backup.keep", Spin)
    spin.setValue(7)
    spin.editingFinished.emit()
    pump(qapp)
    assert ctl.s.settings.get("backup.keep") == 7


def test_a_choice_is_saved_at_once(qapp: Any, ctl: TrayController, page: SettingsPage) -> None:
    combo = control(page, "backup.schedule", Combo)
    combo.setCurrentIndex(combo.findData("weekly"))
    combo.activated.emit(combo.currentIndex())
    pump(qapp)
    assert ctl.s.settings.get("backup.schedule") == "weekly"


def test_times_added_and_removed_are_saved_and_register_again(
    qapp: Any, ctl: TrayController, page: SettingsPage, spawner: Any
) -> None:
    scheduler: FakeScheduler = ctl.s.scheduler  # type: ignore[assignment]
    times = page.findChildren(TimesEdit)[0]
    times.time.setTime(QTime(20, 30))
    add = next(b for b in times.findChildren(QPushButton) if b.text() == t("gui.settings.add_time"))
    add.click()
    pump(qapp)
    assert "20:30" in ctl.s.settings.get("schedule.times")
    assert scheduler.calls  # the timer was registered again
    chip = next(b for b in times.findChildren(QPushButton) if b.text() == "20:30  \u00d7")
    chip.click()
    pump(qapp)
    assert "20:30" not in ctl.s.settings.get("schedule.times")
    assert len(scheduler.calls) >= 2


def test_the_last_sync_time_cannot_be_removed(
    qapp: Any, ctl: TrayController, services: Services, page: SettingsPage
) -> None:
    services.settings.values["schedule.times"] = ["06:00"]
    page.refresh()
    times = page.findChildren(TimesEdit)[0]
    chip = times.findChildren(QPushButton)[0]
    assert not chip.isEnabled()
    chip.click()
    pump(qapp)
    assert ctl.s.settings.get("schedule.times") == ["06:00"]


def test_hidden_groups_are_saved_by_ticking(
    qapp: Any, ctl: TrayController, page: SettingsPage
) -> None:
    tick = next(c for c in page.findChildren(QCheckBox) if c.text() == "Family")
    tick.click()
    pump(qapp)
    assert ctl.s.settings.get("ai.hidden_groups") == ["Family"]


def test_allow_other_devices_is_saved_only_after_a_yes(
    qapp: Any,
    ctl: TrayController,
    page: SettingsPage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tallyport.gui.settings as gui_settings

    answers = iter([False, True])  # first no, then yes
    monkeypatch.setattr(gui_settings, "confirm", lambda *a, **k: next(answers))
    switch = control(page, "ai.allow_other_devices", Switch)
    switch.click()
    pump(qapp)
    assert ctl.s.settings.get("ai.allow_other_devices") is False
    switch.click()
    pump(qapp)
    assert ctl.s.settings.get("ai.allow_other_devices") is True


def test_a_value_that_cannot_be_saved_comes_back(
    qapp: Any, ctl: TrayController, page: SettingsPage
) -> None:
    heard = Heard(ctl)
    page._save("export.default_range_days", 0)
    pump(qapp)
    assert ctl.s.settings.get("export.default_range_days") == 90
    assert [m.text for m in heard.items] == [
        t(
            "options.out_of_range",
            setting=t("setting.export.default_range_days"),
            low=1,
            high=36500,
        )
    ]


def test_restore_defaults(
    qapp: Any, ctl: TrayController, page: SettingsPage, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tallyport.gui.settings as gui_settings

    spin = control(page, "backup.keep", Spin)
    spin.setValue(7)
    spin.editingFinished.emit()
    pump(qapp)
    monkeypatch.setattr(gui_settings, "confirm", lambda *a, **k: True)
    card = next(
        c
        for c in page.findChildren(Card)
        if any(lbl.text() == t("options.group.backup") for lbl in c.findChildren(QLabel))
    )
    defaults = next(
        b for b in card.findChildren(QPushButton) if b.text() == t("gui.settings.defaults")
    )
    defaults.click()
    pump(qapp)
    assert ctl.s.settings.get("backup.keep") == 14


def test_search_shows_only_matching_rows(page: SettingsPage) -> None:
    page.search.setText("backup")
    assert not row(page, "backup.keep").isHidden()
    assert row(page, "ai.allow_sql").isHidden()
    page.search.setText("zzzzz")
    assert not page.none.isHidden()
    assert page.none.text() == t("gui.settings.no_match")


def test_the_timer_row_follows_the_scheduler(
    qapp: Any, ctl: TrayController, page: SettingsPage
) -> None:
    scheduler: FakeScheduler = ctl.s.scheduler  # type: ignore[assignment]
    assert any(lbl.text() == t("gui.settings.timer_off") for lbl in page.findChildren(QLabel))
    assert not button_with(page, "gui.settings.timer_set_up").isHidden()
    scheduler.on = True
    scheduler.next_run_at = FIXTURE_NOW
    page.refresh()
    pump(qapp)
    when = formatting.when(FIXTURE_NOW, FIXTURE_NOW)
    assert any(
        lbl.text() == t("gui.settings.timer_on", when=when) for lbl in page.findChildren(QLabel)
    )
    assert button_with(page, "gui.settings.timer_set_up").isHidden()


def test_pause_and_resume(qapp: Any, ctl: TrayController, page: SettingsPage) -> None:
    combo = next(
        c for c in page.findChildren(Combo) if c.accessibleName() == t("gui.settings.pause")
    )
    idx = combo.findData("hour")
    combo.setCurrentIndex(idx)
    combo.activated.emit(idx)
    pump(qapp)
    assert ctl.paused()
    idx = combo.findData("resume")
    combo.setCurrentIndex(idx)
    combo.activated.emit(idx)
    pump(qapp)
    assert not ctl.paused()


def test_save_and_load_a_settings_file(
    qapp: Any,
    ctl: TrayController,
    page: SettingsPage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tallyport.gui.settings as gui_settings

    heard = Heard(ctl)
    path = tmp_path / "settings.json"

    class FakeFileDialog:
        @staticmethod
        def getSaveFileName(parent: Any, title: str, name: str, filt: str) -> tuple[str, str]:
            return str(path), ""

        @staticmethod
        def getOpenFileName(parent: Any, title: str, directory: str, filt: str) -> tuple[str, str]:
            return str(path), ""

    monkeypatch.setattr(gui_settings, "QFileDialog", FakeFileDialog)
    button_with(page, "gui.settings.export_file").click()
    assert path.is_file()
    saved = json.loads(path.read_text(encoding="utf-8"))["values"]
    spin = control(page, "backup.keep", Spin)
    spin.setValue(7)
    spin.editingFinished.emit()
    pump(qapp)
    button_with(page, "gui.settings.import_file").click()
    pump(qapp)
    assert ctl.s.settings.get("backup.keep") == saved["backup.keep"]
    assert heard.items and heard.items[-1].text == t("options.imported")


def test_the_set_up_button_registers_the_timer(
    qapp: Any, ctl: TrayController, page: SettingsPage
) -> None:
    scheduler: FakeScheduler = ctl.s.scheduler  # type: ignore[assignment]
    button_with(page, "gui.settings.timer_set_up").click()
    pump(qapp)
    assert len(scheduler.calls) == 1

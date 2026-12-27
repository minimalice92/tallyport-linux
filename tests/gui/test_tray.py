# SPDX-License-Identifier: Apache-2.0
"""The tray icon: its menu built from a real traystate model, entries calling
on_action, the menu keeping its QActions while only words change, WakeWatch with
a fake clock, SingleInstance over a temporary XDG_STATE_HOME and DesktopStartup
over a temporary XDG_CONFIG_HOME."""

from __future__ import annotations

import dataclasses
import os
import threading
import time
from typing import Any

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # The wheel needs libEGL, which a bare runner lacks even offscreen.
    pytest.skip("PySide6's native libraries are unavailable", allow_module_level=True)

from tallyport.branding import Identity
from tallyport.gui.platform import DesktopStartup, SingleInstance, WakeWatch
from tallyport.gui.tray import Tray
from tallyport.platform import autostart
from tallyport.ui.controller import TrayController
from tallyport.ui.glossary import t
from tallyport.ui.traystate import TrayInput, TrayModel
from tallyport.ui.traystate import model as tray_model

from .conftest import FIXTURE_NOW, pump


def tray_input(ctl: TrayController, **kw: Any) -> TrayInput:
    fields: dict[str, Any] = dict(
        status=ctl.s.data.status(),
        progress=None,
        syncing=False,
        paused=False,
        last_run=None,
        now=FIXTURE_NOW,
    )
    fields.update(kw)
    return TrayInput(**fields)


def action_with(menu: Any, text: str) -> Any:
    return next(a for a in menu.actions() if a.text() == text)


def test_the_menu_comes_from_the_real_model_and_entries_call_on_action(
    qapp: QApplication, ctl: TrayController
) -> None:
    calls: list[str] = []
    tray = Tray(calls.append)
    tray.show(tray_model(tray_input(ctl)))
    action_with(tray.menu, t("menu.sync_now")).trigger()
    action_with(tray.menu, t("menu.open")).trigger()
    assert calls == ["sync_now", "open"]
    assert tray.icon.toolTip() == tray_model(tray_input(ctl)).tooltip


def test_only_words_or_enabled_change_keep_the_same_actions(
    qapp: QApplication, ctl: TrayController
) -> None:
    tray = Tray(lambda _name: None)
    first = tray_model(tray_input(ctl))
    tray.show(first)
    before = [id(a) for a in tray.menu.actions()]
    changed = TrayModel(
        first.icon,
        "a different tooltip",
        tuple(
            dataclasses.replace(e, label=e.label + "!", enabled=not e.enabled) for e in first.menu
        ),
    )
    tray.show(changed)
    assert [id(a) for a in tray.menu.actions()] == before
    assert action_with(tray.menu, first.menu[0].label + "!").text() == first.menu[0].label + "!"


def test_a_new_entry_rebuilds_the_menu(qapp: QApplication, ctl: TrayController) -> None:
    tray = Tray(lambda _name: None)
    idle = tray_model(tray_input(ctl))
    tray.show(idle)
    before = [id(a) for a in tray.menu.actions()]
    syncing = tray_model(tray_input(ctl, syncing=True))
    assert len(syncing.menu) > len(idle.menu)  # a "Syncing…" entry appears
    tray.show(syncing)
    after = [id(a) for a in tray.menu.actions()]
    assert after != before
    assert action_with(tray.menu, t("menu.cancel_sync")) is not None


def test_wake_watch_with_a_fake_clock() -> None:
    clock = [0.0]
    watch = WakeWatch(slept=lambda: clock[0])
    assert not watch.woke()
    clock[0] = 5.5
    assert watch.woke()
    assert not watch.woke()
    clock[0] = 12.0
    assert watch.woke()


def test_single_instance_in_a_temporary_state_home(
    qapp: QApplication, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    ident = Identity(app_id="uitest", display_name="Test App")
    first, second = SingleInstance(ident), SingleInstance(ident)
    assert first.claim()
    assert not second.claim()  # the second cannot claim
    got: list[str] = []
    first.listen(got.append)
    worker = threading.Thread(target=lambda: second.tell_running("show the window"))
    worker.start()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and "show the window" not in got:
        pump(qapp, 1)
        time.sleep(0.01)
    worker.join(timeout=2)
    assert got == ["show the window"]  # it arrived at the first
    first.close()
    assert SingleInstance(ident).claim()  # closing frees the lock


def test_desktop_startup_writes_and_removes_the_entry(
    qapp: QApplication, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    ident = Identity(app_id="uitest", display_name="Test App")
    entry = autostart.desktop_entry_path(ident)
    ds = DesktopStartup(ident)
    assert not ds.enabled()
    ds.set(True)
    assert ds.enabled() and entry.is_file()
    ds.set(False)
    assert not ds.enabled() and not entry.exists()

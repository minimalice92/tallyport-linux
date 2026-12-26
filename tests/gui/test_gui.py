# SPDX-License-Identifier: Apache-2.0
"""The Qt window and wizard, built offscreen. Opt-in: GUI_TESTS=1 — the Linux CI
lane has no display, so these run only where someone asks for them."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

if importlib.util.find_spec("PySide6") is None:  # PySide6 is Linux-only
    pytest.skip("PySide6 is not installed", allow_module_level=True)

import datetime as dt

try:
    from PySide6.QtWidgets import QApplication, QTabWidget
except ImportError:  # The wheel needs libEGL, which a bare runner lacks even offscreen.
    pytest.skip("PySide6's native libraries are unavailable", allow_module_level=True)

from tallyport.branding import identity
from tallyport.gui import schedule as gui_schedule
from tallyport.gui import wizard as gui_wizard
from tallyport.gui.app import Window
from tallyport.gui.wizard import Wizard
from tallyport.testing import fixture_db
from tallyport.testing.fakes import MemorySecretStore
from tallyport.ui.uistate import UiState, UiStateFile
from tallyport.ui.workerclient import WorkerClient
from tests.gui.test_schedule import DictSettings

pytestmark = pytest.mark.skipif(
    not os.environ.get("GUI_TESTS") or sys.platform != "linux",
    reason="GUI tests are opt-in (GUI_TESTS=1) and Linux-only",
)


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple:
    """A fixture database at the identity's data path, and isolated XDG folders."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    ident = identity()
    db = ident.database_path(str(tmp_path))
    db.parent.mkdir(parents=True, exist_ok=True)
    fixture_db.build(db).close()
    store = MemorySecretStore({ident.cred_db_key: fixture_db.FIXTURE_KEY.hex()})
    QApplication.instance() or QApplication([])
    return ident, store, db, tmp_path


def test_window_has_the_four_tabs_and_fills_them(env: tuple) -> None:
    ident, store, db, tmp_path = env
    window = Window(ident=ident, store=store, db_path=db, local_appdata=str(tmp_path))
    tabs = window.findChild(QTabWidget)
    assert tabs is not None and tabs.count() == 4
    window.refresh()
    assert window._accounts.rowCount() > 0  # the fixture database has accounts
    assert window._connections.rowCount() >= 0
    assert "Health" in window._status.text() or "No bank" in window._status.text()


def test_sync_now_goes_through_the_worker(env: tuple) -> None:
    ident, store, db, tmp_path = env
    window = Window(ident=ident, store=store, db_path=db, local_appdata=str(tmp_path))
    started: list[list[str]] = []

    class FakeProc:
        def poll(self) -> int:
            return 0

    def spawn(args) -> FakeProc:
        started.append(list(args))
        return FakeProc()

    window._client = WorkerClient(ident, spawner=spawn, command=["true"])
    window._sync_now()
    assert started and started[0][1:4] == ["sync", "--trigger", "manual"]
    window._client.poll()  # the fake exits at once: the callback runs and refreshes
    assert window._sync_button.isEnabled()
    assert window._message.text()  # a word about the result, either way


def test_wizard_pages_and_secret_saving(env: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    ident, store, _db, tmp_path = env
    warnings: list[tuple] = []

    class FakeBox:
        @staticmethod
        def warning(*args: object, **kwargs: object) -> None:
            warnings.append(args)

    monkeypatch.setattr(gui_wizard, "QMessageBox", FakeBox)
    settings = DictSettings()
    state = UiState()
    state_file = UiStateFile(tmp_path / "data" / "ui-state.json")
    wizard = Wizard(ident=ident, store=store, settings=settings, state=state, state_file=state_file)
    # welcome, keys, passphrase, backup, schedule, finish: nothing is set up yet
    assert len(wizard.pageIds()) == 6
    wizard._client_id.setText("cid")
    wizard._secret.setText("sec")
    assert wizard._save_keys()
    assert store.get(ident.cred_client_id) == "cid"
    assert store.get(ident.cred_secret("sandbox")) == "sec"
    wizard._passphrase.setText("a-long-enough-passphrase")
    wizard._passphrase_again.setText("a-long-enough-passphrase")
    assert wizard._save_passphrase()
    assert store.get(ident.cred_backup_passphrase)
    wizard._passphrase_again.setText("not-the-same")
    assert not wizard._save_passphrase()  # a mismatch stays on the page, with a word
    assert warnings


class _FakeSchedule:
    times = (dt.time(6), dt.time(18))


def test_window_settings_round_trip(env: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    ident, store, db, tmp_path = env
    registered: list[object] = []

    def fake_register(ident_: object, settings_: object) -> _FakeSchedule:
        registered.append((ident_, settings_))
        return _FakeSchedule()

    monkeypatch.setattr(gui_schedule, "register", fake_register)
    window = Window(ident=ident, store=store, db_path=db, local_appdata=str(tmp_path))
    window._times.setText("06:00, 18:00")
    window._apply_schedule()
    assert registered  # the times were saved and the timer registered through the seam
    assert "Saved" in window._settings_message.text()
    assert window._settings.get("schedule.times") == ["06:00", "18:00"]

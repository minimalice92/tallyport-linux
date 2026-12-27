# SPDX-License-Identifier: Apache-2.0
"""Fixtures for the Linux window tests: one QApplication for all tests, and a
TrayController over a fresh fixture database (60 transactions) with the real
UserDataStore, MemorySettings, FakeSpawner, a fake scheduler and FakeMutex."""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # The wheel needs libEGL, which a bare runner lacks even offscreen.
    pytest.skip("PySide6's native libraries are unavailable", allow_module_level=True)

from tallyport.branding import Identity
from tallyport.storage.userdata import UserDataStore
from tallyport.testing import fixture_db
from tallyport.testing.fakes import FakeMutex
from tallyport.ui.controller import TrayController
from tallyport.ui.data import TrayData
from tallyport.ui.services import Services
from tallyport.ui.workerclient import WorkerClient
from tests.ui.conftest import FIXTURE_NOW, FakeSpawner, MemorySettings


class Sink:
    """Records what the controller shows in the tray."""

    def __init__(self) -> None:
        self.shown: list[Any] = []

    def show(self, tray: Any) -> None:
        self.shown.append(tray)


class FakeScheduler:
    """contracts.platform.Scheduler in memory: records registrations."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, str]] = []
        self.on = False
        self.next_run_at: dt.datetime | None = None

    def register(self, schedule: Any, worker_path: str) -> None:
        self.calls.append((schedule, worker_path))
        self.on = True

    def unregister(self) -> bool:
        self.on = False
        return True

    def is_registered(self) -> bool:
        return self.on

    def next_run(self) -> dt.datetime | None:
        return self.next_run_at


@pytest.fixture(scope="session", autouse=True)
def qapp() -> QApplication:
    app = QApplication.instance()
    return app if app is not None else QApplication([])


@pytest.fixture(autouse=True)
def clean_mutex() -> None:
    FakeMutex.held.clear()


@pytest.fixture
def conn() -> Any:
    """A fresh fixture database: every test that changes data gets its own."""
    return fixture_db.build(None, transactions=60)


@pytest.fixture
def spawner() -> FakeSpawner:
    return FakeSpawner()


@pytest.fixture
def services(tmp_path: Path, conn: Any, spawner: FakeSpawner) -> Services:
    FakeMutex.held.clear()
    identity = Identity(app_id="uitest", display_name="Test App")
    return Services(
        identity=identity,
        data=TrayData(conn),
        settings=MemorySettings(),
        user_data=UserDataStore(conn),
        worker=WorkerClient(
            identity, spawner=spawner, command=["worker"], work_dir=tmp_path / "run"
        ),
        sync_mutex=FakeMutex("sync-test"),
        progress_path=tmp_path / "progress.json",
        cancel_path=tmp_path / "cancel.request",
        log_dir=tmp_path / "logs",
        worker_path=str(tmp_path / "worker"),
        scheduler=FakeScheduler(),
    )


@pytest.fixture
def ctl(services: Services) -> TrayController:
    c = TrayController(services, Sink(), now=lambda: FIXTURE_NOW)
    c.refresh_status()
    return c


def pump(app: QApplication, times: int = 6) -> None:
    """Let the queued single-shot refreshes run."""
    for _ in range(times):
        app.processEvents()

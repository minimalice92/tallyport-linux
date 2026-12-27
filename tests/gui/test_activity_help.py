# SPDX-License-Identifier: Apache-2.0
"""The Qt Activity page, Help window and About box, built offscreen against the
real shared logic and the fixture database."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QTextBrowser

from tallyport.branding import Identity
from tallyport.testing import fixture_db
from tallyport.testing.fakes import FakeMutex
from tallyport.ui import activity as model
from tallyport.ui.activity import ResultFilter
from tallyport.ui.controller import TrayController
from tallyport.ui.data import TrayData
from tallyport.ui.services import Services
from tallyport.ui.workerclient import WorkerClient
from tests.ui.conftest import FakeSpawner, MemorySettings, MemoryUserData


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    return app if app is not None else QApplication([])


@pytest.fixture(scope="session")
def conn() -> Any:
    return fixture_db.build(None, transactions=300)


@pytest.fixture
def services(tmp_path: Path, conn: Any) -> Services:
    FakeMutex.held.clear()
    identity = Identity(app_id="uitest", display_name="Test App")
    return Services(
        identity=identity,
        data=TrayData(conn),
        settings=MemorySettings(),
        user_data=MemoryUserData(),
        worker=WorkerClient(
            identity, spawner=FakeSpawner(), command=["worker"], work_dir=tmp_path / "run"
        ),
        sync_mutex=FakeMutex("sync-test"),
        progress_path=tmp_path / "progress.json",
        cancel_path=tmp_path / "cancel.request",
        log_dir=tmp_path / "logs",
    )


class _Sink:
    def show(self, tray: Any) -> None:
        pass


@pytest.fixture
def controller(services: Services) -> TrayController:
    c = TrayController(services, _Sink())
    c.status = services.data.status()
    return c


def test_activity_rows_appear_and_filter(qapp: QApplication, controller: TrayController) -> None:
    from tallyport.gui.activity import ActivityPage

    page = ActivityPage(controller)
    assert page.table.rowCount() > 0
    assert page.empty.isVisibleTo(page) is False
    problems = next(
        i for i, (f, _) in enumerate(model.result_choices()) if f is ResultFilter.PROBLEMS
    )
    page.result_box.setCurrentIndex(problems)
    assert 0 < page.table.rowCount() < len(page.rows)
    assert all(r.problem for r in page.shown)
    page.refresh()
    assert page.result_box.currentIndex() == problems


def test_copy_details(qapp: QApplication, controller: TrayController) -> None:
    from tallyport.gui.activity import ActivityPage

    page = ActivityPage(controller)
    clipboard = QApplication.clipboard()
    with_details = next(i for i, r in enumerate(page.shown) if r.details)
    without = next(i for i, r in enumerate(page.shown) if not r.details)
    page.table.selectRow(with_details)
    assert page.copy.isEnabled()
    page.copy.click()
    assert clipboard.text() == page.shown[with_details].details
    page.table.selectRow(without)
    assert not page.copy.isEnabled()


def test_help_shows_both_topics(qapp: QApplication, controller: TrayController) -> None:
    from tallyport.gui.helpview import TOPICS, HelpDialog

    texts = []
    for topic in TOPICS:
        dlg = HelpDialog(None, controller, topic)
        texts.append(dlg.view.toPlainText())
        dlg.close()
    assert all(texts)
    assert texts[0] != texts[1]


def test_about_shows_the_version(qapp: QApplication, services: Services) -> None:
    from tallyport.gui.about import AboutDialog

    services.versions["app"] = "2026.6.1"
    dlg = AboutDialog(None, services)
    browser = dlg.findChildren(QTextBrowser)[0]
    assert "2026.6.1" in browser.toPlainText()
    dlg.close()

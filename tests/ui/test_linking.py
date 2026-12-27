# SPDX-License-Identifier: Apache-2.0
"""The tray's read of activity.json while another process holds the sync lock:
syncing, linking (a bank link waits in the browser) and working (any other
command, such as remove). Plus cancel_link and the first sync after a link."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tallyport.contracts.worker import Trigger
from tallyport.testing.fakes import FakeMutex
from tallyport.ui.controller import TrayController
from tallyport.ui.services import Services
from tallyport.ui.traystate import Action, IconState
from tallyport.worker import activity
from tallyport.worker.cancel import parse_cancel

from .conftest import FIXTURE_NOW, FakeSpawner
from .test_tray import Clock, Sink, Window  # helpers, as test_tray imports conftest

LOCK = "sync-test"


@pytest.fixture
def ctl(services: Services) -> tuple[TrayController, Sink, Window, Clock]:
    sink, win, clock = Sink(), Window(), Clock()
    c = TrayController(services, sink, now=lambda: FIXTURE_NOW, mono=clock)
    c.listeners.append(win)
    return c, sink, win, clock


@pytest.fixture
def activity_file(tmp_path: Path) -> Path:
    """A fresh activity.json path; tests decide whether the lock is held."""
    return tmp_path / "activity.json"


def hold() -> None:
    FakeMutex.held.add(LOCK)  # another process holds the sync mutex


def read(c: Any) -> tuple[bool, bool, bool]:
    return c.syncing, c.linking, c.working


def test_lock_without_activity_means_syncing(
    ctl: tuple[TrayController, Sink, Window, Clock], services: Services, activity_file: Path
) -> None:
    hold()
    c, *_ = ctl
    services.activity_path = None  # an older worker: no file at all
    c.tick()
    assert read(c) == (True, False, False)
    services.activity_path = activity_file  # a path whose file does not exist
    c.tick()
    assert read(c) == (True, False, False)


@pytest.mark.parametrize("command", sorted(activity.LINK_COMMANDS))
def test_linking_shows_the_browser_wait(
    ctl: tuple[TrayController, Sink, Window, Clock],
    services: Services,
    activity_file: Path,
    command: str,
) -> None:
    hold()
    c, sink, *_ = ctl
    services.activity_path = activity_file
    activity.announce(activity_file, command, 7)
    c.tick()
    assert c.linking and not c.syncing
    model = sink.shown[-1]
    entries = {e.action: e for e in model.menu}
    assert not entries[Action.SYNC_NOW].enabled
    assert not entries[Action.LINKING].enabled
    assert entries[Action.STOP_LINK].enabled
    assert model.icon is not IconState.SYNCING
    assert "browser" in model.tooltip


def test_cancel_link(
    ctl: tuple[TrayController, Sink, Window, Clock], services: Services, activity_file: Path
) -> None:
    hold()
    c, *_ = ctl
    services.activity_path = activity_file
    assert not c.cancel_link()  # nothing linking at all
    activity.announce(activity_file, "link")  # the link has not said which run it is
    c.tick()
    assert c.linking
    assert not c.cancel_link()
    assert not services.cancel_path.exists()  # writes nothing
    activity.announce(activity_file, "link", 7)
    c.tick()
    assert c.cancel_link()
    req = parse_cancel(services.cancel_path.read_text(encoding="utf-8"))
    assert req is not None and req.run_id == 7


def test_working_blocks_sync_and_says_so(
    ctl: tuple[TrayController, Sink, Window, Clock],
    services: Services,
    activity_file: Path,
    spawner: FakeSpawner,
) -> None:
    hold()
    c, _sink, win, _clock = ctl
    services.activity_path = activity_file
    activity.announce(activity_file, "remove")
    c.tick()
    assert read(c) == (False, False, True)
    assert not c.sync_now()  # a manual sync: told to wait
    assert spawner.started == []
    assert win.messages and "busy" in win.messages[-1].text
    n = len(win.messages)
    assert not c.sync_now(trigger=Trigger.WAKE)  # automatic: silent
    assert len(win.messages) == n


def test_first_sync_after_the_link(
    ctl: tuple[TrayController, Sink, Window, Clock],
    services: Services,
    activity_file: Path,
    spawner: FakeSpawner,
) -> None:
    hold()
    c, *_ = ctl
    services.activity_path = activity_file
    activity.announce(activity_file, "link", 7)
    c.run_command(["link"], lambda r: c.sync_now(trigger=Trigger.LINK))
    c.tick()
    assert c.linking
    activity.clear(activity_file)  # the worker clears both as the link process exits
    FakeMutex.held.discard(LOCK)
    spawner.last.finish(0)
    c.tick()
    assert len(spawner.started) == 2 and spawner.last.args[1] == "sync"


def test_activity_ignored_when_lock_is_free(
    ctl: tuple[TrayController, Sink, Window, Clock], services: Services, activity_file: Path
) -> None:
    c, *_ = ctl  # no one holds the mutex: a file left by a crash is ignored
    services.activity_path = activity_file
    activity.announce(activity_file, "remove")
    c.tick()
    assert read(c) == (False, False, False)

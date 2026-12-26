# SPDX-License-Identifier: Apache-2.0
"""The Linux schedule seam: the wrapper script, the times parsing and the
registration, with a fake scheduler (no systemd, no display needed)."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path
from typing import Any

import pytest

from tallyport.branding import identity
from tallyport.contracts.settings import BY_KEY, Group
from tallyport.gui import schedule


class DictSettings:
    """SettingsStore over a dict, defaults from the registry."""

    def __init__(self, values: dict[str, Any] | None = None) -> None:
        self.values = dict(values or {})

    def get(self, key: str) -> Any:
        return self.values.get(key, BY_KEY[key].default)

    def set(self, key: str, value: Any) -> None:
        if key not in BY_KEY:
            raise KeyError(key)
        self.values[key] = value

    def restore_defaults(self, group: Group | None = None) -> None:
        self.values.clear()

    def export(self) -> dict[str, Any]:
        return dict(self.values)

    def import_(self, values: dict[str, Any]) -> list[str]:
        self.values.update(values)
        return []


class FakeScheduler:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, str]] = []

    def register(self, sched: Any, worker_path: str) -> None:
        self.calls.append((sched, worker_path))

    def unregister(self) -> bool:
        return False

    def is_registered(self) -> bool:
        return False


def test_wrapper_text_is_the_scheduled_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    text = schedule.wrapper_text("/usr/bin/python3")
    assert text.startswith("#!/bin/sh\n")
    package = schedule.__name__.split(".")[0]
    assert f"exec /usr/bin/python3 -m {package}.worker sync --trigger schedule" in text


def test_write_wrapper_is_executable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    path = schedule.write_wrapper(identity(), python="/bin/sh")
    assert path == tmp_path / identity().app_id / "sync-worker.sh"
    assert path.read_text(encoding="utf-8").startswith("#!/bin/sh")
    if sys.platform == "linux":  # Windows keeps no executable bit
        assert path.stat().st_mode & 0o700 == 0o700


def test_parse_times_text_sorts_and_dedupes() -> None:
    assert schedule.parse_times_text("06:00, 00:00, 06:00") == ["00:00", "06:00"]
    with pytest.raises(ValueError):
        schedule.parse_times_text("nope")
    with pytest.raises(ValueError):
        schedule.parse_times_text("  ")


def test_register_writes_the_wrapper_and_uses_the_scheduler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    settings = DictSettings()
    scheduler = FakeScheduler()
    result = schedule.register(identity(), settings, scheduler=scheduler)
    assert result.times == (
        dt.time(0),
        dt.time(6),
        dt.time(12),
        dt.time(18),
    )  # the registry's default times, D5
    sched, worker_path = scheduler.calls[0]
    assert sched.times == result.times
    assert worker_path == str(schedule.wrapper_path(identity()))
    assert Path(worker_path).is_file()

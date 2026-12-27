# SPDX-License-Identifier: Apache-2.0
"""SystemdScheduler and FileLock logic, with systemd faked and locks on temp files.

Linux-only: the module's fcntl and /proc code paths skip elsewhere. Nothing here
talks to real systemd.
"""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from tallyport import branding
from tallyport.contracts.platform import NamedMutex, Schedule, Scheduler
from tallyport.platform import linux

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="linux platform module"
)

IDENT = branding.Identity(app_id="acme", display_name="Acme")
D5 = (dt.time(0), dt.time(6), dt.time(12), dt.time(18))


class FakeSystemctl:
    """Records systemctl calls; keeps the enabled timer like systemd would."""

    def __init__(self, *, fail_all: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.enabled: set[str] = set()
        self.fail_all = fail_all

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
        args = list(args)
        self.calls.append(args)
        assert args[0].endswith("systemctl") and args[1] == "--user"
        verb = args[2]

        def done(code: int, out: bytes = b"", err: bytes = b"") -> Any:
            return subprocess.CompletedProcess(args, code, out, err)

        if self.fail_all:
            return done(1, err=b"Failed to connect to bus.")
        if verb == "enable":
            self.enabled.add(next(a for a in args if a.endswith(".timer")))
            return done(0)
        if verb == "disable":
            self.enabled.discard(next(a for a in args if a.endswith(".timer")))
            return done(0)
        if verb == "show":
            if args[3] not in self.enabled:
                return done(0, b"n/a\n")
            # What systemctl really prints: a date, or "@<seconds>" when asked for one.
            unix = "--timestamp=unix" in args
            return done(0, b"@1798027200\n" if unix else b"Wed 2026-12-23 05:00:00 MST\n")
        if verb == "daemon-reload":
            return done(0)
        raise AssertionError(args)


def _scheduler(fake: FakeSystemctl, tmp_path: Path) -> linux.SystemdScheduler:
    return linux.SystemdScheduler(IDENT, runner=fake, unit_dir=tmp_path)


def test_implements_the_contracts() -> None:
    assert isinstance(linux.SystemdScheduler(IDENT), Scheduler)
    assert isinstance(linux.FileLock(Path("/nonexistent/dir/x")), NamedMutex)


def test_register_writes_units_and_enables_timer(tmp_path: Path) -> None:
    fake = FakeSystemctl()
    sched = _scheduler(fake, tmp_path)
    sched.register(Schedule(times=D5), "/usr/bin/acme-worker")
    service = (tmp_path / "acme-sync.service").read_text()
    timer = (tmp_path / "acme-sync.timer").read_text()
    assert "Type=oneshot" in service
    assert "ExecStart=/usr/bin/acme-worker" in service
    assert "WorkingDirectory=/usr/bin" in service
    assert timer.count("OnCalendar=") == 4
    assert "OnCalendar=*-*-* 00:00:00" in timer
    assert "OnCalendar=*-*-* 18:00:00" in timer
    assert "Persistent=true" in timer
    assert "Unit=acme-sync.service" in timer
    assert "WantedBy=timers.target" in timer
    assert any(c[2] == "enable" and c[-1] == "acme-sync.timer" for c in fake.calls)
    assert sched.is_registered()


def test_persistent_off_when_wake_is_off(tmp_path: Path) -> None:
    sched = _scheduler(FakeSystemctl(), tmp_path)
    sched.register(Schedule(times=D5, on_wake=False), "/w")
    assert "Persistent=false" in (tmp_path / "acme-sync.timer").read_text()


def test_sync_at_sign_in_is_its_own_trigger(tmp_path: Path) -> None:
    sched = _scheduler(FakeSystemctl(), tmp_path)
    sched.register(Schedule(times=D5, at_logon=True), "/w")
    assert "OnStartupSec=" in (tmp_path / "acme-sync.timer").read_text()
    sched.register(Schedule(times=D5, at_logon=False), "/w")
    assert "OnStartupSec=" not in (tmp_path / "acme-sync.timer").read_text()


def test_a_skipped_sync_is_not_a_failed_unit(tmp_path: Path) -> None:
    sched = _scheduler(FakeSystemctl(), tmp_path)
    sched.register(Schedule(times=D5), "/w")
    assert "SuccessExitStatus=3 4 5 6\n" in (tmp_path / "acme-sync.service").read_text()


def test_is_current_notices_old_units(tmp_path: Path) -> None:
    sched = _scheduler(FakeSystemctl(), tmp_path)
    schedule = Schedule(times=D5)
    assert not sched.is_current(schedule, "/w")
    sched.register(schedule, "/w")
    assert sched.is_current(schedule, "/w")
    assert not sched.is_current(Schedule(times=D5[:2]), "/w")
    assert not sched.is_current(schedule, "/elsewhere")


def test_register_failure_raises_scheduler_error(tmp_path: Path) -> None:
    sched = _scheduler(FakeSystemctl(fail_all=True), tmp_path)
    with pytest.raises(linux.SchedulerError) as info:
        sched.register(Schedule(times=D5), "/w")
    assert "exit 1" in str(info.value)
    assert "Failed to connect to bus." in str(info.value)


def test_unregister_removes_units(tmp_path: Path) -> None:
    fake = FakeSystemctl()
    sched = _scheduler(fake, tmp_path)
    sched.register(Schedule(times=D5), "/w")
    assert sched.unregister() is True
    assert not (tmp_path / "acme-sync.timer").exists()
    assert not (tmp_path / "acme-sync.service").exists()
    assert sched.unregister() is False
    assert sched.is_registered() is False


def test_next_run_parses_the_timer(tmp_path: Path) -> None:
    fake = FakeSystemctl()
    sched = _scheduler(fake, tmp_path)
    assert sched.next_run() is None
    sched.register(Schedule(times=D5), "/w")
    nxt = sched.next_run()
    assert nxt is not None and nxt.tzinfo is not None
    assert nxt == dt.datetime.fromtimestamp(1798027200, tz=dt.UTC).astimezone()


def test_file_lock_on_a_temp_file(tmp_path: Path) -> None:
    path = tmp_path / "db.sync-lock"
    first = linux.FileLock(path)
    assert first.acquire() is True
    assert first.held
    second = linux.FileLock(path)
    assert second.acquire(timeout_s=0) is False
    assert second.is_held_elsewhere() is True
    assert first.is_held_elsewhere() is False
    first.release()
    assert first.held is False
    assert second.acquire(timeout_s=0) is True
    second.release()


def test_process_started_at_is_recent() -> None:
    started = linux.process_started_at()
    assert started is not None
    now = dt.datetime.now(dt.UTC)
    assert abs((now - started).total_seconds()) < 300


def test_dispatch_returns_linux_implementations() -> None:
    from tallyport import platform
    from tallyport.secrets.secretstore_linux import LinuxSecretStore

    assert isinstance(platform.make_scheduler(IDENT), linux.SystemdScheduler)
    assert isinstance(platform.make_sync_mutex(IDENT), linux.FileLock)
    assert isinstance(platform.make_secret_store(IDENT), LinuxSecretStore)

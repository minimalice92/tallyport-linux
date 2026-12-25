# SPDX-License-Identifier: Apache-2.0
"""Linux implementations of the worker's platform seams (rule 14).

- `SystemdScheduler` implements `contracts.platform.Scheduler` with systemd user
  units named `Identity.task_name`: a oneshot service and a timer with one
  `OnCalendar=` line per scheduled time. `Persistent=true` covers the
  catch-up-after-sleep rule and, since a missed run fires when the user session
  starts, `at_logon` as well.
- `FileLock` is the NamedMutex-shaped lock (both the sync mutex and the database
  lock): an `fcntl.flock` on one file. Like the Windows mutex and file lock, the
  kernel drops it when the process exits, so a crashed worker never leaves a stale
  lock. The file holds no data.
- `run_hidden` starts child processes the way rule 19 asks: no inherited standard
  streams, and its own session so nothing inherits the terminal.
- `process_started_at` reads the process clock from /proc, in UTC.

Every systemd and fcntl call goes through a small adapter that tests replace, so the
logic is covered without touching the real systemd or the real lock files.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from tallyport.branding import Identity
from tallyport.contracts.platform import Schedule
from tallyport.platform import SchedulerError

log = logging.getLogger(__name__)

SYSTEMCTL_TIMEOUT_S: Final = 30.0

Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[bytes]"]


def systemctl_path() -> str:
    """Full path, so a systemctl on PATH in the working folder is never used."""
    return shutil.which("systemctl") or "/usr/bin/systemctl"


def run_hidden(
    args: Sequence[str], *, timeout_s: float = SYSTEMCTL_TIMEOUT_S
) -> subprocess.CompletedProcess[bytes]:
    """Run a child process with no inherited streams (rule 19).

    Output is captured through pipes; stdin is DEVNULL. The session is new, so a
    child never inherits the terminal and nothing it starts outlives the worker.
    """
    return subprocess.run(  # noqa: S603 (fixed executable path, list arguments)
        list(args),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout_s,
        check=False,
        start_new_session=True,
    )


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def default_unit_dir() -> Path:
    """The per-user systemd unit folder."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user"


def state_dir(identity: Identity) -> Path:
    """The per-user state folder, for the sync mutex lock file."""
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / identity.app_id


def sync_mutex_path(identity: Identity) -> Path:
    """The one-sync-at-a-time lock file."""
    return state_dir(identity) / "sync.lock"


def sync_lock_path(identity: Identity, local_appdata: str | None = None) -> Path:
    """The database lock file, beside the database."""
    db = identity.database_path(local_appdata)
    return db.with_name(db.name + ".sync-lock")


def migration_lock_path(identity: Identity, local_appdata: str | None = None) -> Path:
    """The lock that lets one process at a time migrate the database (review R5)."""
    db = identity.database_path(local_appdata)
    return db.with_name(db.name + ".migrate-lock")


class SystemdScheduler:
    """`contracts.platform.Scheduler` on systemd user units for the current user."""

    def __init__(
        self,
        identity: Identity,
        *,
        runner: Runner | None = None,
        unit_dir: Path | None = None,
        clock: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.identity = identity
        self._run: Runner = runner or run_hidden
        self._unit_dir = unit_dir if unit_dir is not None else default_unit_dir()
        self._clock = clock or (lambda: dt.datetime.now().astimezone())

    @property
    def task_name(self) -> str:
        return self.identity.task_name

    def _systemctl(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return self._run([systemctl_path(), "--user", *args])

    def service_text(self, worker_path: str) -> str:
        return (
            "[Unit]\n"
            f"Description={self.identity.display_name} sync worker\n"
            "[Service]\n"
            "Type=oneshot\n"
            f"WorkingDirectory={Path(worker_path).parent}\n"
            f"ExecStart={worker_path}\n"
        )

    def timer_text(self, schedule: Schedule) -> str:
        times = "".join(f"OnCalendar=*-*-* {t:%H:%M}:00\n" for t in dict.fromkeys(schedule.times))
        return (
            "[Unit]\n"
            f"Description={self.identity.display_name} sync timer\n"
            "[Timer]\n"
            f"{times}"
            f"Persistent={'true' if schedule.on_wake else 'false'}\n"
            f"Unit={self.task_name}.service\n"
            "[Install]\n"
            "WantedBy=timers.target\n"
        )

    def _write(self, name: str, text: str) -> None:
        self._unit_dir.mkdir(parents=True, exist_ok=True)
        (self._unit_dir / name).write_text(text)

    def register(self, schedule: Schedule, worker_path: str) -> None:
        """Create or replace the units. Options changes call this again."""
        self._write(f"{self.task_name}.service", self.service_text(worker_path))
        self._write(f"{self.task_name}.timer", self.timer_text(schedule))
        res = self._systemctl("daemon-reload")
        if res.returncode != 0:
            raise SchedulerError(
                f"systemctl daemon-reload failed with exit {res.returncode}: "
                f"{_decode(res.stderr or res.stdout).strip()[:300]}"
            )
        res = self._systemctl("enable", "--now", f"{self.task_name}.timer")
        if res.returncode != 0:
            raise SchedulerError(
                f"systemctl enable failed with exit {res.returncode}: "
                f"{_decode(res.stderr or res.stdout).strip()[:300]}"
            )
        log.info(
            "scheduled timer registered: %d daily times, wake=%s",
            len(set(schedule.times)),
            schedule.on_wake,
        )

    def unregister(self) -> bool:
        if not self.is_registered():
            return False
        res = self._systemctl("disable", "--now", f"{self.task_name}.timer")
        if res.returncode != 0:
            raise SchedulerError(f"systemctl disable failed with exit {res.returncode}")
        for suffix in (".service", ".timer"):
            (self._unit_dir / f"{self.task_name}{suffix}").unlink(missing_ok=True)
        self._systemctl("daemon-reload")
        return True

    def is_registered(self) -> bool:
        return (self._unit_dir / f"{self.task_name}.timer").exists()

    def next_run(self) -> dt.datetime | None:
        """The timer's next fire, local time; None when unknown or not registered."""
        res = self._systemctl(
            "show", f"{self.task_name}.timer", "-p", "NextElapseUSecRealtime", "--value"
        )
        text = _decode(res.stdout).strip()
        if res.returncode != 0 or not text or text == "n/a":
            return None
        try:
            micros = int(text)
        except ValueError:
            return None
        return dt.datetime.fromtimestamp(micros / 1_000_000, tz=dt.UTC).astimezone()


class FileLock:
    """A NamedMutex-shaped lock on one file (fcntl.flock).

    flock locks belong to the open file description and vanish when the process
    exits, so a crashed worker never leaves a stale lock. The file holds no data.
    """

    POLL_S: Final = 0.05

    def __init__(self, path: Path, *, sleep: Callable[[float], None] = time.sleep) -> None:
        self.path = path
        self._fd: int | None = None
        self._sleep = sleep

    @property
    def held(self) -> bool:
        return self._fd is not None

    def _try_lock(self) -> int | None:
        import fcntl

        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            # fcntl is Linux-only: Windows mypy cannot see it (the mirror of the
            # winreg lines in ui/platform.py, which Windows mypy resolves fine).
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[attr-defined]
        except OSError:
            os.close(fd)
            return None
        return fd

    def acquire(self, timeout_s: float = 0.0) -> bool:
        if self._fd is not None:
            return True
        deadline = time.monotonic() + max(0.0, timeout_s)
        while True:
            fd = self._try_lock()
            if fd is not None:
                self._fd = fd
                return True
            if time.monotonic() >= deadline:
                return False
            self._sleep(self.POLL_S)

    def release(self) -> None:
        if self._fd is None:
            return
        import fcntl

        fd, self._fd = self._fd, None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)  # type: ignore[attr-defined]
        finally:
            os.close(fd)

    def is_held_elsewhere(self) -> bool:
        if self._fd is not None:
            return False
        fd = self._try_lock()
        if fd is None:
            return True
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)  # type: ignore[attr-defined]
        os.close(fd)
        return False


def database_in_use(path: Path) -> bool:
    """True when another process has `path` open: scan /proc for fd links, the
    Linux equivalent of the Windows rename probe (any open handle counts, SQLite
    included; this process's own handles are skipped)."""
    target = str(Path(path).resolve())
    try:
        procs = [p for p in Path("/proc").iterdir() if p.name.isdigit()]
    except OSError:
        return False
    for proc in procs:
        try:
            for fd in (proc / "fd").iterdir():
                try:
                    if os.readlink(fd) == target:
                        return True
                except OSError:
                    continue
        except OSError:
            continue
    return False


def process_started_at() -> dt.datetime | None:
    """When this process started, in UTC; None if /proc won't say."""
    try:
        stat = Path("/proc/self/stat").read_text()
        # Field 22 (starttime, clock ticks since boot) sits after "comm", which may
        # contain spaces and parentheses: parse everything after the last ")".
        ticks = int(stat.rpartition(")")[2].split()[19])
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        hz = os.sysconf("SC_CLK_TCK")  # type: ignore[attr-defined]  # Linux-only
    except OSError, ValueError, IndexError:
        return None
    boot = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=uptime)
    return boot + dt.timedelta(seconds=ticks / hz)

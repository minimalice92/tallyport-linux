# SPDX-License-Identifier: Apache-2.0
"""Platform seams owned by the worker lane (rule 14).

Dispatch lives here: every consumer asks for a seam and gets this machine's
implementation. `task_xml` builds and reads the Task Scheduler definition (pure
Python, testable anywhere); `windows` and `linux` hold the only code that calls
schtasks.exe, Win32, systemd and fcntl; everything else uses the
`contracts.platform` Protocols.
"""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tallyport.branding import Identity
from tallyport.contracts.platform import NamedMutex, Scheduler, SecretStore


class SchedulerError(Exception):
    """The platform scheduler failed. The message carries its exit code and output,
    never secrets."""


def _impl() -> Any:
    """This machine's platform module: `windows` or `linux`, imported late."""
    if sys.platform == "win32":
        from tallyport.platform import windows

        return windows
    if sys.platform.startswith("linux"):
        from tallyport.platform import linux

        return linux
    raise NotImplementedError(f"no platform implementation for {sys.platform!r}")


def make_scheduler(identity: Identity) -> Scheduler:
    """Per-user sync task: Task Scheduler on Windows, systemd user timer on Linux."""
    if sys.platform == "win32":
        from tallyport.platform.windows import TaskScheduler

        return TaskScheduler(identity)
    if sys.platform.startswith("linux"):
        from tallyport.platform.linux import SystemdScheduler

        return SystemdScheduler(identity)
    raise NotImplementedError(f"no platform implementation for {sys.platform!r}")


def make_sync_mutex(identity: Identity) -> NamedMutex:
    """The one-sync-at-a-time mutex: a Win32 named mutex, or a lock file on Linux."""
    if sys.platform == "win32":
        from tallyport.platform.windows import WindowsMutex

        return WindowsMutex(identity.mutex_sync)
    if sys.platform.startswith("linux"):
        from tallyport.platform.linux import FileLock, sync_mutex_path

        return FileLock(sync_mutex_path(identity))
    raise NotImplementedError(f"no platform implementation for {sys.platform!r}")


def make_file_lock(path: Path) -> NamedMutex:
    """The database/migration lock at `path` (byte-range lock or fcntl.flock)."""
    lock: NamedMutex = _impl().FileLock(path)
    return lock


def make_secret_store(identity: Identity, *, interactive: bool = False) -> SecretStore:
    """Credential Manager on Windows, Secret Service (KDE Wallet, GNOME Keyring) on
    Linux, under the app's own targets (rule 4). `interactive`: this process has a
    window, so a locked Linux keyring may ask the user to unlock it."""
    if sys.platform == "win32":
        from tallyport.secrets.wincred import WinCredStore

        return WinCredStore(identity)
    if sys.platform.startswith("linux"):
        from tallyport.secrets.secretstore_linux import LinuxSecretStore

        return LinuxSecretStore(identity, interactive=interactive)
    raise NotImplementedError(f"no platform implementation for {sys.platform!r}")


def run_hidden(
    args: Sequence[str], *, timeout_s: float = 30.0
) -> subprocess.CompletedProcess[bytes]:
    """Start a child process the way rule 19 asks, on this platform."""
    result: subprocess.CompletedProcess[bytes] = _impl().run_hidden(args, timeout_s=timeout_s)
    return result


def database_in_use(path: Path) -> bool:
    """True when another process has the database file in use (restore busy check)."""
    in_use: bool = _impl().database_in_use(path)
    return in_use


def process_started_at() -> dt.datetime | None:
    """When this process started, in UTC; None where the platform won't say."""
    started: dt.datetime | None = _impl().process_started_at()
    return started


def sync_lock_path(identity: Identity, local_appdata: str | None = None) -> Path:
    """The database lock file, beside the database."""
    path: Path = _impl().sync_lock_path(identity, local_appdata)
    return path


def migration_lock_path(identity: Identity, local_appdata: str | None = None) -> Path:
    """The lock that lets one process at a time migrate the database (review R5)."""
    path: Path = _impl().migration_lock_path(identity, local_appdata)
    return path

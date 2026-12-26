# SPDX-License-Identifier: Apache-2.0
"""The Settings tab's schedule: save the times, then register the systemd user timer.

The timer runs a small wrapper script that execs the worker's scheduled sync
(`python -m tallyport.worker sync --trigger schedule`), because the packed-worker
path the Windows Task Scheduler uses does not exist when running from a checkout.
The registration itself is worker.schedule.apply_schedule over the platform's
Scheduler seam, so the same settings drive both platforms. The pure parts (the
wrapper text, the times parsing) are tested without a display.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Final

from tallyport.branding import Identity
from tallyport.contracts.platform import Schedule, Scheduler
from tallyport.contracts.settings import SettingsStore
from tallyport.platform.linux import state_dir
from tallyport.worker.schedule import apply_schedule, parse_times

log = logging.getLogger(__name__)

_PACKAGE: Final = __name__.split(".", 1)[0]  # the package, never spelled out (child.py's rule)
WRAPPER_NAME: Final = "sync-worker.sh"


def wrapper_path(ident: Identity) -> Path:
    """The wrapper script the systemd timer runs, in the state folder."""
    return state_dir(ident) / WRAPPER_NAME


def wrapper_text(python: str) -> str:
    """The wrapper's content: the worker's scheduled sync, jitter and all."""
    return f"#!/bin/sh\nexec {python} -m {_PACKAGE}.worker sync --trigger schedule\n"


def write_wrapper(ident: Identity, *, python: str | None = None) -> Path:
    """Write (and make executable) the wrapper the timer will run."""
    path = wrapper_path(ident)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(wrapper_text(python or sys.executable), encoding="utf-8")
    path.chmod(0o755)
    return path


def parse_times_text(text: str) -> list[str]:
    """The settings tab's line edit to "HH:MM" strings; ValueError on junk."""
    values = [part.strip() for part in text.split(",") if part.strip()]
    if not values:
        raise ValueError("no times given")
    return [f"{t.hour:02d}:{t.minute:02d}" for t in parse_times(values)]


def register(
    ident: Identity, settings: SettingsStore, *, scheduler: Scheduler | None = None
) -> Schedule:
    """Write the wrapper and register the timer from the current settings."""
    from tallyport.platform import make_scheduler

    wrapper = write_wrapper(ident)
    return apply_schedule(settings, scheduler or make_scheduler(ident), str(wrapper))

# SPDX-License-Identifier: Apache-2.0
"""What the worker that holds the sync lock is doing: `activity.json`.

The lock alone says only "busy", and a bank link holds it for as long as the browser
is open. Without this file the tray showed such a link as a sync at 0%, and the user
had no way to see or stop it. The file carries the command, its run and the process:
never a bank, an amount or a token (rule 20). It is only believed while the lock is
held, so a file left by a crash is harmless.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

from tallyport.contracts.worker import Command
from tallyport.worker.files import read_text, write_atomic

VERSION: Final = 1
# The commands that wait for the user in their browser.
LINK_COMMANDS: Final = frozenset(
    {Command.LINK, Command.RELOGIN, Command.UPDATE_ACCOUNTS, Command.REPLACE}
)


@dataclass(frozen=True)
class Activity:
    command: str
    run_id: int | None = None
    pid: int = 0
    started_at: str = ""
    version: int = VERSION

    @property
    def linking(self) -> bool:
        return self.command in LINK_COMMANDS


def announce(path: Path, command: str, run_id: int | None = None) -> None:
    """Best effort: a failure here never fails the command."""
    now = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    with contextlib.suppress(OSError):
        write_atomic(path, json.dumps(asdict(Activity(command, run_id, os.getpid(), now))))


def clear(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


def read(path: Path) -> Activity | None:
    text = read_text(path)
    if text is None:
        return None
    try:
        d = json.loads(text)
        if d.get("version") != VERSION:
            return None
        run_id = d.get("run_id")
        return Activity(
            command=str(d["command"]),
            run_id=int(run_id) if run_id is not None else None,
            pid=int(d.get("pid") or 0),
            started_at=str(d.get("started_at") or ""),
        )
    except ValueError, TypeError, KeyError, AttributeError:
        return None

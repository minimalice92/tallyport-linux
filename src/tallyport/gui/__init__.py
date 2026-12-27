# SPDX-License-Identifier: Apache-2.0
"""The Linux window: a Qt port of the wx app's one Properties-style window (lane E).

Logic stays in plain modules (schedule, updates) with tests that need no display;
the Qt widgets in app.py and wizard.py are thin. All user-visible text is in
ui.glossary (rule 22). The window never calls Plaid: it starts the worker
(rule 5), the same way the wx tray does, through ui.workerclient.WorkerClient.
PySide6 is imported lazily inside run(), never at package import, so nothing
that does not open the window pays for Qt (or fails without it).
"""

from __future__ import annotations

from pathlib import Path

from tallyport.branding import Identity
from tallyport.contracts.platform import SecretStore


def run(
    *,
    ident: Identity,
    store: SecretStore,
    db_path: Path | None = None,
    local_appdata: str | None = None,
) -> int:
    """Open the window (blocking); PySide6 is imported here, not at package import."""
    from tallyport.gui.app import run_window

    return run_window(ident=ident, store=store, db_path=db_path, local_appdata=local_appdata)

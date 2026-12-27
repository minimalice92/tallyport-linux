# SPDX-License-Identifier: Apache-2.0
"""The Linux app: tray icon and window (Qt), over the same shared logic as the Windows
app.

What to show and what each action means is decided in `tallyport.ui`, which needs no
display; the modules here only draw it. All user-visible text is in `ui.glossary`
(rule 22). PySide6 is imported inside `run`, never at package import, so the other
commands don't pay for it, or fail without it.
"""

from __future__ import annotations

from collections.abc import Callable

from tallyport.branding import Identity

TABS = ("general", "connections", "activity", "options")


def run(ident: Identity, *, tab: str | None, err: Callable[[str], object]) -> int:
    """Run the app until it is ended; `tab` None starts with only the tray icon."""
    from tallyport.gui.app import run as run_app

    return run_app(ident, tab=tab, err=err)

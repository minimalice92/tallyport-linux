# SPDX-License-Identifier: Apache-2.0
"""The in-app update check (F17): the GitHub release feed, a desktop notice, and
the link the user follows. The app only opens the release page; it never
downloads (the plan's update rule). The checker and the notice are plain and
tested without a display; the dialog lives in app.py.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import httpx

from tallyport import __version__
from tallyport.branding import Identity
from tallyport.contracts.services import ReleaseInfo
from tallyport.contracts.settings import SettingsStore
from tallyport.ui.glossary import t
from tallyport.worker.update_check import GitHubUpdateChecker

log = logging.getLogger(__name__)


def check(
    settings: SettingsStore,
    *,
    force: bool = False,
    client_factory: Callable[[], httpx.Client] | None = None,
) -> ReleaseInfo | None:
    """The newest release if it is newer than this build, else None. Network and
    feed problems are answered from the last good result (the checker's rule).
    `client_factory` is a test seam; the default is the checker's own."""
    kwargs: dict[str, Any] = {"current_version": __version__}
    if client_factory is not None:
        kwargs["client_factory"] = client_factory
    return GitHubUpdateChecker(settings, **kwargs).check(force=force)


def notify(ident: Identity, release: ReleaseInfo) -> None:
    """One desktop notification; silent when there is no session bus."""
    from tallyport.platform.notify import notify as send
    from tallyport.platform.sni import JeepneyBus

    bus = JeepneyBus()
    try:
        bus.open()
        send(
            bus,
            ident=ident,
            summary=t("update.notify.title", version=release.version),
            body=t("update.notify.body"),
        )
    except Exception as ex:
        log.warning("update notification failed: %s", type(ex).__name__)
    finally:
        with contextlib.suppress(Exception):
            bus.close()

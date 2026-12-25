# SPDX-License-Identifier: Apache-2.0
"""Desktop notifications: the freedesktop Notifications interface over the bus.

One `Notify` call to org.freedesktop.Notifications — the interface KDE and GNOME
both implement — through the tray's bus seam. Nothing here owns a connection:
the caller opens and closes the bus, the way the tray does. Failures are the
caller's to report: no session bus or no notification server simply raises, and
the tray turns that into a log line, never a crash.
"""

from __future__ import annotations

from typing import Final

from tallyport.branding import Identity
from tallyport.platform.sni import TrayBus

NOTIFICATIONS_SERVICE: Final = "org.freedesktop.Notifications"
NOTIFICATIONS_PATH: Final = "/org/freedesktop/Notifications"
NOTIFICATIONS_INTERFACE: Final = "org.freedesktop.Notifications"
NOTIFY_SIGNATURE: Final = "susssasa{sv}i"


def notify(
    bus: TrayBus,
    *,
    ident: Identity,
    summary: str,
    body: str = "",
    urgency: int = 1,
) -> str | None:
    """Send one desktop notification; the server's id as text, or None when silent.

    `urgency` follows the spec's 0 (low), 1 (normal) and 2 (critical).
    """
    reply = bus.call(
        NOTIFICATIONS_SERVICE,
        NOTIFICATIONS_PATH,
        NOTIFICATIONS_INTERFACE,
        "Notify",
        NOTIFY_SIGNATURE,
        (ident.display_name, 0, "", summary, body, [], {"urgency": urgency}, -1),
    )
    return str(reply[0]) if reply else None

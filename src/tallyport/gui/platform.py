# SPDX-License-Identifier: Apache-2.0
"""What the Linux app needs from the desktop, behind small classes (rule 14): start at
sign-in, one running copy, waking from sleep, and waiting for the tray at sign-in."""

from __future__ import annotations

import logging
import sys
import time
from collections.abc import Callable
from typing import Final

from PySide6.QtNetwork import QLocalServer, QLocalSocket

from tallyport.branding import Identity
from tallyport.platform import autostart
from tallyport.platform.linux import FileLock, state_dir

log = logging.getLogger(__name__)

TRAY_SERVICE: Final = "org.kde.StatusNotifierWatcher"
SLEPT_S: Final = 5.0
CONNECT_MS: Final = 1000


class DesktopStartup:
    """ui.services.StartupEntry over the desktop's autostart folder."""

    def __init__(self, identity: Identity) -> None:
        self.identity = identity

    def enabled(self) -> bool:
        return autostart.desktop_entry_path(self.identity).exists()

    def set(self, enabled: bool) -> None:
        if enabled:
            autostart.enable(self.identity)
        else:
            autostart.disable(self.identity)


class SingleInstance:
    """One tray per user. The lock says whether a copy runs; the socket next to it
    lets a second start tell the first to show its window."""

    def __init__(self, identity: Identity) -> None:
        folder = state_dir(identity)
        self.lock = FileLock(folder / "tray.lock")
        self.address = str(folder / "tray.sock")
        self.server: QLocalServer | None = None

    def claim(self) -> bool:
        return self.lock.acquire(0.0)

    def listen(self, on_message: Callable[[str], None]) -> None:
        """Only after `claim`: a socket file that is still there is a dead one."""
        QLocalServer.removeServer(self.address)
        server = QLocalServer()
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)

        def arrived() -> None:
            peer = server.nextPendingConnection()
            if peer is None:
                return

            def read() -> None:
                on_message(bytes(peer.readLine(64).data()).decode("ascii", "ignore").strip())
                peer.disconnectFromServer()

            peer.disconnected.connect(peer.deleteLater)
            if peer.canReadLine():
                read()
            else:
                peer.readyRead.connect(read)

        server.newConnection.connect(arrived)
        if not server.listen(self.address):
            log.warning("a second start can't reach this one: %s", server.errorString())
        self.server = server

    def tell_running(self, message: str) -> bool:
        """False: a copy runs but doesn't answer (an older version)."""
        peer = QLocalSocket()
        peer.connectToServer(self.address)
        if not peer.waitForConnected(CONNECT_MS):
            return False
        peer.write(message.encode("ascii", "ignore") + b"\n")
        peer.waitForBytesWritten(CONNECT_MS)
        peer.waitForDisconnected(CONNECT_MS)
        return True

    def close(self) -> None:
        if self.server is not None:
            self.server.close()
            self.server = None
        self.lock.release()


def _slept() -> float:
    """Seconds this PC has spent asleep since it started: only one of the two clocks
    runs on while it sleeps."""
    if sys.platform != "linux":
        return 0.0
    return time.clock_gettime(time.CLOCK_BOOTTIME) - time.clock_gettime(time.CLOCK_MONOTONIC)


class WakeWatch:
    """True once after each sleep. Asked on every tick, so it needs no system bus."""

    def __init__(self, slept: Callable[[], float] = _slept) -> None:
        self.slept = slept
        self.before = slept()

    def woke(self) -> bool:
        now = self.slept()
        woke = now - self.before > SLEPT_S
        self.before = now
        return woke


def tray_ready() -> bool:
    """Whether the desktop's tray is up. Qt looks once and remembers, so at sign-in the
    app must not ask it too early."""
    from PySide6.QtDBus import QDBusConnection

    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return False
    return bool(bus.interface().isServiceRegistered(TRAY_SERVICE).value())

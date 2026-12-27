# SPDX-License-Identifier: Apache-2.0
"""The session-bus seam: the protocol a fake must satisfy, and jeepney's take on it.

Nothing here touches a real session bus: the seam test only checks the shape
(rule 14); the calls themselves are covered by the `notify` command test.
"""

from __future__ import annotations

from tallyport.platform import bus


class FakeBus:
    """Stands in for a session bus: no connection, just the seam's shape."""

    def open(self) -> None:
        pass

    def call(self, dest, path, interface, member, signature, body):
        return ()

    def close(self) -> None:
        pass


def test_the_jeepney_bus_implements_the_seam() -> None:
    assert isinstance(FakeBus(), bus.Bus)
    for method in ("open", "call", "close"):
        assert callable(getattr(bus.JeepneyBus, method))


def test_close_before_open_is_safe() -> None:
    bus.JeepneyBus().close()  # no connection was opened: nothing to close

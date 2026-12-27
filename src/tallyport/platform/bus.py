# SPDX-License-Identifier: Apache-2.0
"""The session-bus seam (rule 14): one jeepney connection for D-Bus method calls.

`notify` is the caller: it opens the bus, makes its one call and closes it again.
The `Bus` protocol exists so tests can swap in a fake with no session bus.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Bus(Protocol):
    """The session-bus operations the callers need; tests swap in a fake."""

    def open(self) -> None: ...
    def call(
        self,
        dest: str,
        path: str,
        interface: str,
        member: str,
        signature: str,
        body: tuple[object, ...],
    ) -> tuple[object, ...]: ...
    def close(self) -> None: ...


class JeepneyBus:
    """`Bus` on jeepney over the session bus (the only jeepney code here)."""

    def __init__(self, bus: str = "SESSION", *, timeout_s: float = 10.0) -> None:
        self._bus = bus
        self._timeout = timeout_s
        self._conn: Any = None

    def open(self) -> None:
        from jeepney.io.blocking import open_dbus_connection

        self._conn = open_dbus_connection(bus=self._bus)

    def call(
        self,
        dest: str,
        path: str,
        interface: str,
        member: str,
        signature: str,
        body: tuple[object, ...],
    ) -> tuple[object, ...]:
        from jeepney import new_method_call
        from jeepney.wrappers import DBusAddress, unwrap_msg

        if self._conn is None:
            raise RuntimeError("the bus is not open")
        msg = new_method_call(
            DBusAddress(path, bus_name=dest, interface=interface), member, signature, body
        )
        return tuple(unwrap_msg(self._conn.send_and_get_reply(msg, timeout=self._timeout)))

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

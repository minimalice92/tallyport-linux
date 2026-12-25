# SPDX-License-Identifier: Apache-2.0
"""Linux tray presence: a StatusNotifierItem (SNI) over the session bus.

The Windows tray is a wx app (lane E); Linux has no wx wheels, so the tray here
is a pure-Python SNI item (jeepney over the session bus) that opens the web
dashboard on click. The item owns `org.kde.StatusNotifierItem-<pid>-<instance>`,
exports the spec's properties at `/StatusNotifierItem` (the interface KDE's own
KStatusNotifierItem uses) and registers with `org.kde.StatusNotifierWatcher`.

Rule 14: every D-Bus call lives in `JeepneyBus`, behind the `TrayBus` seam; the
item logic (`TrayApp`, the icons) is pure Python and tested with a fake bus in
tests/platform/test_sni.py. Icon pixmaps are drawn in code — ARGB32 in network
byte order, per the spec's Icons section — so no image library is needed.
"""

from __future__ import annotations

import logging
import os
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Protocol, runtime_checkable

log = logging.getLogger(__name__)

WATCHER_SERVICE: Final = "org.kde.StatusNotifierWatcher"
WATCHER_PATH: Final = "/StatusNotifierWatcher"
WATCHER_INTERFACE: Final = "org.kde.StatusNotifierWatcher"
ITEM_INTERFACE: Final = "org.kde.StatusNotifierItem"
ITEM_PATH: Final = "/StatusNotifierItem"
PROPERTIES_INTERFACE: Final = "org.freedesktop.DBus.Properties"
PEER_INTERFACE: Final = "org.freedesktop.DBus.Peer"
INTROSPECT_INTERFACE: Final = "org.freedesktop.DBus.Introspectable"

CATEGORY: Final = "ApplicationStatus"


class TrayError(Exception):
    """The tray could not start: no session bus, name taken, no watcher."""


def item_bus_name(pid: int | None = None, instance: int = 0) -> str:
    """The spec's bus name for one item instance: `org.kde.StatusNotifierItem-PID-ID`."""
    return f"org.kde.StatusNotifierItem-{os.getpid() if pid is None else pid}-{instance}"


# --- icons -------------------------------------------------------------------------------

_BG: Final = (0x17, 0x1A, 0x20, 0xFF)  # panel colour, matches html/dashboard.html
_ACCENT: Final = (0x2D, 0xD4, 0xBF, 0xFF)  # teal accent, matches the dashboard
_BAR_HEIGHTS: Final = (0.52, 0.80, 0.64)  # three tally bars, bottom-aligned
_TRAY_SIZES: Final = (22, 32)  # the sizes KDE's tray asks for
_SS: Final = 4  # supersampling factor: smooth edges without an image library


@dataclass(frozen=True)
class Pixmap:
    """One icon frame: ARGB32, network byte order (the spec's Icons section)."""

    width: int
    height: int
    data: bytes

    def as_wire(self) -> tuple[int, int, bytes]:
        return (self.width, self.height, self.data)


def _render(size: int) -> Pixmap:
    """Draw one icon: a rounded dark badge with three teal tally bars."""
    s = size * _SS
    margin = max(1, round(s * 0.13))
    radius = max(1, round(s * 0.22))
    inner = s - 2 * margin
    bar_w = max(1, round(inner * 0.20))
    gap = max(1, (inner - 3 * bar_w) // 2)
    bars: list[tuple[int, int, int, int]] = []
    x = margin + gap
    bottom = s - margin
    for frac in _BAR_HEIGHTS:
        h = max(1, round(inner * frac))
        bars.append((x, bottom - h, x + bar_w, bottom))
        x += bar_w + gap
    out = bytearray(size * size * 4)
    for py in range(size):
        row = py * size
        for px in range(size):
            a_sum = r_sum = g_sum = b_sum = 0
            for sy in range(py * _SS, py * _SS + _SS):
                for sx in range(px * _SS, px * _SS + _SS):
                    if not (margin <= sx < s - margin and margin <= sy < s - margin):
                        continue
                    cx = min(max(sx, margin + radius), s - 1 - margin - radius)
                    cy = min(max(sy, margin + radius), s - 1 - margin - radius)
                    if (sx - cx) ** 2 + (sy - cy) ** 2 > radius**2:
                        continue
                    color = _BG
                    for bx0, by0, bx1, by1 in bars:
                        if bx0 <= sx < bx1 and by0 <= sy < by1:
                            color = _ACCENT
                            break
                    ar, ag, ab, aa = color
                    r_sum += ar
                    g_sum += ag
                    b_sum += ab
                    a_sum += aa
            n = _SS * _SS
            i = (row + px) * 4
            out[i : i + 4] = struct.pack(">BBBB", a_sum // n, r_sum // n, g_sum // n, b_sum // n)
    return Pixmap(size, size, bytes(out))


def draw_tray_icons() -> tuple[Pixmap, ...]:
    """The tray icon set, in the sizes hosts pick from."""
    return tuple(_render(size) for size in _TRAY_SIZES)


# --- the bus seam ------------------------------------------------------------------------


@dataclass(frozen=True)
class Incoming:
    """One incoming D-Bus message, parsed into plain values (no jeepney types)."""

    sender: str
    path: str
    interface: str
    member: str
    args: tuple


Reply = tuple[str, tuple]  # (signature, body); None means "no reply"
Dispatch = Callable[[Incoming], "Reply | None"]


# jeepney's Variant parses only the first type of a variant's signature, so a
# struct-valued variant (ToolTip: sa(iiay)ss) cannot go through it. These build
# the body bytes directly; `serial` stays the connection's (see _wire_message).


def _value_type(sig: str):
    """The D-Bus type for one variant's signature, struct signatures included."""
    from jeepney.low_level import parse_signature

    toks = list(sig)
    first = parse_signature(toks)
    if not toks:
        return first
    return parse_signature(list(f"({sig})"))


def _variant_bytes(variant: tuple[str, object], pos: int, endianness, fds=None) -> bytes:
    from jeepney.low_level import simple_types

    sig, value = variant
    sig_buf = simple_types["g"].serialise(sig, pos, endianness, fds=fds)
    return sig_buf + _value_type(sig).serialise(value, pos + len(sig_buf), endianness, fds=fds)


def _props_bytes(values: dict[str, tuple[str, object]], pos: int, endianness, fds=None) -> bytes:
    """An a{sv} body, byte-identical to what jeepney's Array would emit — except
    the variants may hold structs (jeepney's Variant cannot serialise those)."""
    from jeepney.low_level import padding, simple_types

    pad1 = padding(pos, 4)  # array alignment, before the length prefix
    pad2 = padding(pos + pad1 + 4, 8)  # first dict entry (struct) alignment
    data = bytearray()
    cur = pos + pad1 + 4 + pad2
    for key, variant in values.items():
        if data:  # later entries pad to 8 inside the counted array data
            pad = padding(cur, 8)
            data += b"\0" * pad
            cur += pad
        key_buf = simple_types["s"].serialise(key, cur, endianness, fds=fds)
        var_buf = _variant_bytes(variant, cur + len(key_buf), endianness, fds=fds)
        data += key_buf + var_buf
        cur += len(key_buf) + len(var_buf)
    return (
        b"\0" * pad1
        + simple_types["u"].serialise(len(data), pos + pad1, endianness, fds=fds)
        + b"\0" * pad2
        + bytes(data)
    )


def _signal_props_bytes(
    payload: tuple[str, dict[str, tuple[str, object]], list[str]],
    pos: int,
    endianness,
    fds=None,
) -> bytes:
    """The PropertiesChanged body: interface, changed variants, invalidated names."""
    from jeepney.low_level import parse_signature, simple_types

    iface, values, invalidated = payload
    cur = pos
    iface_buf = simple_types["s"].serialise(iface, cur, endianness, fds=fds)
    cur += len(iface_buf)
    vals_buf = _props_bytes(values, cur, endianness, fds=fds)
    cur += len(vals_buf)
    inv_buf = parse_signature(list("as")).serialise(invalidated, cur, endianness, fds=fds)
    return iface_buf + vals_buf + inv_buf


def _wire_message(
    msg_type: int,
    signature: str,
    payload: object,
    reply_to=None,
    *,
    path: str | None = None,
    interface: str | None = None,
    member: str | None = None,
):
    """A Message whose variant body serialises correctly (jeepney's Variant can't).

    `signature` is "v" (payload: one variant), "a{sv}" (payload: a dict of
    variants) or "sa{sv}as" (payload: interface, dict, invalidated names);
    everything else goes through the normal jeepney builders.
    """
    from jeepney import HeaderFields, Message
    from jeepney.low_level import padding
    from jeepney.wrappers import new_header

    header = new_header(msg_type)
    header.fields[HeaderFields.signature] = signature
    if path is not None:
        header.fields[HeaderFields.path] = path
    if interface is not None:
        header.fields[HeaderFields.interface] = interface
    if member is not None:
        header.fields[HeaderFields.member] = member
    if reply_to is not None:
        header.fields[HeaderFields.reply_serial] = reply_to.header.serial
        sender = reply_to.header.fields.get(HeaderFields.sender, None)
        if sender is not None:
            header.fields[HeaderFields.destination] = sender

    class Wire(Message):
        def serialise(self, serial=None, fds=None) -> bytes:
            endian = self.header.endianness
            if signature == "v":
                body_buf = _variant_bytes(payload, 0, endian, fds=fds)
            elif signature == "a{sv}":
                body_buf = _props_bytes(payload, 0, endian, fds=fds)
            else:
                body_buf = _signal_props_bytes(payload, 0, endian, fds=fds)
            self.header.body_length = len(body_buf)
            header_buf = self.header.serialise(serial=serial)
            return header_buf + b"\0" * padding(len(header_buf), 8) + body_buf

    return Wire(header, payload)


@runtime_checkable
class TrayBus(Protocol):
    """The session-bus operations the tray needs; tests swap in a fake."""

    def open(self) -> None: ...
    def request_name(self, name: str) -> bool: ...
    def call(
        self, dest: str, path: str, interface: str, member: str, signature: str, body: tuple
    ) -> tuple: ...
    def emit_props(
        self, path: str, interface: str, member: str, values: dict[str, tuple[str, object]]
    ) -> None: ...
    def run(self, stop: threading.Event, dispatch: Dispatch) -> None: ...
    def close(self) -> None: ...


class JeepneyBus:
    """`TrayBus` on jeepney over the session bus (the only jeepney code here)."""

    POLL_S: Final = 0.25

    def __init__(self, bus: str = "SESSION", *, timeout_s: float = 10.0) -> None:
        self._bus = bus
        self._timeout = timeout_s
        self._conn = None
        self._proxy = None

    def open(self) -> None:
        from jeepney.bus_messages import message_bus
        from jeepney.io.blocking import Proxy, open_dbus_connection

        self._conn = open_dbus_connection(bus=self._bus)
        self._proxy = Proxy(message_bus, self._conn, timeout=self._timeout)
        self._unique = self._conn.unique_name  # open_dbus_connection already said Hello

    def request_name(self, name: str) -> bool:
        return bool(self._proxy.RequestName(name, 0)[0] == 1)

    def call(
        self, dest: str, path: str, interface: str, member: str, signature: str, body: tuple
    ) -> tuple:
        from jeepney import new_method_call
        from jeepney.wrappers import DBusAddress, unwrap_msg

        msg = new_method_call(
            DBusAddress(path, bus_name=dest, interface=interface), member, signature, body
        )
        return unwrap_msg(self._conn.send_and_get_reply(msg, timeout=self._timeout))

    def emit_props(
        self, path: str, interface: str, member: str, values: dict[str, tuple[str, object]]
    ) -> None:
        from jeepney import MessageType

        self._conn.send(
            _wire_message(
                MessageType.signal,
                "sa{sv}as",
                (interface, values, []),
                path=path,
                interface=interface,
                member=member,
            )
        )

    def run(self, stop: threading.Event, dispatch: Dispatch) -> None:
        """Serve incoming method calls until `stop`; signals are ignored (none needed)."""
        from jeepney import HeaderFields, MessageType, new_method_return
        from jeepney.wrappers import unwrap_msg

        while not stop.is_set():
            try:
                msg = self._conn.receive(timeout=self.POLL_S)
            except TimeoutError:
                continue
            except OSError as ex:
                log.error("session bus connection lost: %s", type(ex).__name__)
                stop.set()
                return
            fields = msg.header.fields
            if msg.header.message_type is not MessageType.method_call:
                continue
            if fields.get(HeaderFields.path) != ITEM_PATH:
                continue
            try:
                args = unwrap_msg(msg) if msg.body else ()
                incoming = Incoming(
                    sender=fields.get(HeaderFields.sender, "") or "",
                    path=ITEM_PATH,
                    interface=fields.get(HeaderFields.interface, "") or "",
                    member=fields.get(HeaderFields.member, "") or "",
                    args=tuple(args),
                )
                reply = dispatch(incoming)
                if reply is not None:
                    sig, body = reply
                    if sig == "v":
                        self._conn.send(
                            _wire_message(MessageType.method_return, "v", body[0], reply_to=msg)
                        )
                    elif sig == "a{sv}":
                        self._conn.send(
                            _wire_message(MessageType.method_return, "a{sv}", body, reply_to=msg)
                        )
                    else:
                        self._conn.send(new_method_return(msg, sig, body))
            except Exception as ex:  # a bad call must not end the tray
                log.warning("tray call failed: %s", type(ex).__name__)

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


# --- the item ----------------------------------------------------------------------------

INTROSPECTION_XML: Final = f"""<!DOCTYPE node PUBLIC
 "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="{PROPERTIES_INTERFACE}">
    <method name="Get">
      <arg name="interface_name" type="s" direction="in"/>
      <arg name="property_name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Set">
      <arg name="interface_name" type="s" direction="in"/>
      <arg name="property_name" type="s" direction="in"/>
      <arg name="value" type="v" direction="in"/>
    </method>
    <method name="GetAll">
      <arg name="interface_name" type="s" direction="in"/>
      <arg name="properties" type="a{{sv}}" direction="out"/>
    </method>
    <signal name="PropertiesChanged">
      <arg name="interface_name" type="s"/>
      <arg name="changed_properties" type="a{{sv}}"/>
      <arg name="invalidated_properties" type="as"/>
    </signal>
  </interface>
  <interface name="{PEER_INTERFACE}">
    <method name="Ping"/>
  </interface>
  <interface name="{INTROSPECT_INTERFACE}">
    <method name="Introspect">
      <arg name="xml" type="s" direction="out"/>
    </method>
  </interface>
  <interface name="{ITEM_INTERFACE}">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
  </interface>
</node>
"""

# The freedesktop names Plasma calls, plus the ayatana `Item*` aliases.
_ACTIVATE = ("Activate", "ItemActivate")
_SECONDARY = ("SecondaryActivate", "ItemSecondaryActivate")
_SCROLL = ("Scroll", "ItemScroll")


class TrayApp:
    """One SNI item: owns the properties, answers the watcher's calls, fires the
    callbacks. Pure Python: the bus arrives through the `TrayBus` seam."""

    def __init__(
        self,
        ident,
        *,
        bus: TrayBus,
        on_activate: Callable[[], None] | None = None,
        on_secondary: Callable[[], None] | None = None,
        pid: int | None = None,
        instance: int = 0,
        pixmaps: tuple[Pixmap, ...] | None = None,
    ) -> None:
        self.ident = ident
        self.bus = bus
        self.name = item_bus_name(pid, instance)
        self.on_activate = on_activate or (lambda: None)
        self.on_secondary = on_secondary or self.on_activate
        self.pixmaps = tuple(pixmaps) if pixmaps is not None else draw_tray_icons()
        self.title = ident.display_name
        self.status = "Active"
        self.tooltip_title = ident.display_name
        self.tooltip_text = "starting…"

    # --- properties ---------------------------------------------------------------------
    def properties(self) -> dict[str, object]:
        """Plain values, for tests and for wrapping into variants."""
        return {
            "Category": CATEGORY,
            "Id": self.ident.app_id,
            "Title": self.title,
            "Status": self.status,
            "IconPixmap": [p.as_wire() for p in self.pixmaps],
            "ToolTip": (
                self.ident.app_id,
                [p.as_wire() for p in self.pixmaps],
                self.tooltip_title,
                self.tooltip_text,
            ),
            "ItemIsMenu": False,
        }

    @staticmethod
    def _variant(name: str, value: object) -> tuple[str, object]:
        if name == "IconPixmap":
            return ("a(iiay)", value)
        if name == "ToolTip":
            return ("(sa(iiay)ss)", value)
        if isinstance(value, bool):
            return ("b", value)
        return ("s", value)

    def _emit_changed(self, changed: dict[str, object]) -> None:
        self.bus.emit_props(
            ITEM_PATH,
            PROPERTIES_INTERFACE,
            "PropertiesChanged",
            {k: self._variant(k, v) for k, v in changed.items()},
        )

    def set_status(self, status: str) -> None:
        """`Active` or `Passive`; hosts dim a Passive icon."""
        if status != self.status:
            self.status = status
            self._emit_changed({"Status": status})

    def set_tooltip(self, title: str, text: str) -> None:
        self.tooltip_title, self.tooltip_text = title, text
        self._emit_changed({"ToolTip": self.properties()["ToolTip"]})

    # --- lifecycle ----------------------------------------------------------------------
    def start(self, *, attempts: int = 5, delay_s: float = 1.0) -> None:
        """Own the name, publish the properties, register with the watcher."""
        self.bus.open()
        if not self.bus.request_name(self.name):
            raise TrayError(f"could not own {self.name}")
        self._emit_changed(self.properties())
        self._register(attempts=attempts, delay_s=delay_s)

    def _register(self, *, attempts: int, delay_s: float) -> None:
        last: Exception | None = None
        for attempt in range(1, max(1, attempts) + 1):
            try:
                self.bus.call(
                    WATCHER_SERVICE,
                    WATCHER_PATH,
                    WATCHER_INTERFACE,
                    "RegisterStatusNotifierItem",
                    "s",
                    (self.name,),
                )
                log.info("tray item registered with %s", WATCHER_SERVICE)
                return
            except Exception as ex:  # the watcher may not be up yet (login races)
                last = ex
                log.warning(
                    "watcher registration attempt %d failed: %s", attempt, type(ex).__name__
                )
                if attempt < attempts:
                    time.sleep(delay_s)
        raise TrayError(f"no StatusNotifierWatcher responded: {last}")

    # --- incoming calls -------------------------------------------------------------------
    def handle_call(self, msg: Incoming) -> Reply | None:
        """Answer one incoming method call; None means no reply (a signal)."""
        if msg.interface == PROPERTIES_INTERFACE:
            if msg.member == "Get":
                iface, prop = (*msg.args, "", "")[:2]
                value = self.properties().get(prop) if iface == ITEM_INTERFACE else None
                return ("v", (self._variant(prop, value),) if value is not None else (("s", ""),))
            if msg.member == "GetAll":
                props = self.properties()
                return ("a{sv}", {k: self._variant(k, v) for k, v in props.items()})
            return ("", ())
        if msg.interface == ITEM_INTERFACE:
            if msg.member in _ACTIVATE:
                self.on_activate()
                return ("", ())
            if msg.member in _SECONDARY:
                self.on_secondary()
                return ("", ())
            if msg.member in _SCROLL or msg.member == "ContextMenu":
                return ("", ())  # no menu exported: nothing to show or scroll
        if msg.interface == PEER_INTERFACE and msg.member == "Ping":
            return ("", ())
        if msg.interface == INTROSPECT_INTERFACE and msg.member == "Introspect":
            return ("s", (INTROSPECTION_XML,))
        return ("", ())

    def run(self, stop: threading.Event) -> None:
        """Serve calls until `stop` is set."""
        self.bus.run(stop, self.handle_call)

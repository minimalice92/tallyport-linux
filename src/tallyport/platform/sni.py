# SPDX-License-Identifier: Apache-2.0
"""Linux tray presence: a StatusNotifierItem (SNI) over the session bus.

The Windows tray is a wx app (lane E); Linux has no wx wheels, so the tray here
is a pure-Python SNI item (jeepney over the session bus) that opens the web
dashboard on click. The item owns `org.kde.StatusNotifierItem-<pid>-<instance>`,
exports the spec's properties at `/StatusNotifierItem` (the interface KDE's own
KStatusNotifierItem uses) and registers with `org.kde.StatusNotifierWatcher`.
Right-clicking the icon shows a com.canonical.dbusmenu context menu (Open
Dashboard, Quit) exported at `/StatusNotifierItem/menu`.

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
from typing import Any, Final, Protocol, cast, runtime_checkable

from tallyport.branding import Identity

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

# The context menu: one com.canonical.dbusmenu object, pointed at by the item's
# Menu property. The menu is static, so the revision never changes after start.
MENU_INTERFACE: Final = "com.canonical.dbusmenu"
MENU_PATH: Final = "/StatusNotifierItem/menu"
MENU_REVISION: Final = 1
MENU_ROOT_ID: Final = 0  # the hosts convention: the root item is 0
_MENU_OPEN_ID: Final = 1
_MENU_SEP_ID: Final = 2
_MENU_QUIT_ID: Final = 3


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


def _render(size: int, accent: tuple[int, int, int, int] = _ACCENT) -> Pixmap:
    """Draw one icon: a rounded dark badge with three tally bars in `accent`."""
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
                            color = accent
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


def draw_tray_icons(accent: tuple[int, int, int, int] = _ACCENT) -> tuple[Pixmap, ...]:
    """The tray icon set, in the sizes hosts pick from."""
    return tuple(_render(size, accent) for size in _TRAY_SIZES)


# The four tray states, the same keys as the Windows wx tray (ui/traystate.py):
# the dashboard is up (ok) or it stopped (error), the worker holds the sync lock
# (syncing), or a connection needs attention (warning).
STATE_ACCENTS: Final = {
    "ok": _ACCENT,
    "syncing": (0x21, 0x96, 0xF3, 0xFF),  # blue, the Windows syncing state's family
    "warning": (0xFF, 0xB3, 0x00, 0xFF),  # amber, the Windows warning state's family
    "error": (0xF4, 0x43, 0x36, 0xFF),  # red, the Windows error state's family
}


def render_state(state: str) -> tuple[Pixmap, ...]:
    """The icon set for one state; an unknown state falls back to ok."""
    return draw_tray_icons(STATE_ACCENTS.get(state, STATE_ACCENTS["ok"]))


# --- the bus seam ------------------------------------------------------------------------


@dataclass(frozen=True)
class Incoming:
    """One incoming D-Bus message, parsed into plain values (no jeepney types)."""

    sender: str
    path: str
    interface: str
    member: str
    args: tuple[object, ...]


Reply = tuple[str, Any]  # (signature, payload); None means "no reply"
Dispatch = Callable[[Incoming], "Reply | None"]


# jeepney's Variant parses only the first type of a variant's signature, so a
# struct-valued variant (ToolTip: sa(iiay)ss) cannot go through it. These build
# the body bytes directly; `serial` stays the connection's (see _wire_message).


def _value_type(sig: str) -> Any:
    """The D-Bus type for one variant's signature, struct signatures included."""
    from jeepney.low_level import parse_signature

    toks = list(sig)
    first = parse_signature(toks)
    if not toks:
        return first
    return parse_signature(list(f"({sig})"))


def _variant_bytes(
    variant: tuple[str, object], pos: int, endianness: object, fds: object = None
) -> bytes:
    from jeepney.low_level import simple_types

    sig, value = variant
    sig_buf = simple_types["g"].serialise(sig, pos, endianness, fds=fds)
    return bytes(
        sig_buf + _value_type(sig).serialise(value, pos + len(sig_buf), endianness, fds=fds)
    )


def _props_bytes(
    values: dict[str, tuple[str, object]], pos: int, endianness: object, fds: object = None
) -> bytes:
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
    return bytes(
        b"\0" * pad1
        + simple_types["u"].serialise(len(data), pos + pad1, endianness, fds=fds)
        + b"\0" * pad2
        + bytes(data)
    )


def _signal_props_bytes(
    payload: tuple[str, dict[str, tuple[str, object]], list[str]],
    pos: int,
    endianness: object,
    fds: object = None,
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
    return bytes(iface_buf + vals_buf + inv_buf)


# The dbusmenu wire formats: a GetLayout reply is (uia{sv}av) — an array of
# variants whose values are node structs — and GetGroupProperties returns
# a(ia{sv}). jeepney's Variant cannot serialise struct-valued variants, so the
# menu bytes are built here, the same way the ToolTip variant is. The spec
# aligns every struct and dict entry to 8, whatever their contents align to.

MENU_NODE_SIG: Final = "(ia{sv}av)"
MenuProps = dict[str, object]
MenuNode = tuple[int, MenuProps, list["MenuNode"]]


def _menu_props(props: MenuProps) -> dict[str, tuple[str, object]]:
    """Plain property values to (signature, value) pairs; bool before int."""
    out: dict[str, tuple[str, object]] = {}
    for name, value in props.items():
        if isinstance(value, bool):
            out[name] = ("b", value)
        elif isinstance(value, int):
            out[name] = ("i", value)
        else:
            out[name] = ("s", str(value))
    return out


def _variants_bytes(
    variants: list[MenuNode], pos: int, endianness: object, fds: object = None
) -> bytes:
    """An av of menu nodes: each element is a variant wrapping a node struct.

    Elements are serialised at their absolute positions: the array data start
    may be only 4-aligned, and each node struct must land on an 8-boundary.
    """
    from jeepney.low_level import padding, simple_types

    pad = padding(pos, 4)
    data = bytearray()
    cur = pos + pad + 4
    for node in variants:
        sig_buf = simple_types["g"].serialise(MENU_NODE_SIG, cur, endianness, fds=fds)
        node_buf = _node_bytes(node, cur + len(sig_buf), endianness, fds=fds)
        data += sig_buf + node_buf
        cur += len(sig_buf) + len(node_buf)
    return bytes(
        b"\0" * pad
        + simple_types["u"].serialise(len(data), pos + pad, endianness, fds=fds)
        + bytes(data)
    )


def _node_bytes(node: MenuNode, pos: int, endianness: object, fds: object = None) -> bytes:
    """One menu node: (id, plain properties, child nodes); structs align to 8."""
    from jeepney.low_level import padding, simple_types

    node_id, props, children = node
    pad = padding(pos, 8)
    cur = pos + pad
    id_buf = simple_types["i"].serialise(node_id, cur, endianness, fds=fds)
    cur += len(id_buf)
    props_buf = _props_bytes(_menu_props(props), cur, endianness, fds=fds)
    cur += len(props_buf)
    return bytes(
        b"\0" * pad + id_buf + props_buf + _variants_bytes(children, cur, endianness, fds=fds)
    )


def _layout_bytes(
    layout: tuple[int, MenuNode], pos: int, endianness: object, fds: object = None
) -> bytes:
    """A GetLayout reply body: revision then the root node, for u(ia{sv}av)."""
    from jeepney.low_level import padding, simple_types

    revision, root = layout
    pad = padding(pos, 8)  # the outer struct aligns to 8
    rev_buf = simple_types["u"].serialise(revision, pos + pad, endianness, fds=fds)
    return bytes(
        b"\0" * pad + rev_buf + _node_bytes(root, pos + pad + len(rev_buf), endianness, fds=fds)
    )


def _group_props_bytes(
    entries: list[tuple[int, MenuProps]], pos: int, endianness: object, fds: object = None
) -> bytes:
    """A GetGroupProperties reply body: one (id, plain properties) struct per item.

    The spec's array length excludes the padding after the length prefix (and
    any after the last element), so only between-entry padding is counted.
    """
    from jeepney.low_level import padding, simple_types

    pad = padding(pos, 4)
    stream = bytearray()  # everything the parser reads after the length prefix
    counted = bytearray()  # what the length counts: elements plus between-entry padding
    cur = pos + pad + 4
    for index, (item_id, props) in enumerate(entries):
        epad = padding(cur, 8)  # each entry is a struct: align to 8
        stream += b"\0" * epad
        if index:
            counted += b"\0" * epad
        id_buf = simple_types["i"].serialise(item_id, cur + epad, endianness, fds=fds)
        props_buf = _props_bytes(_menu_props(props), cur + epad + len(id_buf), endianness, fds=fds)
        stream += id_buf + props_buf
        counted += id_buf + props_buf
        cur += epad + len(id_buf) + len(props_buf)
    return bytes(
        b"\0" * pad
        + simple_types["u"].serialise(len(counted), pos + pad, endianness, fds=fds)
        + bytes(stream)
    )


def _wire_message(
    msg_type: int,
    signature: str,
    payload: Any,
    reply_to: Any = None,
    *,
    path: str | None = None,
    interface: str | None = None,
    member: str | None = None,
) -> Any:
    """A Message whose variant body serialises correctly (jeepney's Variant can't).

    `signature` is "v" (payload: one variant), "a{sv}" (payload: a dict of
    variants), "(uia{sv}av)" (a GetLayout reply), "a(ia{sv})" (a
    GetGroupProperties reply) or "sa{sv}as" (PropertiesChanged); everything
    else goes through the normal jeepney builders.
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

    class Wire(Message):  # type: ignore[misc]  # jeepney is untyped: Message is Any
        def serialise(self, serial: object = None, fds: object = None) -> bytes:
            endian = self.header.endianness
            if signature == "v":
                body_buf = _variant_bytes(payload, 0, endian, fds=fds)
            elif signature == "a{sv}":
                body_buf = _props_bytes(payload, 0, endian, fds=fds)
            elif signature == "u(ia{sv}av)":
                body_buf = _layout_bytes(payload, 0, endian, fds=fds)
            elif signature == "a(ia{sv})":
                body_buf = _group_props_bytes(payload, 0, endian, fds=fds)
            else:
                body_buf = _signal_props_bytes(payload, 0, endian, fds=fds)
            self.header.body_length = len(body_buf)
            header_buf = self.header.serialise(serial=serial)
            return bytes(header_buf + b"\0" * padding(len(header_buf), 8) + body_buf)

    return Wire(header, payload)


@runtime_checkable
class TrayBus(Protocol):
    """The session-bus operations the tray needs; tests swap in a fake."""

    def open(self) -> None: ...
    def request_name(self, name: str) -> bool: ...
    def call(
        self,
        dest: str,
        path: str,
        interface: str,
        member: str,
        signature: str,
        body: tuple[object, ...],
    ) -> tuple[object, ...]: ...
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
        self._conn: Any = None
        self._proxy: Any = None

    def open(self) -> None:
        from jeepney.bus_messages import message_bus
        from jeepney.io.blocking import Proxy, open_dbus_connection

        self._conn = open_dbus_connection(bus=self._bus)
        self._proxy = Proxy(message_bus, self._conn, timeout=self._timeout)
        self._unique = self._conn.unique_name  # open_dbus_connection already said Hello

    def request_name(self, name: str) -> bool:
        return bool(self._proxy.RequestName(name, 0)[0] == 1)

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

        msg = new_method_call(
            DBusAddress(path, bus_name=dest, interface=interface), member, signature, body
        )
        return tuple(unwrap_msg(self._conn.send_and_get_reply(msg, timeout=self._timeout)))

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
            path = fields.get(HeaderFields.path, "")
            if path not in (ITEM_PATH, MENU_PATH):
                continue
            try:
                args = unwrap_msg(msg) if msg.body else ()
                incoming = Incoming(
                    sender=fields.get(HeaderFields.sender, "") or "",
                    path=path,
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
                    elif sig in ("a{sv}", "u(ia{sv}av)", "a(ia{sv})"):
                        self._conn.send(
                            _wire_message(MessageType.method_return, sig, body, reply_to=msg)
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
    <property name="Menu" type="o" access="read"/>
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
  <node name="menu"/>
</node>
"""

MENU_INTROSPECTION_XML: Final = f"""<!DOCTYPE node PUBLIC
 "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="{MENU_INTERFACE}">
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needs_update" type="b" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="event_id" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(iva{{sv}}u)" direction="in"/>
    </method>
    <method name="GetLayout">
      <arg name="parent_id" type="i" direction="in"/>
      <arg name="recursion_depth" type="i" direction="in"/>
      <arg name="property_names" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{{sv}}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="property_names" type="as" direction="in"/>
      <arg name="properties" type="a(ia{{sv}})" direction="out"/>
    </method>
    <method name="Open">
      <arg name="id" type="i" direction="in"/>
      <arg name="recursive" type="b" direction="in"/>
    </method>
    <method name="Close">
      <arg name="id" type="i" direction="in"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="id" type="i"/>
      <arg name="properties_changed" type="a{{sv}}"/>
      <arg name="properties_invalidated" type="as"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg name="hint" type="s"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg name="id" type="i"/>
      <arg name="timestamp" type="u"/>
    </signal>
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
        ident: Identity,
        *,
        bus: TrayBus,
        on_activate: Callable[[], None] | None = None,
        on_secondary: Callable[[], None] | None = None,
        on_quit: Callable[[], None] | None = None,
        pid: int | None = None,
        instance: int = 0,
        pixmaps: tuple[Pixmap, ...] | None = None,
    ) -> None:
        self.ident = ident
        self.bus = bus
        self.name = item_bus_name(pid, instance)
        self.on_activate = on_activate or (lambda: None)
        self.on_secondary = on_secondary or self.on_activate
        self.on_quit = on_quit or (lambda: None)
        self.pixmaps = tuple(pixmaps) if pixmaps is not None else draw_tray_icons()
        self.title = ident.display_name
        self.status = "Active"
        self.state = "ok"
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
            "Menu": MENU_PATH,
            "ItemIsMenu": False,
        }

    @staticmethod
    def _variant(name: str, value: object) -> tuple[str, object]:
        if name == "IconPixmap":
            return ("a(iiay)", value)
        if name == "ToolTip":
            return ("(sa(iiay)ss)", value)
        if name == "Menu":
            return ("o", value)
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

    def set_state(self, state: str) -> None:
        """Recolour the icon for a tray state (`ok`, `syncing`, `warning` or
        `error`) and republish it."""
        if state == self.state:
            return
        self.state = state
        self.pixmaps = render_state(state)
        self._emit_changed(
            {
                "IconPixmap": [p.as_wire() for p in self.pixmaps],
                "ToolTip": self.properties()["ToolTip"],
            }
        )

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

    # --- the context menu -------------------------------------------------------------------
    def menu_layout(self) -> tuple[int, MenuNode]:
        """The menu as (revision, root node): Open dashboard, a separator, Quit."""
        children: list[MenuNode] = [
            (_MENU_OPEN_ID, {"label": "Open Dashboard"}, []),
            (_MENU_SEP_ID, {"type": "separator"}, []),
            (_MENU_QUIT_ID, {"label": "Quit"}, []),
        ]
        root: MenuNode = (MENU_ROOT_ID, {"children-display": "submenu"}, children)
        return (MENU_REVISION, root)

    def _menu_clicked(self, item_id: int) -> None:
        if item_id == _MENU_OPEN_ID:
            self.on_activate()
        elif item_id == _MENU_QUIT_ID:
            self.on_quit()

    def _handle_menu_call(self, msg: Incoming) -> Reply | None:
        """Answer one com.canonical.dbusmenu call; the menu never changes while open."""
        if msg.member == "AboutToShow":
            return ("b", (False,))
        if msg.member == "GetLayout":
            return ("u(ia{sv}av)", self.menu_layout())
        if msg.member == "GetGroupProperties":
            ids = cast("list[object]", msg.args[0] if msg.args else ())
            return ("a(ia{sv})", [(item_id, {"children-display": "submenu"}) for item_id in ids])
        if msg.member == "Event":
            item_id, event_id = (*msg.args, 0, "")[:2]
            if event_id == "clicked":
                self._menu_clicked(cast(int, item_id))
            return ("", ())
        if msg.member == "EventGroup":
            events = cast("list[tuple[object, ...]]", msg.args[0] if msg.args else ())
            for event in events:
                item_id, event_id = event[0], event[1]
                if event_id == "clicked":
                    self._menu_clicked(cast(int, item_id))
            return ("", ())
        return ("", ())  # Open/Close: there are no submenus to open or close

    # --- incoming calls -------------------------------------------------------------------
    def handle_call(self, msg: Incoming) -> Reply | None:
        """Answer one incoming method call; None means no reply (a signal)."""
        if msg.path == MENU_PATH and msg.interface == MENU_INTERFACE:
            return self._handle_menu_call(msg)
        if msg.interface == PROPERTIES_INTERFACE:
            if msg.member == "Get":
                iface, prop = (*msg.args, "", "")[:2]
                prop_name = cast(str, prop)
                value = self.properties().get(prop_name) if iface == ITEM_INTERFACE else None
                return (
                    "v",
                    (self._variant(prop_name, value),) if value is not None else (("s", ""),),
                )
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
                return ("", ())  # the host shows the Menu object; nothing to answer
        if msg.interface == PEER_INTERFACE and msg.member == "Ping":
            return ("", ())
        if msg.interface == INTROSPECT_INTERFACE and msg.member == "Introspect":
            xml = MENU_INTROSPECTION_XML if msg.path == MENU_PATH else INTROSPECTION_XML
            return ("s", (xml,))
        return ("", ())

    def run(self, stop: threading.Event) -> None:
        """Serve calls until `stop` is set."""
        self.bus.run(stop, self.handle_call)

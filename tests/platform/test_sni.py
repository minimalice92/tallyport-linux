# SPDX-License-Identifier: Apache-2.0
"""The Linux tray presence: TrayApp logic with a fake bus, icons drawn in code.

Nothing here touches a real session bus: the `TrayBus` seam is swapped for a
recording fake, so registration, properties, activation and the emitted
PropertiesChanged signals are all checked offline (rule 14).
"""

from __future__ import annotations

import threading
from collections import deque

import pytest

from tallyport import branding
from tallyport.platform import sni

IDENT = branding.Identity(app_id="acme", display_name="Acme")


class FakeBus:
    """Records every bus operation; serves queued incoming calls when run."""

    def __init__(self, *, name_ok: bool = True, fail_calls: int = 0) -> None:
        self.opened = False
        self.closed = False
        self.names: list[str] = []
        self.calls: list[tuple] = []
        self.emits: list[tuple] = []
        self.incoming: deque[sni.Incoming] = deque()
        self._name_ok = name_ok
        self._fail_calls = fail_calls

    def open(self) -> None:
        self.opened = True

    def request_name(self, name: str) -> bool:
        self.names.append(name)
        return self._name_ok

    def call(self, dest, path, interface, member, signature, body):
        self.calls.append((dest, path, interface, member, signature, body))
        if len(self.calls) <= self._fail_calls:
            raise RuntimeError("watcher down")
        return ()

    def emit_props(self, path, interface, member, values) -> None:
        self.emits.append((path, interface, member, values))

    def run(self, stop: threading.Event, dispatch) -> None:
        while not stop.is_set():
            batch = list(self.incoming)
            self.incoming.clear()
            for msg in batch:
                dispatch(msg)
            if not batch:
                stop.wait(0.01)

    def close(self) -> None:
        self.closed = True


def _call(member: str, interface: str = sni.ITEM_INTERFACE, args: tuple = (10, 10)) -> sni.Incoming:
    return sni.Incoming(
        sender=":1.42", path=sni.ITEM_PATH, interface=interface, member=member, args=args
    )


def _menu_call(member: str, args: tuple = ()) -> sni.Incoming:
    return sni.Incoming(
        sender=":1.42", path=sni.MENU_PATH, interface=sni.MENU_INTERFACE, member=member, args=args
    )


def test_the_jeepney_bus_implements_the_seam() -> None:
    assert isinstance(FakeBus(), sni.TrayBus)
    for method in ("open", "request_name", "call", "emit_props", "run", "close"):
        assert callable(getattr(sni.JeepneyBus, method))


def test_start_owns_the_name_publishes_and_registers() -> None:
    bus = FakeBus()
    app = sni.TrayApp(IDENT, bus=bus)
    app.start()
    assert bus.opened and bus.names == [app.name]
    assert app.name.startswith("org.kde.StatusNotifierItem-")
    path, interface, member, values = bus.emits[0]
    assert (path, interface, member) == (
        sni.ITEM_PATH,
        sni.PROPERTIES_INTERFACE,
        "PropertiesChanged",
    )
    assert set(values) == set(app.properties())
    assert values["Title"] == ("s", "Acme")
    assert bus.calls == [
        (
            sni.WATCHER_SERVICE,
            sni.WATCHER_PATH,
            sni.WATCHER_INTERFACE,
            "RegisterStatusNotifierItem",
            "s",
            (app.name,),
        )
    ]


def test_start_retries_the_watcher_then_gives_up() -> None:
    bus = FakeBus(fail_calls=2)
    sni.TrayApp(IDENT, bus=bus).start(attempts=3, delay_s=0)
    assert len(bus.calls) == 3  # two failures, then the registration lands

    bus = FakeBus(fail_calls=3)
    try:
        sni.TrayApp(IDENT, bus=bus).start(attempts=2, delay_s=0)
    except sni.TrayError:
        pass
    else:
        raise AssertionError("expected TrayError when the watcher never answers")


def test_start_raises_when_the_name_is_taken() -> None:
    bus = FakeBus(name_ok=False)
    try:
        sni.TrayApp(IDENT, bus=bus).start()
    except sni.TrayError:
        pass
    else:
        raise AssertionError("expected TrayError when the name is taken")
    assert bus.calls == []


def test_properties_match_the_spec() -> None:
    app = sni.TrayApp(IDENT, bus=FakeBus())
    props = app.properties()
    assert props["Category"] == "ApplicationStatus"
    assert props["Id"] == "acme"
    assert props["Title"] == "Acme"
    assert props["Status"] == "Active"
    assert props["Menu"] == sni.MENU_PATH
    assert props["ItemIsMenu"] is False
    pixmaps = props["IconPixmap"]
    assert [p[0] for p in pixmaps] == [22, 32]
    assert all(len(p[2]) == p[0] * p[1] * 4 for p in pixmaps)
    tooltip = props["ToolTip"]
    assert tooltip[0] == "acme" and tooltip[2] == "Acme"


def test_activate_fires_the_callback() -> None:
    fired: list[str] = []
    stop = threading.Event()
    bus = FakeBus()
    app = sni.TrayApp(
        IDENT,
        bus=bus,
        on_activate=lambda: (fired.append("activate"), stop.set()),
        on_secondary=lambda: fired.append("secondary"),
    )
    bus.incoming.append(_call("Activate"))
    bus.incoming.append(_call("SecondaryActivate"))
    app.run(stop)
    assert fired == ["activate", "secondary"]


def test_menu_property_is_an_object_path_variant() -> None:
    app = sni.TrayApp(IDENT, bus=FakeBus())
    reply = app.handle_call(_call("GetAll", sni.PROPERTIES_INTERFACE, (sni.ITEM_INTERFACE,)))
    assert reply[1]["Menu"] == ("o", sni.MENU_PATH)
    reply = app.handle_call(_call("Get", sni.PROPERTIES_INTERFACE, (sni.ITEM_INTERFACE, "Menu")))
    assert reply == ("v", (("o", sni.MENU_PATH),))


def test_menu_layout_lists_dashboard_separator_quit() -> None:
    revision, root = sni.TrayApp(IDENT, bus=FakeBus()).menu_layout()
    assert revision == sni.MENU_REVISION
    root_id, root_props, children = root
    assert root_id == sni.MENU_ROOT_ID
    assert root_props == {"children-display": "submenu"}
    assert [(c[0], c[1]) for c in children] == [
        (1, {"label": "Open Dashboard"}),
        (2, {"type": "separator"}),
        (3, {"label": "Quit"}),
    ]


def test_menu_calls_answer_the_host() -> None:
    app = sni.TrayApp(IDENT, bus=FakeBus())
    assert app.handle_call(_menu_call("AboutToShow", (1,))) == ("b", (False,))
    reply = app.handle_call(_menu_call("GetLayout", (0, -1, [])))
    assert reply == ("u(ia{sv}av)", app.menu_layout())
    reply = app.handle_call(_menu_call("GetGroupProperties", ([1], ["children-display"])))
    assert reply == ("a(ia{sv})", [(1, {"children-display": "submenu"})])
    assert app.handle_call(_menu_call("Open", (2, True))) == ("", ())
    assert app.handle_call(_menu_call("Close", (2,))) == ("", ())


def test_menu_events_fire_the_callbacks() -> None:
    fired: list[str] = []
    stop = threading.Event()
    bus = FakeBus()
    app = sni.TrayApp(
        IDENT,
        bus=bus,
        on_activate=lambda: (fired.append("open"), stop.set()),
        on_quit=lambda: fired.append("quit"),
    )
    bus.incoming.append(_menu_call("Event", (1, "clicked", None, 0)))
    bus.incoming.append(_menu_call("Event", (2, "clicked", None, 0)))  # separator: nothing
    bus.incoming.append(_menu_call("Event", (99, "clicked", None, 0)))  # unknown: ignored
    bus.incoming.append(_menu_call("EventGroup", ([(3, "clicked", None, 0)],)))
    app.run(stop)
    assert fired == ["open", "quit"]


def test_menu_non_click_events_do_nothing() -> None:
    fired: list[str] = []
    app = sni.TrayApp(
        IDENT,
        bus=FakeBus(),
        on_activate=lambda: fired.append("open"),
        on_quit=lambda: fired.append("quit"),
    )
    assert app.handle_call(_menu_call("Event", (2, "hovered", None, 0))) == ("", ())
    assert fired == []


def test_menu_introspection_describes_dbusmenu() -> None:
    app = sni.TrayApp(IDENT, bus=FakeBus())
    menu_introspect = sni.Incoming(
        sender=":1.42",
        path=sni.MENU_PATH,
        interface=sni.INTROSPECT_INTERFACE,
        member="Introspect",
        args=(),
    )
    menu_xml = app.handle_call(menu_introspect)[1][0]
    assert sni.MENU_INTERFACE in menu_xml and "GetLayout" in menu_xml
    item_introspect = sni.Incoming(
        sender=":1.42",
        path=sni.ITEM_PATH,
        interface=sni.INTROSPECT_INTERFACE,
        member="Introspect",
        args=(),
    )
    item_xml = app.handle_call(item_introspect)[1][0]
    assert '<node name="menu"/>' in item_xml
    assert 'name="Menu" type="o"' in item_xml


def test_properties_get_and_get_all_replies() -> None:
    app = sni.TrayApp(IDENT, bus=FakeBus())
    reply = app.handle_call(_call("Get", sni.PROPERTIES_INTERFACE, (sni.ITEM_INTERFACE, "Title")))
    assert reply == ("v", (("s", "Acme"),))
    reply = app.handle_call(_call("Get", sni.PROPERTIES_INTERFACE, (sni.ITEM_INTERFACE, "Nope")))
    assert reply == ("v", (("s", ""),))
    reply = app.handle_call(_call("Get", sni.PROPERTIES_INTERFACE, ("other.Interface", "Title")))
    assert reply == ("v", (("s", ""),))
    reply = app.handle_call(_call("GetAll", sni.PROPERTIES_INTERFACE, (sni.ITEM_INTERFACE,)))
    assert reply is not None and reply[0] == "a{sv}"
    values = reply[1]
    assert values["Title"] == ("s", "Acme")
    assert values["ItemIsMenu"] == ("b", False)
    assert values["IconPixmap"][0] == "a(iiay)"


def test_set_status_and_tooltip_emit_properties_changed() -> None:
    bus = FakeBus()
    app = sni.TrayApp(IDENT, bus=bus)
    app.set_status("Passive")
    _path, interface, member, values = bus.emits[-1]
    assert (interface, member) == (sni.PROPERTIES_INTERFACE, "PropertiesChanged")
    assert values == {"Status": ("s", "Passive")}
    app.set_tooltip("Acme", "Dashboard: http://127.0.0.1:1/")
    values = bus.emits[-1][3]
    tooltip = values["ToolTip"]
    assert tooltip[0] == "(sa(iiay)ss)"
    assert tooltip[1][2] == "Acme"  # title
    assert tooltip[1][3] == "Dashboard: http://127.0.0.1:1/"  # text


def test_icons_are_argb32_network_order_with_clear_corners() -> None:
    pixmaps = sni.draw_tray_icons()
    assert [(p.width, p.height) for p in pixmaps] == [(22, 22), (32, 32)]
    icon = pixmaps[0]
    assert len(icon.data) == 22 * 22 * 4
    assert icon.data[0:4] == b"\x00\x00\x00\x00"  # corner: transparent
    bar = icon.data[(18 * 22 + 7) * 4 : (18 * 22 + 7) * 4 + 4]
    assert bar == bytes([255, 0x2D, 0xD4, 0xBF])  # A, R, G, B: a teal tally bar
    middle = icon.data[(11 * 22 + 11) * 4 : (11 * 22 + 11) * 4 + 4]
    assert middle == bytes([255, 0x17, 0x1A, 0x20])  # the badge behind the bars


def test_props_bytes_match_jeepney_for_simple_variants() -> None:
    """The hand-rolled a{sv} encoder is byte-identical to jeepney's for variants
    it can serialise — so only the struct-valued ToolTip needs it."""
    pytest.importorskip("jeepney")
    from jeepney import new_method_call, new_method_return
    from jeepney.low_level import Endianness, padding
    from jeepney.wrappers import DBusAddress

    values = {"Title": ("s", IDENT.display_name), "ItemIsMenu": ("b", False)}
    mine = sni._props_bytes(values, 0, Endianness.little)
    msg = new_method_call(
        DBusAddress("/x", bus_name="org.example.a", interface="org.freedesktop.DBus.Properties"),
        "GetAll",
        "s",
        ("x",),
    )
    msg.header.serial = 1
    reply = new_method_return(msg, "a{sv}", (values,))
    reply.header.serial = 2
    full = reply.serialise(serial=2)
    header_len = len(reply.header.serialise(serial=2))
    assert mine == full[header_len + padding(header_len, 8) :]


def test_tooltip_variant_encodes_and_decodes_through_jeepney() -> None:
    """The struct-valued ToolTip variant survives a serialise/parse round trip."""
    pytest.importorskip("jeepney")
    from jeepney.low_level import Endianness, parse_signature, simple_types

    tooltip = ("acme", [(22, 22, bytes(range(4)))], "Acme", "desc")
    blob = sni._variant_bytes(("(sa(iiay)ss)", tooltip), 0, Endianness.little)
    sig, pos = simple_types["g"].parse_data(blob, 0, Endianness.little)
    value, end = parse_signature(list("((sa(iiay)ss))")).parse_data(blob, pos, Endianness.little)
    assert sig == "(sa(iiay)ss)"
    assert value == (tooltip,)
    assert end == len(blob)


def test_menu_layout_bytes_round_trip_through_jeepney() -> None:
    """The u(ia{sv}av) layout parses back through jeepney's own parser."""
    pytest.importorskip("jeepney")
    from jeepney.low_level import Endianness, parse_signature

    layout = sni.TrayApp(IDENT, bus=FakeBus()).menu_layout()
    blob = sni._layout_bytes(layout, 0, Endianness.little)
    revision = int.from_bytes(blob[0:4], "little")  # the leading UINT32
    root, end = parse_signature(list("(ia{sv}av)")).parse_data(blob, 8, Endianness.little)
    assert revision == sni.MENU_REVISION
    assert root[0] == sni.MENU_ROOT_ID
    assert root[1]["children-display"] == ("s", "submenu")
    items = {child[1][0]: child[1][1] for child in root[2]}
    assert items[1]["label"] == ("s", "Open Dashboard")
    assert items[2]["type"] == ("s", "separator")
    assert items[3]["label"] == ("s", "Quit")
    assert end == len(blob)


def test_group_props_bytes_parse_through_jeepney() -> None:
    """The a(ia{sv}) GetGroupProperties reply parses back, too."""
    pytest.importorskip("jeepney")
    from jeepney.low_level import Endianness, parse_signature

    entries = [(1, {"children-display": "submenu"}), (2, {"label": "Open Dashboard"})]
    blob = sni._group_props_bytes(entries, 0, Endianness.little)
    parsed, end = parse_signature(list("a(ia{sv})")).parse_data(blob, 0, Endianness.little)
    assert parsed == [
        (1, {"children-display": ("s", "submenu")}),
        (2, {"label": ("s", "Open Dashboard")}),
    ]
    assert end == len(blob)


def test_set_state_recolours_and_republishes() -> None:
    bus = FakeBus()
    app = sni.TrayApp(IDENT, bus=bus)
    app.set_state("ok")  # the default state: nothing to emit
    assert not bus.emits
    app.set_state("error")
    _path, interface, member, values = bus.emits[-1]
    assert (interface, member) == (sni.PROPERTIES_INTERFACE, "PropertiesChanged")
    assert set(values) == {"IconPixmap", "ToolTip"}
    assert values["IconPixmap"][0] == "a(iiay)"
    bar = app.pixmaps[0].data[(18 * 22 + 7) * 4 : (18 * 22 + 7) * 4 + 4]
    assert bar == bytes([255, 0xF4, 0x43, 0x36])  # the red error bar
    app.set_state("ok")
    bar = app.pixmaps[0].data[(18 * 22 + 7) * 4 : (18 * 22 + 7) * 4 + 4]
    assert bar == bytes([255, 0x2D, 0xD4, 0xBF])  # back to the teal default


def test_render_state_falls_back_to_ok_for_unknown() -> None:
    assert sni.render_state("nope")[0].data == sni.draw_tray_icons()[0].data


def test_the_four_states_have_four_distinct_bars() -> None:
    """ok, syncing, warning and error each carry their own colour (the wx tray's
    four states), and the two new ones are the Windows families: blue, amber."""
    bars = {}
    for state in ("ok", "syncing", "warning", "error"):
        pixmap = sni.render_state(state)[0]
        bars[state] = pixmap.data[(18 * 22 + 7) * 4 : (18 * 22 + 7) * 4 + 4]
    assert len(set(bars.values())) == 4
    assert bars["syncing"] == bytes([255, 0x21, 0x96, 0xF3])  # blue
    assert bars["warning"] == bytes([255, 0xFF, 0xB3, 0x00])  # amber

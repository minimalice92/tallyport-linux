# SPDX-License-Identifier: Apache-2.0
"""The localhost dashboard: guarded summary data over the same views, a
loopback-only HTTP surface, and nothing writable."""

from __future__ import annotations

import http.client
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from tallyport.branding import identity
from tallyport.mcp import dashboard
from tallyport.mcp.http import HttpHost
from tallyport.mcp.server import build_server, reader_opener
from tallyport.testing.fakes import MemorySecretStore

from .conftest import fixture_store, set_settings


def _summary(path: Path, store: MemorySecretStore) -> dict[str, Any]:
    return dashboard.summary(reader_opener(store, path=path), ident=identity())


def test_summary_shape(master_db: Path) -> None:
    d = _summary(master_db, fixture_store())
    assert d["app"]["name"] and d["app"]["version"]
    assert d["overall_health"] in ("ok", "needs_action", "error")
    assert d["accounts"]
    assert all("nickname" in a and "group" in a and "balance" in a for a in d["accounts"])
    assert isinstance(d["recent"], list)
    assert d["connections"]
    assert all(c.get("connection_id") for c in d["connections"])  # the window re-logins through it


def test_hidden_groups_stay_hidden(tmp_path: Path, master_db: Path) -> None:
    path = tmp_path / "db.sqlcipher"
    shutil.copyfile(master_db, path)
    set_settings(path, {"ai.enabled": True, "ai.hidden_groups": ["Family"]})
    d = _summary(path, fixture_store())
    groups = {a["group"] for a in d["accounts"]}
    assert "Family" not in groups
    assert "Personal" in groups


def test_unreadable_data_becomes_dashboard_error(tmp_path: Path) -> None:
    opener = reader_opener(MemorySecretStore(), path=tmp_path / "missing.sqlcipher")
    with pytest.raises(dashboard.DashboardError):
        dashboard.summary(opener, ident=identity())


def _get(port: int, path: str) -> tuple[int, str, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
    r = conn.getresponse()
    body = r.read()
    conn.close()
    return r.status, r.getheader("Content-Type") or "", body


def _host(master_db: Path, store: MemorySecretStore, **kw: Any) -> HttpHost:
    server = build_server(reader_opener(store, path=master_db), ident=identity())
    host = HttpHost(
        server,
        store,
        port=0,
        ident=identity(),
        summary=lambda: _summary(master_db, store),
        **kw,
    )
    host.start()
    return host


def test_dashboard_routes(master_db: Path) -> None:
    host = _host(master_db, fixture_store())
    try:
        status, ctype, body = _get(host.port, "/")
        assert status == 200 and "text/html" in ctype and b"<html" in body.lower()
        status, ctype, body = _get(host.port, "/api/summary")
        assert status == 200 and "application/json" in ctype
        assert json.loads(body)["accounts"]
    finally:
        host.stop()


def test_dashboard_is_off_when_other_devices_are_allowed(master_db: Path) -> None:
    host = _host(master_db, fixture_store(), allow_other_devices=True)
    try:
        assert _get(host.port, "/")[0] == 403
        assert _get(host.port, "/api/summary")[0] == 403
    finally:
        host.stop()


def test_unknown_get_paths_stay_not_found(master_db: Path) -> None:
    host = _host(master_db, fixture_store())
    try:
        assert _get(host.port, "/elsewhere")[0] == 404
    finally:
        host.stop()

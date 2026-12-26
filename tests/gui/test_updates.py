# SPDX-License-Identifier: Apache-2.0
"""The update check and its desktop notice, against a mocked transport and a fake
bus (never the network, never a real session bus)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import httpx
import pytest

from tallyport.branding import identity
from tallyport.contracts.settings import BY_KEY, Group
from tallyport.gui import updates
from tallyport.platform import notify as notify_mod
from tallyport.platform import sni as sni_mod
from tallyport.worker import update_check as uc

SHA = "ab" * 32


class DictSettings:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    def get(self, key: str) -> Any:
        return self.values.get(key, BY_KEY[key].default)

    def set(self, key: str, value: Any) -> None:
        self.values[key] = value

    def restore_defaults(self, group: Group | None = None) -> None:
        self.values.clear()

    def export(self) -> dict[str, Any]:
        return dict(self.values)

    def import_(self, values: dict[str, Any]) -> list[str]:
        return []


class FakeBus:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def call(self, *args: Any) -> tuple[str, Any]:
        self.calls.append(args)
        return ("s", "1")


def test_check_finds_a_newer_release_and_answers_it_from_cache_next_time() -> None:
    settings = DictSettings()

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "tag_name": "v9.9.9",
                "html_url": "https://github.com/o/r/releases/tag/v9.9.9",
                "published_at": "2026-12-01T10:00:00Z",
                "draft": False,
                "prerelease": False,
                "body": "## Changes",
                "assets": [],
            },
        )

    def factory() -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handler))

    found = updates.check(settings, client_factory=factory)
    assert found is not None and found.version == "9.9.9"
    cached = updates.check(settings)  # within the day: the cache, no request at all
    assert cached is not None and cached.version == "9.9.9"


def test_notify_sends_one_desktop_call(monkeypatch: pytest.MonkeyPatch) -> None:
    bus = FakeBus()
    monkeypatch.setattr(sni_mod, "JeepneyBus", lambda: bus)
    found = uc.ReleaseInfo(
        version="9.9.9",
        url="https://github.com/o/r/releases/tag/v9.9.9",
        published_at=dt.datetime(2026, 12, 1, 10, tzinfo=dt.UTC),
        installer_sha256=SHA,
        notes_markdown="",
    )
    updates.notify(identity(), found)
    assert len(bus.calls) == 1
    service, _path, interface, member, signature, args = bus.calls[0]
    assert service == notify_mod.NOTIFICATIONS_SERVICE
    assert (interface, member) == (notify_mod.NOTIFICATIONS_INTERFACE, "Notify")
    assert signature == notify_mod.NOTIFY_SIGNATURE
    assert "9.9.9" in args[3]  # the summary carries the version

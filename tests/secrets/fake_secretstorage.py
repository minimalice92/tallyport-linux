# SPDX-License-Identifier: Apache-2.0
"""Stand-ins for secretstorage's D-Bus API, behaving like the real calls (search_items
by attributes; create_item, set_secret and delete on items). Nothing here touches a
real Secret Service."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any


class FakeSecretError(Exception):
    """Mirrors a D-Bus or Secret Service error: carries a name like the real ones."""

    def __init__(self, name: str, message: str) -> None:
        super().__init__(message)
        self.name = name


class FakeItem:
    def __init__(
        self, collection: FakeCollection, key: tuple[str, str], label: str, secret: str
    ) -> None:
        self._collection = collection
        self._key = key
        self.label = label
        self.secret = secret

    def get_secret(self) -> bytes:  # the real service stores bytes
        if self._collection.fail_read is not None:
            raise self._collection.fail_read
        return self.secret.encode("utf-8") if isinstance(self.secret, str) else self.secret

    def set_secret(self, secret: bytes) -> None:
        if self._collection.fail_write is not None:
            raise self._collection.fail_write
        self.secret = secret.decode("utf-8")

    def delete(self) -> None:
        if self._collection.fail_delete is not None:
            raise self._collection.fail_delete
        del self._collection.items[self._key]


class FakeCollection:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], FakeItem] = {}  # (application, target) -> item
        self.fail_read: FakeSecretError | None = None
        self.fail_write: FakeSecretError | None = None
        self.fail_delete: FakeSecretError | None = None
        self.calls: list[tuple[str, str]] = []
        self.locked = False
        self.unlockable = True  # False: the user closes the wallet's password dialog

    def is_locked(self) -> bool:
        return self.locked

    def unlock(self) -> bool:
        self.calls.append(("unlock", ""))
        self.locked = self.locked and not self.unlockable
        return self.locked

    def search_items(self, attributes: dict[str, str]) -> Any:
        key = (attributes["application"], attributes["target"])
        self.calls.append(("search", key[1]))
        if self.locked:  # KDE Wallet: a closed wallet simply finds nothing
            return iter([])
        return iter([self.items[key]] if key in self.items else [])

    def create_item(self, label: str, attributes: dict[str, str], secret: bytes) -> FakeItem:
        if self.fail_write is not None:
            raise self.fail_write
        self.calls.append(("create", label))
        key = (attributes["application"], attributes["target"])
        item = FakeItem(self, key, label, secret.decode("utf-8"))
        self.items[key] = item
        return item


class FakeConnection:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeSecretService:
    """The stand-in the tests inject in place of the secretstorage module."""

    def __init__(self) -> None:
        self.collection = FakeCollection()
        self.connections: list[FakeConnection] = []
        self.missing = 0  # this many connections fail first: the service isn't up yet

    def _open(self) -> FakeConnection:
        self.connections.append(FakeConnection())
        return self.connections[-1]

    def _default(self, _connection: FakeConnection) -> FakeCollection:
        if self.missing:
            self.missing -= 1
            raise FakeSecretError("org.freedesktop.DBus.Error.ServiceUnknown", "not activatable")
        return self.collection

    def module(self) -> Any:
        service = self
        return SimpleNamespace(
            open_dbus_connection=service._open,
            get_default_collection=service._default,
            exceptions=SimpleNamespace(SecretStorageException=FakeSecretError),
        )

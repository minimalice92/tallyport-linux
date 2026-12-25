# SPDX-License-Identifier: Apache-2.0
"""Linux Secret Service store (contracts.platform.SecretStore), rule 14.

The only module that calls the org.freedesktop.secrets D-Bus API. It uses
`secretstorage`, which both KDE Wallet and GNOME Keyring implement, so targets are
exact and readable by any other Secret Service client.

- Items live in the default collection, labelled with the target name and tagged
  with `application=<app-id>` and `target=<target>` attributes, so the store is
  confined to one app ID's namespace.
- Values are stored as plain strings. The Secret Service has no blob width to match,
  but the same size cap as Credential Manager is enforced so a secret's shape is
  identical on every platform.

Safety mirrors `wincred.py`: the store refuses any target outside its own
`<app-id>/` namespace, every value read or written is registered with the log
scrubber first, and no exception message, log line or repr contains a value.
"""

from __future__ import annotations

import importlib
import logging
from typing import Any, Final, Protocol

from tallyport import branding
from tallyport.contracts.platform import CREDENTIAL_MAX_BYTES, SecretUnavailable
from tallyport.secrets.scrubber import Scrubber, default_scrubber

log = logging.getLogger(__name__)

APP_ATTRIBUTE: Final = "application"
TARGET_ATTRIBUTE: Final = "target"


class SecretWriteError(OSError):
    """The Secret Service refused to store or delete an item. The message names the
    target and the D-Bus error, never the value."""


class SecretServiceApi(Protocol):
    """The three Secret Service calls. `read` returns None when the item does not
    exist; an item that exists but cannot be read raises SecretUnavailable."""

    def read(self, target: str) -> str | None: ...
    def write(self, target: str, value: str) -> None: ...
    def delete(self, target: str) -> bool: ...


class SecretStorageApi:
    """SecretServiceApi over the secretstorage library, confined to one app ID.

    The library is imported lazily so this module (and the test suite) works on any
    machine, even one without a Secret Service.
    """

    def __init__(
        self,
        identity: branding.Identity | None = None,
        ss: Any | None = None,
        errors: tuple[type[BaseException], ...] | None = None,
    ) -> None:
        self._identity = identity or branding.identity()
        self._ss = ss
        self._errors = errors

    def __repr__(self) -> str:
        return f"SecretStorageApi(namespace={self._identity.app_id + '/'!r})"

    def _modules(self) -> tuple[Any, tuple[type[BaseException], ...]]:
        if self._ss is None:
            self._ss = importlib.import_module("secretstorage")
        errors = self._errors
        if errors is None:
            errors = (self._ss.exceptions.SecretStorageException,)
        return self._ss, errors

    def _collection(self, ss: Any) -> Any:
        return ss.get_default_collection(ss.open_dbus_connection())

    def _find(self, collection: Any, target: str) -> Any | None:
        attributes = {APP_ATTRIBUTE: self._identity.app_id, TARGET_ATTRIBUTE: target}
        return next(iter(collection.search_items(attributes)), None)

    @staticmethod
    def _error_name(error: BaseException) -> str:
        # The D-Bus error's name (e.g. org.freedesktop.Secret.Error.IsLocked) or the
        # exception type; never anything the service was asked to store.
        name = getattr(error, "name", None)
        return str(name) if name else type(error).__name__

    def read(self, target: str) -> str | None:
        ss, errors = self._modules()
        found = self._find(self._collection(ss), target)
        if found is None:
            return None
        caught: tuple[type[BaseException], ...] = (*errors, UnicodeDecodeError)
        try:
            return str(found.get_secret().decode("utf-8"))  # the service stores bytes
        except caught as ex:
            raise SecretUnavailable(
                f"Secret Service could not read {target} ({self._error_name(ex)})"
            ) from None

    def write(self, target: str, value: str) -> None:
        ss, errors = self._modules()
        collection = self._collection(ss)
        found = self._find(collection, target)
        attributes = {APP_ATTRIBUTE: self._identity.app_id, TARGET_ATTRIBUTE: target}
        data = value.encode("utf-8")  # the service stores bytes
        try:
            if found is None:
                collection.create_item(label=target, attributes=attributes, secret=data)
            else:
                found.set_secret(data)
        except errors as ex:
            raise SecretWriteError(
                f"Secret Service could not store {target} ({self._error_name(ex)})"
            ) from None

    def delete(self, target: str) -> bool:
        ss, errors = self._modules()
        found = self._find(self._collection(ss), target)
        if found is None:
            return False
        try:
            found.delete()
        except errors as ex:
            raise SecretWriteError(
                f"Secret Service could not delete {target} ({self._error_name(ex)})"
            ) from None
        return True


def encode_value(value: str) -> str:
    """A secret as the stored string. ValueError (without the value) if it can't be
    stored: empty, not text, or larger than a credential may hold."""
    if not isinstance(value, str) or not value:
        raise ValueError("a secret must be a non-empty string")
    if len(value.encode("utf-8")) > CREDENTIAL_MAX_BYTES:
        raise ValueError(f"a secret may be at most {CREDENTIAL_MAX_BYTES} bytes")
    return value


class LinuxSecretStore:
    """SecretStore over the Linux Secret Service, confined to one app ID's targets."""

    def __init__(
        self,
        identity: branding.Identity | None = None,
        *,
        api: SecretServiceApi | None = None,
        scrubber: Scrubber | None = None,
    ) -> None:
        self.identity = identity or branding.identity()
        self._prefix = f"{self.identity.app_id}/"
        self._api: SecretServiceApi = api or SecretStorageApi(self.identity)
        self._scrubber = scrubber or default_scrubber()

    def __repr__(self) -> str:
        return f"LinuxSecretStore(namespace={self._prefix!r})"

    def _check_target(self, target: str) -> None:
        if (
            not isinstance(target, str)
            or not target.startswith(self._prefix)
            or len(target) == len(self._prefix)
        ):
            # The target is not echoed: a caller passing a value by mistake must not
            # see it in an exception message or a log.
            raise ValueError("target outside this app's credential namespace")

    def get(self, target: str) -> str | None:
        self._check_target(target)
        value = self._api.read(target)
        if value is None:
            return None
        if not value:
            raise SecretUnavailable(f"{target} is empty")
        if not isinstance(value, str):
            raise SecretUnavailable(f"{target} holds data that is not a string")
        self._scrubber.register(value)
        return value

    def set(self, target: str, value: str) -> None:
        self._check_target(target)
        stored = encode_value(value)
        self._scrubber.register(value)
        self._api.write(target, stored)
        log.info("stored credential %s", target)

    def delete(self, target: str) -> bool:
        self._check_target(target)
        removed = self._api.delete(target)
        if removed:
            log.info("deleted credential %s", target)
        return removed

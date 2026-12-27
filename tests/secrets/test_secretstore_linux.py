# SPDX-License-Identifier: Apache-2.0
"""LinuxSecretStore against a stand-in secretstorage: never a real Secret Service."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tallyport.branding import Identity
from tallyport.contracts.platform import CREDENTIAL_MAX_BYTES, SecretStore, SecretUnavailable
from tallyport.secrets.scrubber import REDACTED, Scrubber
from tallyport.secrets.secretstore_linux import (
    LinuxSecretStore,
    SecretStorageApi,
    SecretWriteError,
    encode_value,
)

from .fake_secretstorage import FakeSecretError, FakeSecretService

IDENT = Identity(app_id="credtest", display_name="Cred Test")
SECRET = "test-secret-not-real"


@pytest.fixture
def ss() -> FakeSecretService:
    return FakeSecretService()


@pytest.fixture
def scrubber() -> Scrubber:
    return Scrubber()


@pytest.fixture
def store(ss: FakeSecretService, scrubber: Scrubber) -> LinuxSecretStore:
    api = SecretStorageApi(IDENT, ss.module(), errors=(FakeSecretError,))
    return LinuxSecretStore(IDENT, api=api, scrubber=scrubber)


def test_implements_the_contract(store: LinuxSecretStore) -> None:
    assert isinstance(store, SecretStore)


def test_round_trip_stores_under_the_app_attributes(
    store: LinuxSecretStore, ss: FakeSecretService
) -> None:
    target = IDENT.cred_secret("sandbox")
    store.set(target, SECRET)
    assert target == "credtest/secret/sandbox"
    item = ss.collection.items[("credtest", target)]
    assert item.label == target
    assert item.secret == SECRET
    assert store.get(target) == SECRET


def test_absent_is_none_and_delete_reports_existence(
    store: LinuxSecretStore, ss: FakeSecretService
) -> None:
    target = IDENT.cred_item("item-1")
    assert store.get(target) is None
    assert store.delete(target) is False
    store.set(target, "access-sandbox-not-real")
    assert store.delete(target) is True
    assert ("credtest", target) not in ss.collection.items
    assert store.get(target) is None


def test_non_ascii_values_round_trip(store: LinuxSecretStore) -> None:
    store.set(IDENT.cred_backup_passphrase, "pässwörd ☃ not real")
    assert store.get(IDENT.cred_backup_passphrase) == "pässwörd ☃ not real"


def test_empty_stored_value_is_unavailable(store: LinuxSecretStore, ss: FakeSecretService) -> None:
    target = IDENT.cred_db_key
    store.set(target, SECRET)
    ss.collection.items[("credtest", target)].secret = ""
    with pytest.raises(SecretUnavailable):
        store.get(target)


def test_non_string_stored_value_is_unavailable(
    store: LinuxSecretStore, ss: FakeSecretService
) -> None:
    target = IDENT.cred_db_key
    store.set(target, SECRET)
    # invalid UTF-8: the service stores bytes, so this is a corrupt stored value
    ss.collection.items[("credtest", target)].secret = b"\xff\xfe"  # type: ignore[assignment]
    with pytest.raises(SecretUnavailable):
        store.get(target)


def test_read_failure_becomes_secret_unavailable(
    store: LinuxSecretStore, ss: FakeSecretService
) -> None:
    target = IDENT.cred_client_id
    store.set(target, SECRET)
    ss.collection.fail_read = FakeSecretError(
        "org.freedesktop.Secret.Error.IsLocked", "wallet is locked"
    )
    with pytest.raises(SecretUnavailable) as info:
        store.get(target)
    assert SECRET not in str(info.value) and SECRET not in repr(info.value)
    assert target in str(info.value)
    assert "IsLocked" in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__


def test_write_and_delete_failures_never_carry_the_value(
    store: LinuxSecretStore, ss: FakeSecretService
) -> None:
    target = IDENT.cred_client_id
    ss.collection.fail_write = FakeSecretError("org.freedesktop.DBus.Error.AccessDenied", "denied")
    with pytest.raises(SecretWriteError) as info:
        store.set(target, SECRET)
    assert SECRET not in str(info.value) and SECRET not in repr(info.value)
    assert "AccessDenied" in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__
    ss.collection.fail_write = None
    store.set(target, SECRET)
    ss.collection.fail_delete = FakeSecretError("org.freedesktop.DBus.Error.AccessDenied", "denied")
    with pytest.raises(SecretWriteError):
        store.delete(target)


@pytest.mark.parametrize(
    "target",
    [
        "other-app/secret/sandbox",
        "credtest",
        "credtest/",
        "credtestx/db-key",
        "Microsoft_OC1:uri=someone",
        "",
    ],
)
def test_targets_outside_the_namespace_are_refused(store: LinuxSecretStore, target: str) -> None:
    for call in (
        lambda: store.get(target),
        lambda: store.delete(target),
        lambda: store.set(target, SECRET),
    ):
        with pytest.raises(ValueError):
            call()


def test_empty_and_oversized_values_are_refused_without_leaking(store: LinuxSecretStore) -> None:
    with pytest.raises(ValueError) as info:
        store.set(IDENT.cred_client_id, "")
    assert "non-empty" in str(info.value)
    with pytest.raises(ValueError):
        store.set(IDENT.cred_db_key, "x" * (CREDENTIAL_MAX_BYTES + 1))


def test_values_read_or_written_are_registered_with_the_scrubber(
    store: LinuxSecretStore, scrubber: Scrubber
) -> None:
    store.set(IDENT.cred_client_id, "fake-client-not-real")
    store.set(IDENT.cred_db_key, "stored-elsewhere-not-real")
    assert store.get(IDENT.cred_client_id) == "fake-client-not-real"
    out = scrubber.scrub("a fake-client-not-real b stored-elsewhere-not-real c")
    assert out == f"a {REDACTED} b {REDACTED} c"


def test_import_of_secretstorage_is_lazy(monkeypatch: pytest.MonkeyPatch) -> None:
    import tallyport.secrets.secretstore_linux as module

    loaded: list[str] = []
    fake = FakeSecretService()

    def fake_import(name: str) -> object:
        loaded.append(name)
        return fake.module()

    monkeypatch.setattr(module, "importlib", SimpleNamespace(import_module=fake_import))
    api = SecretStorageApi(IDENT)
    assert loaded == []
    assert api.read("credtest/db-key") is None
    assert loaded == ["secretstorage"]


def test_encode_value_helper() -> None:
    assert encode_value("abc") == "abc"
    with pytest.raises(ValueError):
        encode_value("")


def _api(ss: FakeSecretService, **kw: object) -> SecretStorageApi:
    return SecretStorageApi(IDENT, ss.module(), errors=(FakeSecretError,), **kw)  # type: ignore[arg-type]


def test_a_locked_keyring_is_unavailable_never_no_key_stored(
    store: LinuxSecretStore, ss: FakeSecretService
) -> None:
    store.set(IDENT.cred_db_key, SECRET)
    ss.collection.locked = True
    with pytest.raises(SecretUnavailable):
        store.get(IDENT.cred_db_key)
    assert ("unlock", "") not in ss.collection.calls  # a background process never prompts


def test_the_window_asks_to_unlock(ss: FakeSecretService) -> None:
    api = _api(ss, interactive=True)
    api.write("credtest/x", SECRET)
    ss.collection.locked = True
    assert api.read("credtest/x") == SECRET
    ss.collection.locked, ss.collection.unlockable = True, False  # the dialog was closed
    with pytest.raises(SecretUnavailable):
        api.read("credtest/x")


def test_waits_for_a_keyring_that_starts_late_then_gives_up(ss: FakeSecretService) -> None:
    slept: list[float] = []
    api = _api(ss, wait_s=5.0, sleep=slept.append)
    ss.missing = 3
    assert api.read("credtest/x") is None
    assert len(slept) == 3
    ss.missing = 99  # gone later on: say so at once, the window must not hang
    with pytest.raises(SecretUnavailable):
        api.read("credtest/x")
    assert len(slept) == 3


def test_every_bus_connection_is_closed(store: LinuxSecretStore, ss: FakeSecretService) -> None:
    store.set(IDENT.cred_db_key, SECRET)
    store.get(IDENT.cred_db_key)
    store.delete(IDENT.cred_db_key)
    ss.missing = 1
    with pytest.raises(SecretUnavailable):
        store.get(IDENT.cred_db_key)
    assert len(ss.connections) == 4
    assert all(c.closed for c in ss.connections)

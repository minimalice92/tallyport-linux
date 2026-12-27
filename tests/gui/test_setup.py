# SPDX-License-Identifier: Apache-2.0
"""The first-run SetupWizard with a fake key service, the Plaid keys and passphrase
dialogs (hidden fields, typed text reaching the scrubber, a failed save keeping
the dialog open) and RestoreDialog's question before dropping newer connections."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QDialog, QLineEdit, QPushButton
except ImportError:  # The wheel needs libEGL, which a bare runner lacks even offscreen.
    pytest.skip("PySide6's native libraries are unavailable", allow_module_level=True)

from tallyport.contracts.platform import SecretUnavailable
from tallyport.contracts.services import BackupInfo
from tallyport.contracts.settings import BY_KEY
from tallyport.gui.forms import RestoreDialog, SecretEdit, passphrase_dialog, plaid_keys_dialog
from tallyport.gui.wizard import SetupWizard
from tallyport.ui import wizard as ui_wizard
from tallyport.ui.controller import TrayController
from tallyport.ui.glossary import t
from tallyport.ui.services import Services
from tallyport.ui.uistate import UiState

from .conftest import FIXTURE_NOW


class FakeKeys:
    """ui.services.KeyService in memory."""

    def __init__(self, *, keys: bool = True, passphrase: bool = True) -> None:
        self.typed: list[str] = []
        self.saved_keys: list[tuple[str, str, str]] = []
        self.saved_pass: list[str] = []
        self.has_keys = keys
        self.has_pass = passphrase
        self.fail_save = False
        self.min_passphrase_length = 12

    def note_typed_secret(self, value: str | None) -> None:
        self.typed.append(value or "")

    def has_plaid_keys(self, environment: str) -> bool:
        return self.has_keys

    def save_plaid_keys(self, environment: str, client_id: str, secret: str) -> None:
        if self.fail_save:
            raise SecretUnavailable()
        self.saved_keys.append((environment, client_id, secret))
        self.has_keys = True

    def has_backup_passphrase(self) -> bool:
        return self.has_pass

    def save_backup_passphrase(self, passphrase: str) -> None:
        if self.fail_save:
            raise SecretUnavailable()
        self.saved_pass.append(passphrase)
        self.has_pass = True


class NewerConnections(Exception):
    glossary_key = "backup.restore.newer_connections"

    def __init__(self, names: list[str]) -> None:
        self.connections = names


class FakeBackup:
    def __init__(self) -> None:
        self.calls: list[bool] = []

    def restore(
        self, path: Path, passphrase: str, drop_newer_connections: bool = False
    ) -> BackupInfo:
        self.calls.append(drop_newer_connections)
        if not drop_newer_connections:
            raise NewerConnections(["Family login"])
        return BackupInfo(
            path=path,
            created_at=FIXTURE_NOW,
            format_version=1,
            schema_version=1,
            app_version="1.0",
            item_count=0,
        )


def button(dlg: QDialog, key: str) -> QPushButton:
    return next(b for b in dlg.findChildren(QPushButton) if b.text() == t(key))


def secrets(page: Any) -> list[SecretEdit]:
    return page.findChildren(SecretEdit)


def fill_keys(wiz: SetupWizard) -> None:
    client_id, secret = secrets(wiz.stack.widget(1))[:2]
    client_id.setText("client-1")
    secret.setText("secret-1")


def fill_passphrase(wiz: SetupWizard, text: str = "twelve characters") -> None:
    first, again = secrets(wiz.stack.widget(2))[:2]
    first.setText(text)
    again.setText(text)


def walk_to(wiz: SetupWizard, index: int) -> None:
    while wiz.stack.currentIndex() < index:
        wiz.next.click()
    while wiz.stack.currentIndex() > index:
        wiz.back.click()


@pytest.fixture
def keys(services: Services) -> FakeKeys:
    """No keys and no passphrase yet: the wizard shows both steps."""
    fake = FakeKeys(keys=False, passphrase=False)
    services.keys = fake
    return fake


@pytest.fixture
def wizard(
    ctl: TrayController,
    services: Services,
    keys: FakeKeys,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> SetupWizard:
    monkeypatch.setattr(ui_wizard, "default_backup_folder", lambda: tmp_path / "Backups")
    return SetupWizard(None, ctl, UiState())


def test_missing_keys_keep_you_on_the_page(wizard: SetupWizard) -> None:
    walk_to(wizard, 1)  # welcome -> Plaid keys
    wizard.next.click()
    assert wizard.stack.currentIndex() == 1
    assert wizard.problem.text() == t("keys.need_client_id")


def test_a_short_passphrase_keeps_you_on_the_page(wizard: SetupWizard) -> None:
    fill_keys(wizard)
    walk_to(wizard, 2)
    fill_passphrase(wizard, "short")
    wizard.next.click()
    assert wizard.stack.currentIndex() == 2
    assert wizard.problem.text() == t("passphrase.too_short", n=12)


def test_good_ones_are_saved_once_even_after_going_back_and_forth(
    wizard: SetupWizard, keys: FakeKeys
) -> None:
    fill_keys(wizard)
    walk_to(wizard, 2)
    fill_passphrase(wizard)
    walk_to(wizard, 5)
    walk_to(wizard, 0)  # back through the saved steps...
    walk_to(wizard, 5)  # ...and forward again
    assert len(keys.saved_keys) == 1
    assert len(keys.saved_pass) == 1


def test_finishing_stores_folder_schedule_and_times(
    wizard: SetupWizard,
    services: Services,
    tmp_path: Path,
) -> None:
    from .conftest import FakeScheduler

    fill_keys(wizard)
    walk_to(wizard, 2)
    fill_passphrase(wizard)
    walk_to(wizard, 5)
    wizard.exec = lambda: int(QDialog.DialogCode.Accepted)  # type: ignore[method-assign]
    state = wizard.state
    assert wizard.run()  # the "add a bank" box is ticked
    settings = services.settings
    assert settings.values["backup.folder"] == str(tmp_path / "Backups")
    assert settings.values["backup.schedule"] == "daily"
    assert settings.values["schedule.times"] == list(BY_KEY["schedule.times"].default)
    assert state.wizard_done
    scheduler: FakeScheduler = services.scheduler  # type: ignore[assignment]
    assert len(scheduler.calls) == 1  # the times re-registered the timer


def test_cancel_stores_nothing(wizard: SetupWizard, services: Services) -> None:
    wizard.exec = lambda: int(QDialog.DialogCode.Rejected)  # type: ignore[method-assign]
    assert not wizard.run()
    assert "backup.folder" not in services.settings.values
    assert not wizard.state.wizard_done


def test_plaid_keys_dialog_hides_fields_and_a_failure_keeps_it_open(
    keys: FakeKeys, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tallyport.gui.forms as gui_forms

    shown: list[str] = []
    monkeypatch.setattr(gui_forms, "show_message", lambda parent, msg: shown.append(msg.text))
    dlg = plaid_keys_dialog(None, services)
    client_id, secret = secrets(dlg)[:2]
    assert client_id.echoMode() == QLineEdit.EchoMode.Password
    assert secret.echoMode() == QLineEdit.EchoMode.Password
    client_id.setText("client-9")
    secret.setText("secret-9")
    assert "client-9" in keys.typed  # what was typed went to the scrubber
    keys.fail_save = True
    button(dlg, "button.ok").click()
    assert shown == [t("keys.save_failed")]
    assert dlg.result() != int(QDialog.DialogCode.Accepted)  # still open
    keys.fail_save = False
    button(dlg, "button.ok").click()
    assert dlg.result() == int(QDialog.DialogCode.Accepted)
    assert keys.saved_keys == [("sandbox", "client-9", "secret-9")]


def test_passphrase_dialog(keys: FakeKeys, services: Services) -> None:
    dlg = passphrase_dialog(None, services)
    first, again = secrets(dlg)[:2]
    assert first.echoMode() == QLineEdit.EchoMode.Password
    first.setText("short")
    again.setText("short")
    button(dlg, "button.ok").click()
    assert dlg.problem.text() == t("passphrase.too_short", n=12)
    assert dlg.result() != int(QDialog.DialogCode.Accepted)
    first.setText("twelve characters")
    again.setText("twelve characters")
    button(dlg, "button.ok").click()
    assert dlg.result() == int(QDialog.DialogCode.Accepted)
    assert keys.saved_pass == ["twelve characters"]


def test_restore_dialog_asks_before_dropping_newer_connections(
    ctl: TrayController, services: Services, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tallyport.gui.forms as gui_forms

    backup = FakeBackup()
    services.backup = backup
    answers = iter([False, True])  # first no, then yes
    monkeypatch.setattr(gui_forms, "confirm", lambda *a, **k: next(answers))
    dlg = RestoreDialog(None, services)
    file = tmp_path / "a.backup"
    file.write_text("x", encoding="utf-8")
    dlg.file.setText(str(file))
    dlg.passphrase.setText("pw")
    button(dlg, "restore.title").click()
    assert dlg.result() != int(QDialog.DialogCode.Accepted)  # no: nothing restored
    assert backup.calls == [False]
    button(dlg, "restore.title").click()
    assert dlg.result() == int(QDialog.DialogCode.Accepted)
    assert backup.calls == [False, False, True]  # asked again, yes: dropped and restored

# SPDX-License-Identifier: Apache-2.0
"""The Qt export and AI dialogs, built offscreen: a From date after the To date is
refused inside the dialog, a good export calls the exporter once, the token stays
hidden until revealed and copies with the address, and each AI app shows its own
steps and snippet."""

from __future__ import annotations

import datetime as dt
import os

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QWidget
except ImportError:  # The wheel needs libEGL, which a bare runner lacks even offscreen.
    pytest.skip("PySide6's native libraries are unavailable", allow_module_level=True)

from tallyport.branding import Identity
from tallyport.gui import ai as gui_ai
from tallyport.gui import export as gui_export
from tallyport.ui import aiaccess
from tallyport.ui import csvexport as model
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t
from tests.ui.conftest import MemorySettings
from tests.ui.test_aiaccess import FakeChild, FakeTokens

IDENT = Identity("uitest", "Test App")


class FakeCsv:
    """The CsvExport contract: records every request, answers a plain success."""

    def __init__(self, views: list[str]) -> None:
        self._views = views
        self.calls: list[model.ExportRequest] = []

    def views(self) -> list[str]:
        return list(self._views)

    def run(self, req: model.ExportRequest) -> UserMessage:
        self.calls.append(req)
        return UserMessage("done", "", is_error=False)


class FakeServices:
    """The two Services fields the export dialog reads: csv and settings."""

    def __init__(self, csv: FakeCsv) -> None:
        self.csv = csv
        self.settings = MemorySettings()


@pytest.fixture()
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _button(dlg: QWidget, key: str) -> QPushButton:
    for b in dlg.findChildren(QPushButton):
        if b.text() == t(key):
            return b
    raise AssertionError(f"no button with the text of {key!r}")


def _host() -> aiaccess.AiHost:
    host = aiaccess.AiHost(MemorySettings(), lambda cb: FakeChild(cb), FakeTokens())
    host.apply()
    return host


def test_export_refuses_from_after_to(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gui_export, "show_message", lambda parent, msg: None)
    csv = FakeCsv(["v_transactions"])
    dlg = gui_export.ExportDialog(None, FakeServices(csv))
    today = dt.date.today()
    yesterday = today - dt.timedelta(days=1)
    dlg.start.setDate(QDate(today.year, today.month, today.day))
    dlg.end.setDate(QDate(yesterday.year, yesterday.month, yesterday.day))
    _button(dlg, "export.run").click()
    assert dlg.problem.text() == t("export.bad_range")
    assert not dlg.problem.isHidden()
    assert csv.calls == []


def test_export_runs_with_the_chosen_view_and_dates(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[UserMessage] = []
    monkeypatch.setattr(gui_export, "show_message", lambda parent, msg: shown.append(msg))
    csv = FakeCsv(["v_transactions", "v_accounts"])
    dlg = gui_export.ExportDialog(None, FakeServices(csv))
    index = next(i for i, (view, _name) in enumerate(dlg.choices) if view == "v_accounts")
    dlg.view.setCurrentIndex(index)
    want_start, want_end = model.default_range(dlg.s.settings, dt.date.today())
    _button(dlg, "export.run").click()
    assert len(csv.calls) == 1
    req = csv.calls[0]
    assert req.view == "v_accounts"
    assert (req.start, req.end) == (want_start, want_end)
    assert req.dest == model.default_folder(dlg.s.settings) / model.suggested_name(
        "v_accounts", want_start, want_end
    )
    assert len(shown) == 1 and not shown[0].is_error


def test_token_hidden_until_revealed(qapp: QApplication) -> None:
    host = _host()
    dlg = gui_ai.ConnectionDialog(None, host)
    assert dlg.address.text() == host.url()
    assert dlg.token_field.text() == aiaccess.MASK
    assert dlg.token_field.echoMode() == QLineEdit.EchoMode.Password
    _button(dlg, "ai.reveal").click()
    assert dlg.token_field.echoMode() == QLineEdit.EchoMode.Normal
    assert dlg.token_field.text() == "t1"
    _button(dlg, "ai.reveal").click()
    assert dlg.token_field.echoMode() == QLineEdit.EchoMode.Password
    assert dlg.token_field.text() == aiaccess.MASK


def test_copy_carries_address_and_token(qapp: QApplication) -> None:
    host = _host()
    dlg = gui_ai.ConnectionDialog(None, host)
    _button(dlg, "ai.copy").click()
    text = QApplication.clipboard().text()
    assert str(host.url()) in text and "t1" in text


def test_setup_shows_each_clients_steps_and_snippet(qapp: QApplication) -> None:
    host = _host()
    dlg = gui_ai.SetupDialog(None, host, IDENT)
    for index, client in enumerate(aiaccess.Client):
        dlg.choice.setCurrentIndex(index)
        assert dlg.steps.text() == t(f"ai.client.{client.value}.steps")
        want = aiaccess.snippet(client, IDENT, host.url(), host.token())
        assert dlg.snippet.toPlainText() == want


def test_setup_without_a_host_still_shows_snippets(qapp: QApplication) -> None:
    dlg = gui_ai.SetupDialog(None, None, IDENT)
    assert dlg.steps.text() == t("ai.client.claude_desktop.steps")
    index = next(i for i, c in enumerate(aiaccess.Client) if c is aiaccess.Client.OPEN_WEBUI)
    dlg.choice.setCurrentIndex(index)
    want = aiaccess.snippet(aiaccess.Client.OPEN_WEBUI, IDENT, None, "")
    assert dlg.snippet.toPlainText() == want

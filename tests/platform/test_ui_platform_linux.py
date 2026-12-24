# SPDX-License-Identifier: Apache-2.0
"""Lane E seams on Linux: the XDG data folder, the file quit signal and the
no-op startup switch. Lives here because tests/ui needs wx and sqlcipher, which
this test environment does not carry."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tallyport.branding import Identity
from tallyport.ui.platform import (
    QuitSignal,
    RunKeyStartup,
    start_menu_shortcut,
)

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="linux lane E seams"
)

IDENT = Identity(app_id="uitest", display_name="Test App")


def test_data_dir_uses_xdg_on_linux(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert IDENT.data_dir() == tmp_path / "uitest"
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    assert IDENT.data_dir().parent == Path.home() / ".local" / "share"
    assert IDENT.data_dir("custom") == Path("custom") / "uitest"


def test_start_menu_shortcut_is_none_on_linux() -> None:
    assert start_menu_shortcut(IDENT) is None


def test_quit_signal_file_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tallyport.ui import platform as ui_platform

    monkeypatch.setattr(ui_platform, "quit_signal_path", lambda _ident: tmp_path / "quit.signal")
    tray_signal = QuitSignal(IDENT, create=True)
    assert tray_signal.is_set() is False
    quit_signal = QuitSignal(IDENT, create=False)
    assert quit_signal.set() is True
    assert tray_signal.is_set() is True
    # A fresh tray run clears a stale signal.
    QuitSignal(IDENT, create=True)
    assert tray_signal.is_set() is False


def test_run_key_startup_is_a_noop_on_linux() -> None:
    startup = RunKeyStartup(IDENT)
    assert startup.enabled() is False
    startup.set(True)  # no registry, no error

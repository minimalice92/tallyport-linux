# SPDX-License-Identifier: Apache-2.0
"""Autostart: the tray's .desktop entry in the XDG autostart folder (Freedesktop)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tallyport.branding import APP_ID, identity
from tallyport.platform import autostart


def test_config_home_uses_xdg_config_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert autostart.config_home() == tmp_path
    assert autostart.autostart_dir() == tmp_path / "autostart"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="POSIX HOME fallback")
def test_config_home_falls_back_to_dot_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert autostart.config_home() == tmp_path / ".config"


def test_entry_has_the_fields_desktops_read(tmp_path: Path) -> None:
    path = autostart.enable(identity(), directory=tmp_path)
    assert path == tmp_path / f"{identity().app_id}.desktop"
    text = path.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in text
    assert "Type=Application" in text
    assert f"Name={identity().display_name}" in text
    assert "Exec=" in text and f"-m {APP_ID}.cli tray" in text
    assert "Terminal=false" in text
    assert "X-GNOME-Autostart-enabled=true" in text


def test_icon_line_only_when_an_icon_is_given(tmp_path: Path) -> None:
    ident = identity()
    icon = tmp_path / f"{APP_ID}.png"
    text = autostart.render_entry(ident, command="cmd", icon=icon)
    assert f"Icon={icon}" in text
    text = autostart.render_entry(ident, command="cmd", icon=None)
    assert "Icon=" not in text


def test_tray_command_quotes_paths_with_spaces(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "executable", "/opt/my venv/bin/python")
    command = autostart.tray_command()
    assert command.startswith("env PYTHONPATH=")
    assert '"/opt/my venv/bin/python"' in command


def test_enable_overwrites_and_disable_reports(tmp_path: Path) -> None:
    ident = identity()
    path = autostart.enable(ident, directory=tmp_path)
    path.write_text("stale\n", encoding="utf-8")
    autostart.enable(ident, directory=tmp_path)
    assert "[Desktop Entry]" in path.read_text(encoding="utf-8")
    assert autostart.disable(ident, directory=tmp_path) is True
    assert not path.exists()
    assert autostart.disable(ident, directory=tmp_path) is False


def test_applications_dir_uses_xdg_data_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert autostart.applications_dir() == tmp_path / "applications"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="POSIX HOME fallback")
def test_applications_dir_falls_back_to_local_share(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert autostart.applications_dir() == tmp_path / ".local" / "share" / "applications"


def test_menu_entry_launches_the_window_without_the_autostart_key(tmp_path: Path) -> None:
    path = autostart.enable_menu(identity(), directory=tmp_path)
    assert path == tmp_path / f"{identity().app_id}.desktop"
    text = path.read_text(encoding="utf-8")
    assert "Exec=" in text and f"-m {APP_ID}.cli gui" in text
    assert "X-GNOME-Autostart-enabled" not in text


def test_menu_entry_overwrites_and_disable_reports(tmp_path: Path) -> None:
    ident = identity()
    path = autostart.enable_menu(ident, directory=tmp_path)
    path.write_text("stale\n", encoding="utf-8")
    autostart.enable_menu(ident, directory=tmp_path)
    assert "[Desktop Entry]" in path.read_text(encoding="utf-8")
    assert autostart.disable_menu(ident, directory=tmp_path) is True
    assert not path.exists()
    assert autostart.disable_menu(ident, directory=tmp_path) is False

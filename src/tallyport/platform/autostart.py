# SPDX-License-Identifier: Apache-2.0
"""Linux .desktop entries: the tray's autostart entry and the window's apps-menu entry.

Autostart: `enable` writes `<config>/autostart/<app-id>.desktop`, which desktops that
follow the autostart spec launch at login; `disable` removes it again. The entry runs
the tray command (`env PYTHONPATH=<src> <python> -m <pkg>.cli tray`).

Apps menu: `enable_menu` writes `<data>/applications/<app-id>.desktop`, the entry the
apps menu lists; it runs the window command (`... -m <pkg>.cli gui`). Both need no
install step from a checkout. Paths containing spaces are quoted the way the desktop
entry spec asks, and a missing icon file omits the Icon line rather than pointing at
nothing.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Final

from tallyport.branding import APP_ID, Identity

AUTOSTART_SUBDIR: Final = "autostart"
APPLICATIONS_SUBDIR: Final = "applications"


def config_home() -> Path:
    """$XDG_CONFIG_HOME, or ~/.config when it is not set (the spec default)."""
    return Path(os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config"))


def data_home() -> Path:
    """$XDG_DATA_HOME, or ~/.local/share when it is not set (the spec default)."""
    return Path(os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share"))


def autostart_dir() -> Path:
    """The folder desktops watch for startup entries."""
    return config_home() / AUTOSTART_SUBDIR


def applications_dir() -> Path:
    """The folder the apps menu lists entries from."""
    return data_home() / APPLICATIONS_SUBDIR


def desktop_entry_path(ident: Identity, directory: Path | None = None) -> Path:
    base = directory if directory is not None else autostart_dir()
    return base / f"{ident.app_id}.desktop"


def menu_entry_path(ident: Identity, directory: Path | None = None) -> Path:
    base = directory if directory is not None else applications_dir()
    return base / f"{ident.app_id}.desktop"


def _quote(value: str) -> str:
    """Quote a path for the Exec line: double quotes when it contains a space."""
    return f'"{value}"' if " " in value else value


def _command(subcommand: str) -> str:
    """An Exec command: this interpreter, this checkout's src, one CLI subcommand."""
    src = Path(__file__).resolve().parents[2]
    python = str(sys.executable)
    return f"env PYTHONPATH={_quote(str(src))} {_quote(str(python))} -m {APP_ID}.cli {subcommand}"


def tray_command() -> str:
    """The tray command for the autostart Exec line."""
    return _command("tray")


def menu_command() -> str:
    """The window command for the apps-menu Exec line."""
    return _command("gui")


def default_icon() -> Path | None:
    """This checkout's 256 px icon, or None when the assets are not here."""
    root = Path(__file__).resolve().parents[3]
    icon = root / "assets" / "icons" / f"{APP_ID}-256.png"
    return icon if icon.is_file() else None


def render_entry(
    ident: Identity, *, command: str, icon: Path | None, autostart: bool = True
) -> str:
    """The whole .desktop file. `command` is the Exec value, `icon` an absolute path;
    `autostart` adds the GNOME autostart key the autostart entry carries."""
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.5",
        f"Name={ident.display_name}",
        "Comment=Keeps an encrypted copy of your bank data current through Plaid",
        f"Exec={command}",
    ]
    if icon is not None:
        lines.append(f"Icon={_quote(str(icon))}")
    lines += [
        "Terminal=false",
        "Categories=Utility;",
        "StartupNotify=false",
    ]
    if autostart:
        lines.append("X-GNOME-Autostart-enabled=true")
    return "\n".join(lines) + "\n"


def enable(ident: Identity, directory: Path | None = None) -> Path:
    """Write the autostart entry (overwriting an older one) and return its path."""
    path = desktop_entry_path(ident, directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = render_entry(ident, command=tray_command(), icon=default_icon())
    path.write_text(text, encoding="utf-8")
    return path


def disable(ident: Identity, directory: Path | None = None) -> bool:
    """Remove the autostart entry; True when one was there."""
    try:
        desktop_entry_path(ident, directory).unlink()
    except FileNotFoundError:
        return False
    return True


def enable_menu(ident: Identity, directory: Path | None = None) -> Path:
    """Write the apps-menu entry (overwriting an older one) and return its path."""
    path = menu_entry_path(ident, directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = render_entry(ident, command=menu_command(), icon=default_icon(), autostart=False)
    path.write_text(text, encoding="utf-8")
    return path


def disable_menu(ident: Identity, directory: Path | None = None) -> bool:
    """Remove the apps-menu entry; True when one was there."""
    try:
        menu_entry_path(ident, directory).unlink()
    except FileNotFoundError:
        return False
    return True

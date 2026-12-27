# SPDX-License-Identifier: Apache-2.0
"""The window's look: one light and one dark palette, turned into a QPalette and a
style sheet over Qt's Fusion style. It follows the desktop's light or dark setting,
also while the window is open. Every colour lives here; widgets ask for a role
("primary", "muted") or a tone ("ok", "warn") through a dynamic property.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Colors:
    dark: bool
    bg: str
    side: str
    card: str
    field: str
    border: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    on_accent: str
    hover: str
    ok: str
    ok_bg: str
    warn: str
    warn_bg: str
    error: str
    error_bg: str
    info: str
    info_bg: str
    off: str


LIGHT: Final = Colors(
    dark=False,
    bg="#F7F6FB",
    side="#EFECF8",
    card="#FFFFFF",
    field="#FFFFFF",
    border="#DFDAEC",
    text="#1C1926",
    muted="#625C75",
    accent="#5B21B6",
    accent_hover="#6D28D9",
    on_accent="#FFFFFF",
    hover="#F0ECFA",
    ok="#146C36",
    ok_bg="#DDF6E5",
    warn="#8A4B06",
    warn_bg="#FDEFCF",
    error="#B42318",
    error_bg="#FDE6E3",
    info="#5B21B6",
    info_bg="#EDE7FB",
    off="#A19BB0",
)
DARK: Final = Colors(
    dark=True,
    bg="#16141C",
    side="#1B1824",
    card="#211E2B",
    field="#1A1722",
    border="#383247",
    text="#ECE9F5",
    muted="#A8A1BC",
    accent="#A78BFA",
    accent_hover="#BBA5FC",
    on_accent="#1A1330",
    hover="#2A2636",
    ok="#5BD88A",
    ok_bg="#16321F",
    warn="#F7C04A",
    warn_bg="#3A2C0E",
    error="#FB8A80",
    error_bg="#431F1D",
    info="#C4B5FD",
    info_bg="#2C2545",
    off="#57506B",
)

# 24 px line icons (paths only), drawn in the current text colour.
ICONS: Final[dict[str, str]] = {
    "general": "M4 11.5 12 5l8 6.5M6.5 10v9h11v-9M10 19v-5h4v5",
    "connections": "M4 10h16L12 4.5 4 10Zm1.5 9.5h13M7 10v7m5-7v7m5-7v7",
    "activity": "M4 12h3.5L10 6l4 12 2.5-6H20",
    "options": "M4 7h9m5 0h2M4 17h2m5 0h9M15.5 4.5v5M8.5 14.5v5",
    "help": "M9.2 9.3a2.9 2.9 0 1 1 4.2 2.6c-.9.5-1.4 1-1.4 2.1M12 17.4v.1"
    "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z",
    "about": "M12 11v6m0-9.6v.1M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z",
    "close": "M7 7l10 10M17 7 7 17",
    "plus": "M12 6v12M6 12h12",
    "check": "M5.5 12.5 10 17l8.5-9.5",
    "down": "M7 10l5 5 5-5",
}


def current() -> Colors:
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme is Qt.ColorScheme.Unknown:
        base = QGuiApplication.palette().color(QPalette.ColorRole.Window)
        return DARK if base.lightness() < 128 and base != QColor(DARK.bg) else LIGHT
    return DARK if scheme is Qt.ColorScheme.Dark else LIGHT


def icon_pixmap(name: str, color: str, size: int = 20, *, ratio: float = 2.0) -> QPixmap:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none"'
        f' stroke="{color}" stroke-width="1.8" stroke-linecap="round"'
        f' stroke-linejoin="round"><path d="{ICONS[name]}"/></svg>'
    )
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, size * ratio, size * ratio))
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def icon(name: str, c: Colors, *, checked: str | None = None) -> QIcon:
    result = QIcon(icon_pixmap(name, c.muted))
    if checked is not None:
        result.addPixmap(icon_pixmap(name, checked), QIcon.Mode.Normal, QIcon.State.On)
    return result


def _palette(c: Colors) -> QPalette:
    p = QPalette()
    role = QPalette.ColorRole
    for key, value in (
        (role.Window, c.bg),
        (role.WindowText, c.text),
        (role.Base, c.field),
        (role.AlternateBase, c.hover),
        (role.Text, c.text),
        (role.Button, c.card),
        (role.ButtonText, c.text),
        (role.ToolTipBase, c.card),
        (role.ToolTipText, c.text),
        (role.Highlight, c.accent),
        (role.HighlightedText, c.on_accent),
        (role.PlaceholderText, c.muted),
        (role.Link, c.accent),
        (role.Accent, c.accent),
        (role.Mid, c.off),  # a switch that is off
    ):
        p.setColor(key, QColor(value))
    for key in (role.Text, role.ButtonText, role.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, key, QColor(c.muted))
    return p


def _sheet(c: Colors, arrow: str, check: str) -> str:
    tones = "".join(
        f'QLabel[pill="{n}"]{{background:{bg};color:{fg};}}'
        f'QFrame[banner="{n}"]{{background:{bg};border:1px solid {bg};border-radius:10px;}}'
        f'QFrame[banner="{n}"] QLabel{{color:{fg if n != "muted" else c.text};}}'
        for n, fg, bg in (
            ("ok", c.ok, c.ok_bg),
            ("warn", c.warn, c.warn_bg),
            ("error", c.error, c.error_bg),
            ("info", c.info, c.info_bg),
            ("muted", c.muted, c.hover),
        )
    )
    return f"""
QWidget {{ color: {c.text}; }}
QMainWindow, QDialog, QScrollArea, QStackedWidget, QWidget#page {{ background: {c.bg}; }}
QScrollArea {{ border: none; }}
QToolTip {{ background: {c.card}; color: {c.text};
  border: 1px solid {c.border}; padding: 4px 6px; }}
QWidget#side {{ background: {c.side}; border-right: 1px solid {c.border}; }}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 21px; font-weight: 650; }}
QLabel[role="heading"] {{ font-size: 15px; font-weight: 650; }}
QLabel[role="headline"] {{ font-size: 18px; font-weight: 650; }}
QLabel[role="brand"] {{ font-size: 15px; font-weight: 700; }}
QLabel[role="muted"] {{ color: {c.muted}; }}
QLabel[role="column"] {{ color: {c.muted}; font-size: 12px; font-weight: 600; }}
QLabel[role="saved"] {{ color: {c.ok}; font-weight: 600; }}
QLabel[pill] {{ border-radius: 9px; padding: 3px 10px; font-size: 12px; font-weight: 600; }}
{tones}
QFrame[card="true"] {{ background: {c.card}; border: 1px solid {c.border}; border-radius: 12px; }}
QFrame[line="true"] {{ background: {c.border}; border: none; max-height: 1px; min-height: 1px; }}
QPushButton {{ background: {c.card}; border: 1px solid {c.border}; border-radius: 8px;
  padding: 6px 14px; font-weight: 500; }}
QPushButton:hover {{ background: {c.hover}; }}
QPushButton:focus {{ border-color: {c.accent}; }}
QPushButton:disabled {{ color: {c.muted}; background: transparent; }}
QPushButton[kind="primary"] {{ background: {c.accent}; color: {c.on_accent};
  border-color: {c.accent}; font-weight: 600; }}
QPushButton[kind="primary"]:hover, QPushButton[kind="primary"]:focus {{
  background: {c.accent_hover}; }}
QPushButton[kind="primary"]:disabled {{ background: {c.hover}; color: {c.muted};
  border-color: {c.border}; }}
QPushButton[kind="danger"] {{ color: {c.error}; }}
QPushButton[kind="danger"]:hover {{ background: {c.error_bg}; border-color: {c.error}; }}
QPushButton[kind="danger"]:disabled {{ color: {c.muted}; }}
QPushButton[kind="destroy"] {{ background: {c.error}; border-color: {c.error};
  color: {c.card}; font-weight: 600; }}
QPushButton[kind="link"] {{ background: transparent; border: 1px solid transparent;
  color: {c.accent}; padding: 4px 6px; }}
QPushButton[kind="link"]:hover {{ background: {c.hover}; }}
QPushButton[kind="link"]:disabled {{ color: {c.muted}; }}
QPushButton[kind="nav"] {{ background: transparent; border: 1px solid transparent;
  text-align: left; padding: 9px 12px; color: {c.muted}; }}
QPushButton[kind="nav"]:hover {{ background: {c.hover}; color: {c.text}; }}
QPushButton[kind="nav"]:focus {{ border-color: {c.accent}; }}
QPushButton[kind="nav"]:checked {{ background: {c.info_bg}; color: {c.info};
  font-weight: 600; }}
QPushButton[kind="chip"] {{ background: {c.info_bg}; color: {c.info}; border-radius: 11px;
  border: 1px solid transparent; padding: 3px 12px; font-weight: 600; }}
QPushButton[kind="chip"]:hover, QPushButton[kind="chip"]:focus {{ border-color: {c.accent}; }}
QLineEdit, QComboBox, QSpinBox, QTimeEdit, QDateEdit, QPlainTextEdit, QTextBrowser {{
  background: {c.field}; border: 1px solid {c.border}; border-radius: 8px;
  padding: 5px 9px; selection-background-color: {c.accent}; selection-color: {c.on_accent}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus, QDateEdit:focus {{
  border-color: {c.accent}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {c.muted}; }}
QLineEdit[flat="true"] {{ background: transparent; border: none; border-radius: 0;
  border-bottom: 1px solid transparent; padding: 4px 0; }}
QLineEdit[flat="true"]:hover {{ border-bottom-color: {c.muted}; }}
QLineEdit[flat="true"]:focus {{ border-bottom-color: {c.accent}; }}
QLineEdit[flat="true"]:disabled {{ border-bottom-color: transparent; }}
QLineEdit[role="bank"] {{ font-size: 16px; font-weight: 650; }}
QComboBox::drop-down, QDateEdit::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow, QDateEdit::down-arrow {{ image: url("{arrow}"); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: {c.card}; border: 1px solid {c.border};
  selection-background-color: {c.info_bg}; selection-color: {c.info}; outline: 0; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {c.muted};
  border-radius: 4px; background: {c.field}; }}
QCheckBox::indicator:checked {{ background: {c.accent}; border-color: {c.accent};
  image: url("{check}"); }}
QCheckBox::indicator:focus {{ border-color: {c.accent}; }}
QCheckBox:disabled {{ color: {c.muted}; }}
QProgressBar {{ background: {c.hover}; border: none; border-radius: 4px; max-height: 8px;
  min-height: 8px; }}
QProgressBar::chunk {{ background: {c.accent}; border-radius: 4px; }}
QTableWidget {{ background: {c.card}; border: 1px solid {c.border}; border-radius: 12px;
  gridline-color: {c.border}; alternate-background-color: {c.bg}; }}
QTableWidget::item {{ padding: 6px 8px; }}
QTableWidget::item:selected {{ background: {c.info_bg}; color: {c.text}; }}
QHeaderView::section {{ background: {c.card}; color: {c.muted}; border: none;
  border-bottom: 1px solid {c.border}; padding: 8px; font-weight: 600; text-align: left; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c.border}; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {c.muted}; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {c.border}; border-radius: 4px; min-width: 32px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
  background: transparent; width: 0; height: 0; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {c.muted}; padding: 7px 12px; margin-bottom: 6px;
  border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {c.info}; border-bottom-color: {c.accent}; font-weight: 600; }}
QMenu {{ background: {c.card}; border: 1px solid {c.border}; padding: 5px; }}
QMenu::item {{ padding: 6px 26px 6px 14px; border-radius: 6px; }}
QMenu::item:selected {{ background: {c.info_bg}; color: {c.info}; }}
QMenu::item:disabled {{ color: {c.muted}; }}
QMenu::separator {{ height: 1px; background: {c.border}; margin: 5px 8px; }}
"""


class Theme:
    """Applies the palette now and again whenever the desktop switches light and dark."""

    def __init__(self, app: QApplication, cache: Path) -> None:
        self._app = app
        self._cache = cache
        self._listeners: list[Callable[[Colors], None]] = []
        app.setStyle("Fusion")
        self.colors = current()
        self.apply()
        hints: Any = QGuiApplication.styleHints()
        hints.colorSchemeChanged.connect(lambda _scheme: self.apply())

    def on_change(self, listener: Callable[[Colors], None]) -> None:
        self._listeners.append(listener)
        listener(self.colors)

    def forget(self) -> None:
        """Before the widgets that listen are deleted."""
        self._listeners.clear()

    def _image(self, name: str, color: str) -> str:
        """A style sheet can only load a picture from a file."""
        self._cache.mkdir(parents=True, exist_ok=True)
        path = self._cache / f"{name}-{color.lstrip('#')}.png"
        if not path.exists():
            icon_pixmap(name, color, 16).save(str(path))
        return path.as_posix()

    def apply(self) -> None:
        c = self.colors = current()
        self._app.setPalette(_palette(c))
        self._app.setStyleSheet(
            _sheet(c, self._image("down", c.muted), self._image("check", c.on_accent))
        )
        for listener in list(self._listeners):
            listener(c)

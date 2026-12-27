# SPDX-License-Identifier: Apache-2.0
"""The window's building blocks: cards, setting rows, switches, names that can be
edited in place, status pills, banners and the small dialogs. No app logic here."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from typing import Any, Final

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QRect,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QGuiApplication, QKeyEvent, QPainter, QPalette, QPen, QShowEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from tallyport.ui import formatting
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t

GAP: Final = 10
PAD: Final = 18
PAGE_WIDTH: Final = 860  # a page's content never gets wider than this


def plain(text: str) -> str:
    """A menu or button text without its "&" shortcut marks, for labels."""
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&")


def restyle(w: QWidget) -> None:
    """Apply the style sheet again after a dynamic property changed."""
    w.style().unpolish(w)
    w.style().polish(w)


def label(text: str = "", role: str = "", *, wrap: bool = False) -> QLabel:
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)  # names come from the bank or the user
    if role:
        w.setProperty("role", role)
    if wrap:
        w.setWordWrap(True)
        w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
    return w


def as_of(when: dt.datetime | None, now: dt.datetime) -> str:
    """How old a bank's data is."""
    if when is None:
        return t("gui.general.bank_never")
    return t("gui.general.bank_as_of", when=formatting.when(when, now))


def button(
    text: str,
    on_click: Callable[[], Any] | None = None,
    *,
    kind: str = "",
    tip: str = "",
) -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if tip:
        b.setToolTip(tip)
    if on_click is not None:
        b.clicked.connect(lambda _checked=False: on_click())
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def line() -> QFrame:
    f = QFrame()
    f.setProperty("line", True)
    return f


def clear(layout: QLayout) -> None:
    """Remove and delete everything in a layout."""
    while (item := layout.takeAt(0)) is not None:
        w = item.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif (inner := item.layout()) is not None:
            clear(inner)


def row(*parts: QWidget | int, spacing: int = GAP) -> QHBoxLayout:
    """Widgets side by side; an int is a stretch."""
    box = QHBoxLayout()
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(spacing)
    for p in parts:
        if isinstance(p, int):
            box.addStretch(p)
        else:
            box.addWidget(p)
    return box


class Card(QFrame):
    """A titled box. `body` is where the content goes; `head` takes buttons."""

    def __init__(self, title: str = "", help_text: str = "") -> None:
        super().__init__()
        self.setProperty("card", True)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(PAD, PAD - 4, PAD, PAD - 2)
        self.body.setSpacing(GAP)
        self.head = QHBoxLayout()
        self.head.setSpacing(GAP)
        self.title = title
        if title:
            self.head.addWidget(label(title, "heading"))
            self.head.addStretch(1)
            self.body.addLayout(self.head)
        if help_text:
            self.body.addWidget(label(help_text, "muted", wrap=True))


class Pill(QLabel):
    def __init__(self, text: str = "", tone: str = "muted") -> None:
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        self.set(text, tone)

    def set(self, text: str, tone: str) -> None:
        self.setText(text)
        self.setVisible(bool(text))
        if self.property("pill") != tone:
            self.setProperty("pill", tone)
            restyle(self)


class Switch(QAbstractButton):
    """An on/off switch: a check box in how it behaves and is announced."""

    WIDTH, HEIGHT = 38, 22

    def __init__(self, name: str, on: bool = False) -> None:
        super().__init__()
        self.setCheckable(True)
        self.setChecked(on)
        self.setAccessibleName(plain(name))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._at = 1.0 if on else 0.0
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(120)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.valueChanged.connect(self._moved)
        self.toggled.connect(self._toggled)

    def sizeHint(self) -> QSize:
        return QSize(self.WIDTH + 4, self.HEIGHT + 4)

    def _moved(self, value: Any) -> None:
        self._at = float(value)
        self.update()

    def _toggled(self, on: bool) -> None:
        self._slide.stop()
        if not self.isVisible():
            self._moved(1.0 if on else 0.0)
            return
        self._slide.setStartValue(self._at)
        self._slide.setEndValue(1.0 if on else 0.0)
        self._slide.start()

    def paintEvent(self, _event: Any) -> None:
        pal = self.palette()
        on = pal.color(QPalette.ColorRole.Accent)
        off = pal.color(QPalette.ColorRole.Mid)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        track = QRect(2, 2, self.WIDTH, self.HEIGHT)
        mixed = QColor(
            round(off.red() + (on.red() - off.red()) * self._at),
            round(off.green() + (on.green() - off.green()) * self._at),
            round(off.blue() + (on.blue() - off.blue()) * self._at),
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(mixed)
        p.drawRoundedRect(track, self.HEIGHT / 2, self.HEIGHT / 2)
        d = self.HEIGHT - 6
        x = track.x() + 3 + (self.WIDTH - self.HEIGHT) * self._at
        p.setBrush(pal.color(QPalette.ColorRole.HighlightedText) if self._at > 0.5 else "#FFFFFF")
        p.drawEllipse(round(x), track.y() + 3, d, d)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(pal.color(QPalette.ColorRole.Text), 1.2))
            p.drawRoundedRect(track.adjusted(-1, -1, 1, 1), self.HEIGHT / 2, self.HEIGHT / 2)
        p.end()


class NameEdit(QLineEdit):
    """A name that turns into a text field when clicked. `renamed` fires once, on
    Enter or on leaving the field, and only when the name really changed."""

    renamed = Signal(str)

    def __init__(
        self, value: str, name: str, *, allow_empty: bool = False, hint: str = "", limit: int = 60
    ) -> None:
        super().__init__(value)
        self._value = value
        self._allow_empty = allow_empty
        self.setProperty("flat", True)
        self.setMaxLength(limit)
        self.setAccessibleName(name)
        self.setToolTip(hint)
        self.setCursorPosition(0)
        self.editingFinished.connect(self._done)

    def _done(self) -> None:
        text = self.text().strip()
        if text == self._value or (not text and not self._allow_empty):
            self.setText(self._value)
            return
        self._value = text
        self.setText(text)
        self.renamed.emit(text)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and self.text() != self._value:
            self.setText(self._value)
            self.clearFocus()
            return
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clearFocus()


class Combo(QComboBox):
    """Scrolling a page must not change the choice under the pointer."""

    def wheelEvent(self, event: Any) -> None:
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class Spin(QSpinBox):
    def __init__(self, low: int, high: int, value: int) -> None:
        super().__init__()
        self.setRange(low, high)
        self.setValue(value)
        self.setKeyboardTracking(False)
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)

    def wheelEvent(self, event: Any) -> None:
        event.ignore()


class Flow(QLayout):
    """Left to right, wrapping to the next line (the sync time chips)."""

    def __init__(self, spacing: int = 8) -> None:
        super().__init__()
        self._items: list[QLayoutItem] = []
        self._gap = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._place(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._place(rect, move=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _place(self, rect: QRect, *, move: bool) -> int:
        x, y, high = rect.x(), rect.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            if x + hint.width() > rect.right() + 1 and x > rect.x():
                x, y, high = rect.x(), y + high + self._gap, 0
            if move:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._gap
            high = max(high, hint.height())
        return int(y + high - rect.y())


class SettingRow(QWidget):
    """One setting: what it is, a line of help, and its control on the right (or
    below, for wide ones). `words` is what the search looks through."""

    def __init__(
        self,
        title: str,
        help_text: str = "",
        control: QWidget | QLayout | None = None,
        *,
        below: bool = False,
    ) -> None:
        super().__init__()
        self.words = f"{title} {help_text}".casefold()
        self.rule: QWidget | None = None  # the line above it, if it isn't the first
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = label(title, wrap=True)
        self.title.setVisible(bool(title))
        text.addWidget(self.title)
        self.help = label(help_text, "muted", wrap=True)
        self.help.setVisible(bool(help_text))
        text.addWidget(self.help)
        outer = QVBoxLayout(self) if below else QHBoxLayout(self)
        self.outer = outer
        outer.setContentsMargins(0, 6, 0, 6)
        outer.setSpacing(GAP if below else 24)
        outer.addLayout(text, 1)
        if isinstance(control, QWidget):
            outer.addWidget(
                control, 0, Qt.AlignmentFlag.AlignVCenter if not below else Qt.AlignmentFlag(0)
            )
        elif control is not None:
            outer.addLayout(control)

    def set_help(self, text: str) -> None:
        self.help.setText(text)
        self.help.setVisible(bool(text))


class Banner(QFrame):
    """A message inside the window: what happened, and the buttons that help."""

    closed = Signal()

    def __init__(
        self,
        text: str,
        tone: str = "info",
        *,
        title: str = "",
        actions: Sequence[QPushButton] = (),
        closable: bool = False,
    ) -> None:
        super().__init__()
        self.setProperty("banner", tone)
        box = QHBoxLayout(self)
        box.setContentsMargins(16, 11, 10, 11)
        box.setSpacing(GAP)
        words = QVBoxLayout()
        words.setSpacing(2)
        if title:
            words.addWidget(label(title, "heading", wrap=True))
        self.text = label(text, wrap=True)
        words.addWidget(self.text)
        box.addLayout(words, 1)
        for b in actions:
            box.addWidget(b)
        if closable:
            box.addWidget(button(t("gui.dismiss"), self.closed.emit, kind="link"))


class Page(QScrollArea):
    """A scrolling page with a title line; the content keeps a readable width."""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("page")
        outer = QHBoxLayout(inner)
        outer.setContentsMargins(28, 24, 28, 28)
        column = QWidget()
        column.setMaximumWidth(PAGE_WIDTH)
        column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        outer.addWidget(column, 100)
        outer.addStretch(1)
        self.body = QVBoxLayout(column)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(14)
        self.head = QHBoxLayout()
        self.head.setSpacing(GAP)
        self.head.addWidget(label(title, "title"))
        self.head.addStretch(1)
        self.body.addLayout(self.head)
        self.setWidget(inner)


class SavedHint(QLabel):
    """A quiet "Saved" that goes away by itself."""

    def __init__(self) -> None:
        super().__init__("")
        self.setProperty("role", "saved")
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.clear)

    def show_saved(self) -> None:
        self.setText(t("gui.saved"))
        self._timer.start(2500)


# --- dialogs ----------------------------------------------------------------------------


def copy_to_clipboard(text: str) -> None:
    if text:
        QGuiApplication.clipboard().setText(text)


class Dialog(QDialog):
    """A dialog with a heading, a body and a row of buttons."""

    def __init__(self, parent: QWidget | None, title: str, *, width: int = 480) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("window.title"))
        self.setMinimumWidth(width)
        self.resize(width, 0)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)  # `fit` does it
        root.setSpacing(14)
        self.heading = label(title, "headline", wrap=True)
        self.heading.setVisible(bool(title))
        root.addWidget(self.heading)
        self.body = QVBoxLayout()
        self.body.setSpacing(GAP)
        root.addLayout(self.body, 1)
        self.problem = label("", wrap=True)
        self.problem.setProperty("pill", "error")
        self.problem.hide()
        root.addWidget(self.problem)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(GAP)
        self.buttons.addStretch(1)
        root.addLayout(self.buttons)

    def showEvent(self, event: QShowEvent) -> None:
        if not event.spontaneous():
            self.fit()
        super().showEvent(event)

    def fit(self) -> None:
        """As high as its texts need at this width; Qt's own guess leaves holes."""
        box = self.layout()
        if box is None:
            return
        width = max(self.minimumWidth(), self.sizeHint().width(), self.width())
        # Without a text that wraps, the layout has one height for every width.
        wraps = box.hasHeightForWidth()
        height = box.totalHeightForWidth(width) if wraps else box.totalSizeHint().height()
        self.resize(width, max(self.minimumHeight(), height))

    def add_text(self, text: str, role: str = "") -> QLabel:
        w = label(text, role, wrap=True)
        self.body.addWidget(w)
        return w

    def add_button(
        self, text: str, on_click: Callable[[], Any], *, kind: str = "", default: bool = False
    ) -> QPushButton:
        b = button(text, on_click, kind=kind)
        b.setAutoDefault(default)
        b.setDefault(default)
        self.buttons.addWidget(b)
        return b

    def show_problem(self, text: str) -> None:
        """Say what is wrong inside the dialog, next to what the user typed."""
        self.problem.setText(text)
        self.problem.setVisible(bool(text))
        if self.isVisible():
            self.fit()

    def add_field(self, title: str, field: QWidget) -> None:
        """A label above its field; the label's "&" letter jumps to the field."""
        w = QLabel(title)
        w.setBuddy(field)
        field.setAccessibleName(plain(title).rstrip(":"))
        self.body.addWidget(w)
        self.body.addWidget(field)

    def ask(self) -> bool:
        return bool(self.exec() == QDialog.DialogCode.Accepted)


def show_message(parent: QWidget | None, msg: UserMessage) -> None:
    dlg = Dialog(parent, "", width=420)
    dlg.add_text(msg.body)
    if msg.details:
        dlg.add_button(t("button.copy_details"), lambda: copy_to_clipboard(msg.details))
    dlg.add_button(t("button.ok"), dlg.accept, kind="primary", default=True)
    dlg.exec()


def confirm(
    parent: QWidget | None,
    title: str,
    text: str,
    yes: str,
    *,
    danger: bool = False,
    extra: QWidget | None = None,
    no: str = "",
) -> bool:
    """A question with two named answers. Cancel is the default for anything that
    can't be undone."""
    dlg = Dialog(parent, title)
    for part in text.split("\n\n"):
        dlg.add_text(part)
    if extra is not None:
        dlg.body.addWidget(extra)
    cancel = dlg.add_button(no or t("button.cancel"), dlg.reject, default=danger)
    dlg.add_button(yes, dlg.accept, kind="destroy" if danger else "primary", default=not danger)
    if danger:
        cancel.setFocus()
    return dlg.ask()


def confirm_option(
    parent: QWidget | None,
    title: str,
    text: str,
    yes: str,
    option: str,
    option_help: str,
    *,
    checked: bool,
) -> bool | None:
    """`confirm` with one tick box. None: cancelled; else whether the box was ticked."""
    holder = QWidget()
    box = QVBoxLayout(holder)
    box.setContentsMargins(0, 4, 0, 0)
    box.setSpacing(2)
    tick = QCheckBox(option)
    tick.setChecked(checked)
    box.addWidget(tick)
    box.addWidget(label(option_help, "muted", wrap=True))
    if not confirm(parent, title, text, yes, danger=True, extra=holder):
        return None
    return bool(tick.isChecked())


def ask_text(parent: QWidget | None, prompt: str, value: str = "", limit: int = 60) -> str | None:
    dlg = Dialog(parent, "", width=380)
    field = QLineEdit(value)
    field.setMaxLength(limit)
    dlg.add_field(prompt, field)
    dlg.add_button(t("button.cancel"), dlg.reject)
    ok = dlg.add_button(t("button.ok"), dlg.accept, kind="primary", default=True)
    ok.setEnabled(bool(value.strip()))
    field.textChanged.connect(lambda text: ok.setEnabled(bool(text.strip())))
    field.selectAll()
    return field.text().strip() if dlg.ask() else None


__all__ = [
    "GAP",
    "Banner",
    "Card",
    "Combo",
    "Dialog",
    "Flow",
    "NameEdit",
    "Page",
    "Pill",
    "SavedHint",
    "SettingRow",
    "Spin",
    "Switch",
    "as_of",
    "ask_text",
    "button",
    "clear",
    "confirm",
    "confirm_option",
    "copy_to_clipboard",
    "label",
    "line",
    "plain",
    "restyle",
    "row",
    "show_message",
]

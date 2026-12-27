# SPDX-License-Identifier: Apache-2.0
"""The sync times as chips: click one to remove it, pick a time to add one."""

from __future__ import annotations

from collections.abc import Sequence
from functools import partial
from typing import Final

from PySide6.QtCore import QTime, Signal
from PySide6.QtWidgets import QTimeEdit, QVBoxLayout, QWidget

from tallyport.gui.widgets import Flow, button, clear, row
from tallyport.ui.glossary import t

FORMAT: Final = "HH:mm"


class TimesEdit(QWidget):
    changed = Signal(list)

    def __init__(self, times: Sequence[str] = ()) -> None:
        super().__init__()
        self.times: list[str] = []
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        holder = QWidget()
        self.chips = Flow()
        holder.setLayout(self.chips)
        box.addWidget(holder)
        self.time = QTimeEdit(QTime(9, 0))
        self.time.setDisplayFormat(FORMAT)
        self.time.setAccessibleName(t("gui.settings.add_time"))
        self.time.setButtonSymbols(QTimeEdit.ButtonSymbols.NoButtons)
        box.addLayout(row(self.time, button(t("gui.settings.add_time"), self._add), 1))
        self.set_times(times)

    def set_times(self, times: Sequence[str]) -> None:
        """Show these; says nothing to anyone."""
        self.times = sorted(set(times))
        clear(self.chips)
        for value in self.times:
            tip = (
                t("gui.settings.remove_time", time=value)
                if len(self.times) > 1
                else t("gui.settings.last_time")
            )
            chip = button(f"{value}  \u00d7", partial(self._remove, value), kind="chip", tip=tip)
            chip.setAccessibleName(tip)
            chip.setEnabled(len(self.times) > 1)
            self.chips.addWidget(chip)

    def _add(self) -> None:
        value = self.time.time().toString(FORMAT)
        if value not in self.times:
            self.set_times([*self.times, value])
            self.changed.emit(list(self.times))

    def _remove(self, value: str) -> None:
        self.set_times([x for x in self.times if x != value])
        self.changed.emit(list(self.times))

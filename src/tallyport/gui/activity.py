# SPDX-License-Identifier: Apache-2.0
"""The Activity tab: the sync log newest first, filterable by bank and result,
with Copy details, Export diagnostics and the selected row's explanation (F9, F28)."""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from tallyport.gui.widgets import Combo, Page, button, copy_to_clipboard, label, plain, row
from tallyport.ui import activity as model
from tallyport.ui import diagnostics
from tallyport.ui.activity import ActivityRow, ResultFilter
from tallyport.ui.controller import TrayController
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t

log = logging.getLogger(__name__)

MIN_TABLE_HEIGHT: Final = 360
_COLUMNS: Final = (
    ("activity.col_when", 150),
    ("activity.col_bank", 140),
    ("activity.col_what", 360),
)


def export_diagnostics(parent: QWidget, c: TrayController) -> None:
    start = Path.home() / "Documents"  # glossary: ok (folder name)
    name = diagnostics.file_name(dt.datetime.now(dt.UTC))
    path, _filter = QFileDialog.getSaveFileName(parent, t("activity.export"), str(start / name))
    if not path:
        return
    s = c.s
    try:
        written = diagnostics.export(
            Path(path),
            conn=s.data.conn,
            log_dir=s.log_dir,
            versions=s.versions,
            scrubber=s.scrubber,
        )
    except OSError:
        log.exception("could not write diagnostics")
        c.tell(UserMessage(t("diagnostics.failed"), "", "DIAGNOSTICS_WRITE"))
        return
    c.tell(UserMessage(t("diagnostics.done", path=str(written)), "", is_error=False))


class ActivityPage(Page):
    tab = "activity"

    def __init__(self, c: TrayController) -> None:
        super().__init__(t("tab.activity"))
        self.c = c
        self.rows: list[ActivityRow] = []
        self.shown: list[ActivityRow] = []
        self._banks: list[tuple[str, str]] = []
        self._results = model.result_choices()
        self.bank = Combo()
        self.result_box = Combo()
        self.result_box.addItems([text for _, text in self._results])
        self.bank.currentIndexChanged.connect(lambda _index: self._fill())
        self.result_box.currentIndexChanged.connect(lambda _index: self._fill())
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels([t(key) for key, _width in _COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for col, (_key, width) in enumerate(_COLUMNS):
            self.table.setColumnWidth(col, width)
        self.table.setMinimumHeight(MIN_TABLE_HEIGHT)
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.empty = label(t("activity.empty"), "muted", wrap=True)
        self.explain = label("", wrap=True)
        self.copy = button(t("activity.copy"), self._on_copy)
        self.export = button(t("activity.export"), lambda: export_diagnostics(self, self.c))
        self.body.addLayout(
            row(
                label(plain(t("activity.bank_filter"))),
                self.bank,
                label(plain(t("activity.result_filter"))),
                self.result_box,
                1,
            )
        )
        self.body.addWidget(self.table, 1)
        self.body.addWidget(self.empty)
        self.body.addWidget(self.explain)
        self.body.addLayout(row(self.copy, self.export, 1))
        self.refresh()

    def refresh(self) -> None:
        now = dt.datetime.now(dt.UTC)
        try:
            self.rows = model.load_rows(self.c.s.data, self.c.status, now)
        except Exception:
            log.exception("could not read the sync log")
            self.rows = []
        keep = (
            self._banks[self.bank.currentIndex()][0]
            if self._banks and self.bank.currentIndex() >= 0
            else ""
        )
        current = self._current()
        self._banks = model.bank_choices(self.c.status)
        self.bank.clear()
        self.bank.addItems([text for _, text in self._banks])
        ids = [cid for cid, _ in self._banks]
        self.bank.setCurrentIndex(ids.index(keep) if keep in ids else 0)
        self._fill(current)

    def progress_changed(self) -> None:
        pass

    def _fill(self, selected: ActivityRow | None = None) -> None:
        cid = self._banks[max(0, self.bank.currentIndex())][0] if self._banks else ""
        res = self._results[max(0, self.result_box.currentIndex())][0]
        self.shown = model.filter_rows(self.rows, cid, ResultFilter(res))
        self.table.setRowCount(len(self.shown))
        for i, r in enumerate(self.shown):
            for col, text in enumerate((r.when_text, r.bank, r.text)):
                self.table.setItem(i, col, QTableWidgetItem(text))
        self.table.setVisible(bool(self.shown))
        self.empty.setVisible(not self.shown)
        if selected is not None and selected in self.shown:
            self.table.selectRow(self.shown.index(selected))
        else:
            self.table.clearSelection()
        self._on_selection()

    def _current(self) -> ActivityRow | None:
        items = self.table.selectedItems()
        if not items:
            return None
        i = items[0].row()
        return self.shown[i] if 0 <= i < len(self.shown) else None

    def _on_selection(self) -> None:
        current = self._current()
        msg = current.message() if current is not None else None
        self.explain.setText(msg.body if msg is not None else "")
        self.explain.setVisible(msg is not None)
        self.copy.setEnabled(current is not None and bool(current.details))

    def _on_copy(self) -> None:
        current = self._current()
        if current is not None:
            copy_to_clipboard(current.details)

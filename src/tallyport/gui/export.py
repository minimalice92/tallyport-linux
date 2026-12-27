# SPDX-License-Identifier: Apache-2.0
"""Export to CSV (F10) as a Qt dialog: the view, optional From and To dates and the
destination file, over the same csvexport model the wx dialog uses."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDateEdit,
    QFileDialog,
    QLineEdit,
    QWidget,
)

from tallyport.gui.widgets import Combo, Dialog, button, label, plain, row, show_message
from tallyport.ui import csvexport as model
from tallyport.ui.errors import UserMessage
from tallyport.ui.glossary import t
from tallyport.ui.services import Services


class ExportDialog(Dialog):
    """Pick a view and up to two dates, choose the file, and export on this thread."""

    def __init__(self, parent: QWidget | None, s: Services) -> None:
        super().__init__(parent, t("export.title"))
        self._parent = parent
        self.s = s
        assert s.csv is not None
        self.csv = s.csv
        try:
            views = self.csv.views()
        except Exception:
            views = []
        self.choices: list[tuple[str, str]] = model.view_choices(views)
        start, end = model.default_range(s.settings, dt.date.today())
        self.add_text(t("export.intro"), "muted")
        self.view = Combo()
        for _view, name in self.choices:
            self.view.addItem(name)
        self.view.setCurrentIndex(0 if self.choices else -1)
        self.add_field(plain(t("export.view")), self.view)
        self.start_box = QCheckBox(plain(t("export.from")))
        self.end_box = QCheckBox(plain(t("export.to")))
        self.start_box.setAccessibleName(plain(t("export.from")).rstrip(":"))
        self.end_box.setAccessibleName(plain(t("export.to")).rstrip(":"))
        self.start = self._date_edit(start, self.start_box)
        self.end = self._date_edit(end, self.end_box)
        self.body.addLayout(row(self.start_box, self.start, 1))
        self.body.addLayout(row(self.end_box, self.end, 1))
        self.body.addWidget(label(t("export.range_hint"), "muted", wrap=True))
        self.dest = QLineEdit(str(model.default_folder(s.settings) / "export.csv"))
        browse = button(t("options.browse"), self._browse)
        self.body.addLayout(row(label(plain(t("export.file"))), self.dest, browse))
        self.add_button(t("button.cancel"), self.reject)
        self.add_button(t("export.run"), self._run, kind="primary", default=True)
        self.view.currentIndexChanged.connect(lambda _index: self._suggest())
        self._suggest()

    def _date_edit(self, value: dt.date, box: QCheckBox) -> QDateEdit:
        box.setChecked(True)
        edit = QDateEdit(QDate(value.year, value.month, value.day))
        edit.setCalendarPopup(True)
        box.toggled.connect(edit.setEnabled)
        return edit

    def _request(self) -> model.ExportRequest:
        view = self.choices[self.view.currentIndex()][0] if self.choices else ""
        start: Any = self.start.date().toPython() if self.start_box.isChecked() else None
        end: Any = self.end.date().toPython() if self.end_box.isChecked() else None
        return model.ExportRequest(view, start, end, Path(self.dest.text()))

    def _suggest(self) -> None:
        req = self._request()
        if req.view:
            folder = Path(self.dest.text()).parent
            self.dest.setText(str(folder / model.suggested_name(req.view, req.start, req.end)))

    def _browse(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self, t("export.title"), self.dest.text(), "*.csv"
        )
        if path:
            self.dest.setText(path)

    def _run(self) -> None:
        req = self._request()
        problems = req.problems()
        if problems:
            self.show_problem(problems[0])
            return
        if not req.view:
            show_message(self._parent, UserMessage(t("export.no_data"), "", is_error=False))
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            msg = self.csv.run(req)
        finally:
            QApplication.restoreOverrideCursor()
        show_message(self._parent, msg)
        if not msg.is_error:
            self.accept()

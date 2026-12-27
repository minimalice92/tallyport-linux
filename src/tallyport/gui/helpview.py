# SPDX-License-Identifier: Apache-2.0
"""Help window: How to use and What's next from the user guide, plus the release
notes. External links open in the default browser; one Help window at a time."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QTextBrowser, QWidget

from tallyport.contracts.services import ReleaseInfo
from tallyport.gui.about import AboutDialog
from tallyport.gui.activity import export_diagnostics
from tallyport.gui.widgets import Combo, Dialog, button, row
from tallyport.ui import helpdoc
from tallyport.ui.controller import TrayController
from tallyport.ui.glossary import t

TOPICS = tuple(helpdoc.SECTIONS)
MIN_SIZE = (640, 520)

_help: HelpDialog | None = None


class HelpDialog(Dialog):
    def __init__(
        self, parent: QWidget | None, controller: TrayController, topic: str = TOPICS[0]
    ) -> None:
        super().__init__(parent, "", width=MIN_SIZE[0])
        self.setWindowTitle(t("help.title"))
        self.setMinimumSize(*MIN_SIZE)
        self.c = controller
        self.topic = Combo()
        self.topic.addItems([t(f"help.{key}") for key in TOPICS])
        self.topic.setCurrentIndex(TOPICS.index(topic) if topic in TOPICS else 0)
        self.topic.currentIndexChanged.connect(lambda _index: self._show())
        diag = button(t("activity.export"), lambda: export_diagnostics(self, self.c))
        about_btn = button(t("help.about"), self._about)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        self.body.addLayout(row(self.topic, diag, about_btn, 1))
        self.body.addWidget(self.view, 1)
        self.add_button(t("button.close"), self.close, default=True)
        self._show()

    def _about(self) -> None:
        AboutDialog(self, self.c.s).show()

    def _show(self) -> None:
        self.view.setHtml(helpdoc.help_page(TOPICS[max(0, self.topic.currentIndex())]))


def show_help(parent: QWidget | None, c: TrayController, topic: str = "how_to_use") -> None:
    global _help
    if _help is not None:
        _help.raise_()
        _help.activateWindow()
        return
    _help = HelpDialog(parent, c, topic)
    _help.finished.connect(lambda _result: _close_help())
    _help.show()


def _close_help() -> None:
    global _help
    _help = None


def show_notes(
    parent: QWidget | None, release: ReleaseInfo, start_update: Callable[[], object]
) -> None:
    """What's new: the release notes (Markdown) rendered like Help; links open in
    the browser. Download here starts the same verified download as on the tab."""
    dlg = Dialog(parent, "", width=MIN_SIZE[0])
    dlg.setWindowTitle(t("update.notes_title", version=release.version))
    view = QTextBrowser()
    view.setOpenExternalLinks(True)
    view.setHtml(helpdoc.to_html(release.notes_markdown or t("update.no_notes")))
    dlg.body.addWidget(view, 1)

    def download() -> None:
        dlg.accept()
        start_update()

    dlg.add_button(t("update.download"), download)
    dlg.add_button(t("button.close"), dlg.accept, default=True)
    dlg.exec()

"""Tabellenkopf mit einer Filterzeile unter den Spaltenüberschriften."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHeaderView, QLineEdit

HELP = ("Filtert diese Spalte (Groß-/Kleinschreibung egal).\n"
        "Text = enthält · !Text = enthält nicht · (leer) = Feld ist leer\n"
        "Bei Zahlen auch <1990, >2000, =1975")


class FilterHeader(QHeaderView):
    filterChanged = Signal(int, str)

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.editors: list[QLineEdit] = []
        self._pad = 4
        self.setSectionsClickable(True)
        self.setSectionsMovable(False)
        self.setSortIndicatorShown(True)
        self.setHighlightSections(False)
        self.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.sectionResized.connect(lambda *_: self.adjust_editors())

    def set_filter_columns(self, count: int, enabled: set[int] | None = None):
        for e in self.editors:
            e.deleteLater()
        self.editors = []
        for i in range(count):
            e = QLineEdit(self)
            e.setPlaceholderText("Filter …")
            e.setClearButtonEnabled(True)
            e.setToolTip(HELP)
            e.setStyleSheet("QLineEdit { font-size: 8pt; padding: 0 2px; }")
            if enabled is not None and i not in enabled:
                e.setEnabled(False)
                e.setPlaceholderText("")
            e.textChanged.connect(lambda text, col=i: self.filterChanged.emit(col, text))
            e.show()
            self.editors.append(e)
        self.updateGeometries()

    def clear_filters(self):
        for e in self.editors:
            e.clear()

    def _editor_height(self) -> int:
        return self.editors[0].sizeHint().height() if self.editors else 0

    def sizeHint(self):
        s = super().sizeHint()
        if self.editors:
            s.setHeight(s.height() + self._editor_height() + self._pad)
        return s

    def updateGeometries(self):
        if self.editors:
            self.setViewportMargins(0, 0, 0, self._editor_height() + self._pad)
        else:
            self.setViewportMargins(0, 0, 0, 0)
        super().updateGeometries()
        self.adjust_editors()

    def adjust_editors(self):
        if not self.editors:
            return
        h = self._editor_height()
        y = self.height() - h - self._pad // 2
        for i, e in enumerate(self.editors):
            if self.isSectionHidden(i):
                e.hide()
                continue
            e.show()
            e.setGeometry(self.sectionViewportPosition(i) + 1, y, max(self.sectionSize(i) - 2, 0), h)

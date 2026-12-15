"""Hauptfenster mit Übersicht, Zählliste und Cover-Vorschau (ab 0.6)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

from .covers import CoverCache
from .main_window import MainWindow
from .models import cover_key
from .overview import CountsDialog, OverviewDialog


class Workbench(MainWindow):
    def __init__(self):
        self.covers = None
        super().__init__()
        self.covers = CoverCache(160, self)
        self.model.covers = self.covers
        self.covers.changed.connect(self.covers_loaded)

        self.overview_btn = QPushButton("Übersicht …")
        self.overview_btn.setToolTip("Zahlen zur Sammlung: fehlende Angaben, Formate, Ordner, "
                                     "größte/kleinste Dateien, leere Ordner")
        self.overview_btn.clicked.connect(self.open_overview)
        self.counts_btn = QPushButton("Zählliste …")
        self.counts_btn.setToolTip("Alle Interpreten, Alben, Genres … mit Anzahl – umbenennen wirkt "
                                   "auf alle Titel")
        self.counts_btn.clicked.connect(self.open_counts)
        self._insert_after(self.year_btn, [self.overview_btn, self.counts_btn])
        self._sync_buttons()

    # ---------------------------------------------------------------- Aufbau
    def _insert_after(self, anchor, widgets):
        lay = self.centralWidget().layout()
        for i in range(lay.count()):
            row = lay.itemAt(i).layout()
            if row is not None and row.indexOf(anchor) >= 0:
                pos = row.indexOf(anchor)
                for n, w in enumerate(widgets, 1):
                    row.insertWidget(pos + n, w)
                return

    def _sync_buttons(self, busy: bool = False):
        for b in (getattr(self, "overview_btn", None), getattr(self, "counts_btn", None)):
            if b is not None:
                b.setEnabled(not busy and self.plan is not None)

    def _clear_covers(self):
        if self.covers is not None:
            self.covers.clear_queue()
            self.covers.images.clear()
            self.covers.pixmaps.clear()

    # ---------------------------------------------------------------- Erweiterungen
    def busy(self, on: bool, text: str = ""):
        super().busy(on, text)
        self._sync_buttons(on)

    def replan(self):
        super().replan()
        self._sync_buttons()

    def on_scanned(self, result):
        self._clear_covers()
        super().on_scanned(result)
        self._sync_buttons()

    def on_executed(self, run_id, move, copy=False):
        super().on_executed(run_id, move, copy)
        self._clear_covers()
        self._sync_buttons()

    def selection_changed(self, *args):
        super().selection_changed(*args)
        self.update_panel_cover()

    def update_panel_cover(self):
        if self.covers is None:
            return
        items = self.selected_items()
        if not items:
            self.panel.show_cover(None, visible=False)
            return
        it = items[0]
        self.panel.show_cover(self.covers.get(cover_key(it), it.track.src, 160))

    def covers_loaded(self):
        """Nachgeladene Cover anzeigen (Tabelle und Seitenleiste)."""
        if self.plan:
            self.table.viewport().update()
            self.update_panel_cover()

    def set_column_filter(self, col: int, text: str):
        self.filter_header.editors[col].setText(text)

    def open_overview(self):
        if not self.scan_result:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            d = OverviewDialog(self.scan_result, self.plan, self.set_column_filter, self)
        finally:
            QApplication.restoreOverrideCursor()
        d.exec()

    def open_counts(self):
        if self.plan:
            CountsDialog(self, self.set_column_filter, self).exec()

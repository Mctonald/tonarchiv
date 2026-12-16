"""Hauptfenster mit Übersicht, Zählliste und Cover-Vorschau (ab 0.6)."""
from __future__ import annotations

from collections import Counter

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPushButton, QTabWidget,
                               QVBoxLayout, QWidget)

from ..planner import change_list

from .covers import CoverCache
from .main_window import MainWindow
from .models import CHANGE_COLOR, FIELD_LABEL, HAND_COLOR, ONLINE_COLOR, cover_key
from .overview import CountsDialog, OverviewDialog, _table


def _chip(color: str, text: str) -> str:
    return (f"<span style='background:{color}; color:#000'>&nbsp;&nbsp;&nbsp;&nbsp;</span>"
            f"&nbsp;{text}")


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
        self._build_info_row()
        for b in self.findChildren(QPushButton):
            if b.text() == "Filter leeren":
                b.setToolTip("Suche, Spaltenfilter und Ansicht zurücksetzen (alle Titel zeigen)")
                b.clicked.connect(self.show_all)
        # „Tag-Änderungen“ direkt hinter den Status rücken, damit sie ohne Scrollen sichtbar sind
        head = self.table.horizontalHeader()
        head.moveSection(head.visualIndex(10), 1)
        head.resizeSection(10, 320)
        for sig in (self.proxy.modelReset, self.proxy.layoutChanged, self.proxy.rowsInserted,
                    self.proxy.rowsRemoved):
            sig.connect(self.update_shown)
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

    def _build_info_row(self):
        row = QHBoxLayout()
        self.shown_label = QLabel("")
        self.shown_label.setTextFormat(Qt.RichText)
        row.addWidget(self.shown_label)
        self.show_all_btn = QPushButton("Alle Titel anzeigen")
        self.show_all_btn.clicked.connect(self.show_all)
        self.show_all_btn.hide()
        row.addWidget(self.show_all_btn)
        row.addStretch()
        legend = QLabel("Farben: " + "&nbsp;&nbsp; ".join([
            _chip(CHANGE_COLOR, "wird geändert"),
            _chip(ONLINE_COLOR, "aus dem Netz (MusicBrainz)"),
            _chip(HAND_COLOR, "von Hand"),
        ]) + "&nbsp;&nbsp; · Maus auf eine Zelle: bisher → neu")
        legend.setTextFormat(Qt.RichText)
        row.addWidget(legend)
        lay = self.centralWidget().layout()
        for i in range(lay.count()):
            r = lay.itemAt(i).layout()
            if r is not None and r.indexOf(self.summary) >= 0:
                lay.insertLayout(i + 1, row)
                return
        lay.addLayout(row)

    def show_all(self):
        """Ansicht „Alle“, keine Suche, keine Spaltenfilter."""
        self.search.clear()
        self.filter_header.clear_filters()
        if self.view_combo.currentIndex() != 0:
            self.view_combo.setCurrentIndex(0)

    def update_shown(self, *args):
        if not hasattr(self, "shown_label"):
            return
        total = self.model.rowCount()
        shown = self.proxy.rowCount()
        if not total:
            self.shown_label.setText("")
            self.show_all_btn.hide()
            return
        filtered = shown < total
        view = self.view_combo.currentText()
        if shown == 0:
            self.shown_label.setText(
                f"<span style='color:#c62828'><b>Keine Titel in dieser Auswahl</b> "
                f"(Ansicht „{view}“, Suche oder Spaltenfilter) – {total} Titel sind ausgeblendet.</span>")
        elif filtered:
            self.shown_label.setText(f"Angezeigt: <b>{shown}</b> von {total} (Ansicht „{view}“)")
        else:
            self.shown_label.setText(f"Angezeigt: alle {total} Titel")
        self.show_all_btn.setVisible(filtered)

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
        self.update_shown()

    def on_scanned(self, result):
        self._clear_covers()
        super().on_scanned(result)
        self.show_all()          # nach neuem Einlesen immer alle Titel zeigen
        self._sync_buttons()
        self.update_shown()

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
            self._add_changes_tab(d)
        finally:
            QApplication.restoreOverrideCursor()
        d.exec()

    def open_counts(self):
        if self.plan:
            CountsDialog(self, self.set_column_filter, self).exec()

    def _add_changes_tab(self, dialog):
        """Reiter „Geplante Änderungen“: was würde das Programm tun, und woher stammen die Werte?"""
        tabs = dialog.findChild(QTabWidget)
        if tabs is None or not self.plan:
            return
        per = Counter()
        for it in self.plan.items:
            for f, _old, _new, src in change_list(it):
                per[(FIELD_LABEL.get(f, f), src)] += 1
        moved = sum(1 for it in self.plan.items if it.changed_path and it.kind != "skip")
        rows = [["Neuer Speicherort (Datei wird einsortiert)", "Ordnerstruktur", moved]]
        rows += [[f, src, n] for (f, src), n in sorted(per.items(), key=lambda x: -x[1])]
        w = QWidget()
        lay = QVBoxLayout(w)
        info = QLabel("Das würde beim Einsortieren passieren. Herkunft „MusicBrainz (online)“ = aus "
                      "dem Netz nachgeschlagen. Einzelheiten je Titel: Spalte "
                      "„Tag-Änderungen (bisher → neu)“ oder Ansicht „Mit Tag-Änderungen“.")
        info.setWordWrap(True)
        lay.addWidget(info)
        table = _table(["Was", "Herkunft", "Titel"], rows, numeric={2})
        table.sortItems(2, Qt.DescendingOrder)
        lay.addWidget(table)
        tabs.insertTab(0, w, "Geplante Änderungen")
        tabs.setCurrentIndex(0)

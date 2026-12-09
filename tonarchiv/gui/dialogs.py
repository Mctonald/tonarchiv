"""Verlauf der Läufe mit Rückgängig-Funktion."""
from __future__ import annotations

import datetime as dt

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from ..executor import Journal

RUN_STATE = {"laeuft": "läuft", "fertig": "fertig", "abgebrochen": "abgebrochen",
             "zurueckgesetzt": "zurückgesetzt", "teilweise zurueckgesetzt": "teilweise zurückgesetzt"}


MODE_LABEL = {"verschieben": "Verschoben", "kopieren": "Kopiert", "tags": "Nur Tags"}


class HistoryDialog(QDialog):
    """Liste der Läufe; ein Lauf kann komplett rückgängig gemacht werden."""

    def __init__(self, journal: Journal, undo_callback, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Verlauf")
        self.resize(900, 420)
        self.journal = journal
        self.undo_callback = undo_callback
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Datum", "Art", "Quelle", "Ziel", "Dateien", "Fehler",
                                              "Zustand"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        self.details_btn = QPushButton("Details …")
        self.undo_btn = QPushButton("Lauf rückgängig machen")
        close = QPushButton("Schließen")
        row.addWidget(self.details_btn)
        row.addStretch()
        row.addWidget(self.undo_btn)
        row.addWidget(close)
        lay.addLayout(row)
        self.details_btn.clicked.connect(self.details)
        self.undo_btn.clicked.connect(self.undo)
        close.clicked.connect(self.accept)
        self.refresh()

    def refresh(self):
        self.runs = self.journal.runs()
        self.table.setRowCount(len(self.runs))
        for r, run in enumerate(self.runs):
            vals = [dt.datetime.fromtimestamp(run.started).strftime("%d.%m.%Y %H:%M"),
                    MODE_LABEL.get(run.mode, run.mode), run.source, run.target,
                    str(run.moved), str(run.errors),
                    RUN_STATE.get(run.state, run.state)]
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(v))

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.runs[rows[0].row()] if rows else None

    def details(self):
        run = self._selected()
        if not run:
            return
        ops = self.journal.execute("SELECT src, dst, state, error FROM ops WHERE run_id=? ORDER BY seq",
                                   (run.id,)).fetchall()
        d = QDialog(self)
        d.setWindowTitle(f"Lauf vom {dt.datetime.fromtimestamp(run.started):%d.%m.%Y %H:%M}")
        d.resize(1000, 500)
        v = QVBoxLayout(d)
        t = QTableWidget(len(ops), 4)
        t.setHorizontalHeaderLabels(["Bisher", "Neu", "Zustand", "Fehler"])
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for r, op in enumerate(ops):
            for c, val in enumerate(op):
                t.setItem(r, c, QTableWidgetItem(val or ""))
        v.addWidget(t)
        d.exec()

    def undo(self):
        run = self._selected()
        if not run:
            return
        if run.state == "zurueckgesetzt":
            QMessageBox.information(self, "Verlauf", "Dieser Lauf wurde bereits zurückgesetzt.")
            return
        later = [r for r in self.runs if r.id > run.id and r.state != "zurueckgesetzt"]
        if later:
            QMessageBox.warning(self, "Verlauf", "Bitte zuerst die späteren Läufe zurücksetzen "
                                "(neueste zuerst).")
            return
        question = {
            "kopieren": f"Die {run.moved} Kopien dieses Laufs wieder löschen? Die bisherige Sammlung "
                        "war nicht betroffen.",
            "tags": f"Die alten Tags in den {run.moved} Dateien dieses Laufs wiederherstellen?",
        }.get(run.mode, f"Alle {run.moved} Dateien dieses Laufs an ihren alten Ort "
                        "zurückverschieben und ihre alten Tags wiederherstellen?")
        question += ("\n\nDateien, die seit dem Lauf verändert wurden, bleiben unangetastet und "
                     "werden gemeldet.")
        if QMessageBox.question(self, "Rückgängig machen", question) != QMessageBox.Yes:
            return
        self.undo_callback(run.id, self.refresh)

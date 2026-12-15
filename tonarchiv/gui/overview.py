"""Übersicht über die eingelesene Sammlung und Zählliste mit Umbenennen."""
from __future__ import annotations

import os
from collections import Counter, defaultdict
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from .. import parse
from ..planner import CHECK, DUPLICATE, OK, STATUS_LABEL, UNCHANGED, UNKNOWN
from ..similar import field_values

MB, GB = 1024 ** 2, 1024 ** 3


def _size(b: float) -> str:
    return (f"{b / GB:.1f} GB" if b >= GB else f"{b / MB:.1f} MB").replace(".", ",")


def _duration(sec: float) -> str:
    h = int(sec // 3600)
    return f"{h // 24} Tage {h % 24} Std." if h >= 48 else f"{h} Std. {int(sec % 3600 // 60)} Min."


class _NumItem(QTableWidgetItem):
    """Sortiert nach Zahl statt nach Text."""

    def __init__(self, text: str, value: float):
        super().__init__(text)
        self.value = value
        self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def __lt__(self, other):
        return self.value < getattr(other, "value", 0)


def _table(headers: list[str], rows: list[list], numeric: set[int] = frozenset(),
           sortable: bool = True) -> QTableWidget:
    t = QTableWidget(len(rows), len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setAlternatingRowColors(True)
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if isinstance(v, tuple):                    # (Anzeige, Sortierwert)
                t.setItem(r, c, _NumItem(v[0], v[1]))
            elif c in numeric:
                t.setItem(r, c, _NumItem(str(v), float(v)))
            else:
                t.setItem(r, c, QTableWidgetItem(str(v)))
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    t.setSortingEnabled(sortable)
    return t


class OverviewDialog(QDialog):
    """show_filter(spalte, text) setzt einen Spaltenfilter im Hauptfenster."""

    MISSING = [("artist", "Interpret", 7), ("title", "Titel", 6), ("album", "Album", 3),
               ("year", "Jahr", 4), ("track", "Nr", 5), ("genre", "Genre", None)]

    def __init__(self, scan_result, plan, show_filter=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Übersicht der Sammlung")
        self.resize(900, 640)
        self.show_filter = show_filter
        tracks = scan_result.tracks
        items = plan.items if plan else []
        lay = QVBoxLayout(self)

        total = sum(t.size for t in tracks)
        dur = sum(t.tags.duration for t in tracks)
        unreadable = sum(1 for t in tracks if not t.tags.readable)
        c = plan.counts() if plan else Counter()
        head = QLabel(
            f"<b>{len(tracks):,}</b> Musikdateien · {_size(total)} · Spielzeit {_duration(dur)}"
            f" · Quelle {scan_result.source}<br>"
            + " · ".join(f"{STATUS_LABEL[s]}: <b>{c.get(s, 0):,}</b>"
                         for s in (OK, CHECK, UNKNOWN, DUPLICATE, UNCHANGED) if c.get(s))
            + (f" · <span style='color:#c62828'>nicht lesbar: {unreadable}</span>" if unreadable else "")
        .replace(",", "."))
        head.setTextFormat(Qt.RichText)
        head.setWordWrap(True)
        lay.addWidget(head)
        tabs = QTabWidget()
        lay.addWidget(tabs, 1)

        # --- Fehlende Angaben
        w = QWidget()
        v = QVBoxLayout(w)
        rows = []
        for f, label, _col in self.MISSING:
            n = sum(1 for it in items if not getattr(it.meta, f))
            raw = sum(1 for t in tracks if not getattr(t.tags, f) or
                      (isinstance(getattr(t.tags, f), str) and parse.is_placeholder(getattr(t.tags, f))))
            rows.append([label, (f"{raw:,}".replace(",", "."), raw),
                         (f"{n:,}".replace(",", "."), n)])
        self.missing_table = _table(["Feld", "fehlt in den Dateien", "fehlt nach den Regeln"], rows,
                                    sortable=False)
        v.addWidget(QLabel("„nach den Regeln“ = was nach Ergänzung aus Datei-/Ordnernamen und "
                           "Online-Jahren noch fehlt. Doppelklick zeigt diese Titel in der Tabelle."))
        v.addWidget(self.missing_table)
        self.missing_table.cellDoubleClicked.connect(self._show_missing)
        tabs.addTab(w, "Fehlende Angaben")

        # --- Formate
        by_fmt = defaultdict(lambda: [0, 0, 0.0])
        for t in tracks:
            e = by_fmt[t.ext.lstrip(".").upper() or "?"]
            e[0] += 1
            e[1] += t.size
            e[2] += t.tags.bitrate
        rows = [[k, (f"{n:,}".replace(",", "."), n), (_size(s), s),
                 (f"{round(b / n / 1000)} kbit/s" if n else "", b / n if n else 0)]
                for k, (n, s, b) in sorted(by_fmt.items(), key=lambda kv: -kv[1][0])]
        tabs.addTab(_table(["Format", "Dateien", "Größe", "Ø Bitrate"], rows), "Formate")

        # --- Kategorien / Ordner
        by_top = defaultdict(lambda: [0, 0])
        for t in tracks:
            e = by_top[t.top_folder or "(direkt in der Quelle)"]
            e[0] += 1
            e[1] += t.size
        cat_of = Counter(it.category or "(keine)" for it in items)
        rows = [[k, (f"{n:,}".replace(",", "."), n), (_size(s), s)]
                for k, (n, s) in sorted(by_top.items(), key=lambda kv: -kv[1][0])]
        w = QWidget()
        v = QHBoxLayout(w)
        box = QVBoxLayout()
        box.addWidget(QLabel("Bisherige Hauptordner"))
        box.addWidget(_table(["Ordner", "Dateien", "Größe"], rows))
        v.addLayout(box)
        box = QVBoxLayout()
        box.addWidget(QLabel("Kategorien im Ziel"))
        box.addWidget(_table(["Kategorie", "Titel"],
                             [[k, (f"{n:,}".replace(",", "."), n)] for k, n in cat_of.most_common()]))
        v.addLayout(box)
        tabs.addTab(w, "Ordner && Kategorien")

        # --- Größte / kleinste
        by_size = sorted(tracks, key=lambda t: t.size)
        rows = [[(_size(t.size), t.size), t.rel.as_posix()] for t in by_size[-25:][::-1]]
        rows += [[(_size(t.size), t.size), t.rel.as_posix()] for t in by_size[:25] if t not in by_size[-25:]]
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Die 25 größten und die 25 kleinsten Dateien (sehr kleine Dateien "
                           "sind oft abgebrochene Downloads oder Klingeltöne)."))
        v.addWidget(_table(["Größe", "Datei"], rows))
        tabs.addTab(w, "Größte && kleinste")

        # --- Andere Dateien, leere Ordner
        other = Counter(p.suffix.lower() or "(ohne Endung)" for p in scan_result.ignored)
        extras = getattr(plan, "extras", []) if plan else []
        w = QWidget()
        v = QHBoxLayout(w)
        box = QVBoxLayout()
        box.addWidget(QLabel(f"Andere Dateien (keine Musik): {len(scan_result.ignored)}, "
                             f"davon ziehen {len(extras)} mit um (Cover, Booklets, Listen)"))
        box.addWidget(_table(["Endung", "Anzahl"],
                             [[k, (str(n), n)] for k, n in other.most_common()]))
        v.addLayout(box)
        box = QVBoxLayout()
        empty = _empty_dirs(Path(scan_result.source))
        box.addWidget(QLabel(f"Leere Ordner: {len(empty)}"))
        box.addWidget(_table(["Ordner"], [[e] for e in empty[:2000]]))
        v.addLayout(box)
        tabs.addTab(w, "Andere Dateien && leere Ordner")

        row = QHBoxLayout()
        row.addStretch()
        close = QPushButton("Schließen")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)

    def _show_missing(self, row, _col):
        f, label, col = self.MISSING[row]
        if col is None or not self.show_filter:
            QMessageBox.information(self, "Übersicht", f"Für „{label}“ gibt es keine eigene "
                                    "Tabellenspalte – nutze die Ansicht „Prüfen“.")
            return
        self.show_filter(col, "(leer)")
        self.accept()


def _empty_dirs(source: Path) -> list[str]:
    out = []
    try:
        for root, dirs, files in os.walk(source):
            if not dirs and not files:
                out.append(os.path.relpath(root, source))
    except OSError:
        pass
    return sorted(out)


class CountsDialog(QDialog):
    """Alle Werte eines Feldes mit Anzahl; Umbenennen wirkt auf alle Titel mit diesem Wert
    (als feste Schreibweise, geschrieben wird erst beim Speichern)."""

    FIELDS = {"artist": "Interpret", "albumartist": "Albuminterpret", "album": "Album",
              "genre": "Genre", "composer": "Komponist", "category": "Kategorie"}
    COLUMN = {"artist": 7, "album": 3, "category": 1}

    def __init__(self, window, show_filter=None, parent=None):
        """window: Hauptfenster (liefert plan, settings und replan())."""
        super().__init__(parent)
        self.setWindowTitle("Zählliste")
        self.resize(640, 680)
        self.window_ = window
        self.show_filter = show_filter
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Feld:"))
        self.field = QComboBox()
        for k, v in self.FIELDS.items():
            self.field.addItem(v, k)
        row.addWidget(self.field)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Suchen …")
        self.search.setClearButtonEnabled(True)
        row.addWidget(self.search, 1)
        lay.addLayout(row)
        hint = QLabel("Doppelklick auf einen Wert = umbenennen. Das gilt für alle Titel mit diesem "
                      "Wert und wird als feste Schreibweise gemerkt; in die Dateien geschrieben wird "
                      "erst mit „Nur Tags speichern“ oder „Einsortieren“.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray")
        lay.addWidget(hint)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Wert", "Titel"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.cellDoubleClicked.connect(self.rename)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.status = QLabel()
        row.addWidget(self.status, 1)
        b = QPushButton("Umbenennen …")
        b.clicked.connect(lambda: self.rename(self.table.currentRow(), 0))
        row.addWidget(b)
        self.show_btn = QPushButton("In Tabelle zeigen")
        self.show_btn.clicked.connect(self.show_in_table)
        row.addWidget(self.show_btn)
        close = QPushButton("Schließen")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.field.currentIndexChanged.connect(lambda _: self.refresh())
        self.search.textChanged.connect(lambda _: self.refresh())
        self.refresh()

    def values(self) -> Counter:
        f = self.field.currentData()
        return field_values(self.window_.plan.items, f) if self.window_.plan else Counter()

    def refresh(self):
        f = self.field.currentData()
        counts = self.values()
        q = self.search.text().lower().strip()
        rows = [(v, n) for v, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
                if not q or q in v.lower()]
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r, (v, n) in enumerate(rows):
            self.table.setItem(r, 0, QTableWidgetItem(v))
            self.table.setItem(r, 1, _NumItem(f"{n:,}".replace(",", "."), n))
        self.table.setSortingEnabled(True)
        self.status.setText(f"{len(counts):,} verschiedene Werte".replace(",", ".")
                            + (f", {len(rows)} angezeigt" if q else ""))
        self.show_btn.setEnabled(f in self.COLUMN and self.show_filter is not None)

    def rename(self, row, _col=0):
        if row < 0 or not self.table.item(row, 0):
            return
        f = self.field.currentData()
        old = self.table.item(row, 0).text()
        new, ok = QInputDialog.getText(self, "Umbenennen",
                                       f"{self.FIELDS[f]} „{old}“ ({self.table.item(row, 1).text()} "
                                       "Titel) umbenennen in:", text=old)
        new = new.strip()
        if not ok or not new or new == old:
            return
        settings = self.window_.settings
        if f == "category":
            # Kategorie: Zuordnung der bisherigen Ordner anpassen
            changed = False
            for k, v in list(settings.category_map.items()):
                if v == old:
                    settings.category_map[k] = new
                    changed = True
            if not changed:
                QMessageBox.information(self, "Umbenennen", "Diese Kategorie stammt nicht aus "
                                        "einem Ordner (z. B. aus dem Genre) – bitte unter "
                                        "„Regeln → Ablage“ ändern.")
                return
        else:
            settings.aliases.setdefault(f, {})[old] = new
        settings.save()
        self.window_.replan()
        self.refresh()

    def show_in_table(self):
        row = self.table.currentRow()
        f = self.field.currentData()
        if row < 0 or f not in self.COLUMN or not self.show_filter:
            return
        self.show_filter(self.COLUMN[f], self.table.item(row, 0).text())
        self.accept()

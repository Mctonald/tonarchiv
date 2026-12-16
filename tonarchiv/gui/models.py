"""Tabellenmodell für die Prüfansicht."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QBrush, QColor

from .. import rules
from ..planner import (BY_HAND, CHECK, DUPLICATE, KIND_LABEL, OK, ONLINE, STATUS_LABEL, UNCHANGED,
                       UNKNOWN, Plan, PlanItem, change_list, change_source, old_value)

STATUS_COLOR = {OK: "#2e7d32", CHECK: "#e0a000", UNKNOWN: "#c62828",
                DUPLICATE: "#7b7b7b", UNCHANGED: "#4a78b5"}
FIELD_LABEL = {"title": "Titel", "artist": "Interpret", "albumartist": "Albuminterpret",
               "album": "Album", "year": "Jahr", "track": "Nr", "tracktotal": "Anzahl",
               "disc": "CD", "genre": "Genre", "compilation": "Sampler", "composer": "Komponist"}

# Farben für geänderte Zellen
CHANGE_COLOR = "#fff1b8"     # wird geändert
ONLINE_COLOR = "#cfe3ff"     # aus dem Netz (MusicBrainz)
HAND_COLOR = "#d4f0d4"       # von Hand korrigiert
TAG_COLUMN = {3: "album", 4: "year", 5: "track", 6: "title", 7: "artist"}


def _show(v) -> str:
    return "(leer)" if v in ("", 0, None, False) else ("ja" if v is True else str(v))


def change_color(src: str) -> str:
    if src == ONLINE:
        return ONLINE_COLOR
    if src == BY_HAND:
        return HAND_COLOR
    return CHANGE_COLOR


def describe_changes(it: PlanItem, sep: str = " · ") -> str:
    return sep.join(f"{FIELD_LABEL.get(f, f)}: {_show(o)} → {_show(n)} ({src})"
                    for f, o, n, src in change_list(it))


# (Überschrift, Feld für Bearbeitung oder None)
COLUMNS = [
    ("Status", None),
    ("Kategorie", "category"),
    ("Interpret (Ordner)", "interpret"),
    ("Album", "album"),
    ("Jahr", "year"),
    ("Nr", "track"),
    ("Titel", "title"),
    ("Titelinterpret", "artist"),
    ("Neuer Pfad", None),
    ("Bisheriger Pfad", None),
    ("Tag-Änderungen (bisher → neu)", None),
    ("Hinweis", None),
    ("Art", None),
    ("Angewendete Regeln", None),
]


def cover_key(it: PlanItem):
    return (str(it.track.src.parent), it.meta.album)


class PlanModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.plan: Plan | None = None
        self.source = Path()
        self.edit_callback = None   # (items, field, value) -> None
        self.covers = None          # CoverCache für kleine Bilder in der Album-Spalte

    def set_plan(self, plan: Plan | None, source: Path) -> None:
        self.beginResetModel()
        self.plan, self.source = plan, source
        self.endResetModel()

    def item(self, row: int) -> PlanItem:
        return self.plan.items[row]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() or not self.plan else len(self.plan.items)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return COLUMNS[section][0]
        return None

    def _text(self, it: PlanItem, col: int) -> str:
        m = it.meta
        if col == 0:
            return STATUS_LABEL[it.status]
        if col == 1:
            return it.category
        if col == 2:
            return it.interpret
        if col == 3:
            return m.album
        if col == 4:
            return str(m.year) if m.year else ""
        if col == 5:
            return str(m.track) if m.track else ""
        if col == 6:
            return m.title
        if col == 7:
            return m.artist
        if col == 8:
            try:
                return str(it.dest.relative_to(self.plan.target)) if it.dest else ""
            except ValueError:
                return str(it.dest)
        if col == 9:
            return str(it.track.rel)
        if col == 10:
            return describe_changes(it)
        if col == 11:
            return it.note
        if col == 12:
            return KIND_LABEL.get(it.kind, "")
        if col == 13:
            return ", ".join(dict.fromkeys(it.rules))
        return ""

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not self.plan:
            return None
        it = self.item(index.row())
        col = index.column()
        if role == Qt.ToolTipRole:
            return self._tooltip(it, col)
        if role in (Qt.DisplayRole, Qt.EditRole):
            return self._text(it, col)
        if role in (Qt.BackgroundRole, Qt.ForegroundRole) and col in TAG_COLUMN:
            f = TAG_COLUMN[col]
            if f in it.tag_changes:
                if role == Qt.ForegroundRole:
                    return QBrush(QColor("#000000"))
                return QBrush(QColor(change_color(change_source(it, f))))

        if role == Qt.DecorationRole and col == 3 and self.covers is not None and it.meta.album:
            return self.covers.get(cover_key(it), it.track.src, 18)
        if role == Qt.ForegroundRole and col == 0:
            return QBrush(QColor(STATUS_COLOR[it.status]))
        if role == Qt.UserRole:      # Sortierschlüssel
            if col in (4, 5):
                return int(self._text(it, col) or 0)
            if col == 0:
                return [UNKNOWN, CHECK, DUPLICATE, OK, UNCHANGED].index(it.status)
            return self._text(it, col).lower()
        return None

    def _tooltip(self, it: PlanItem, col: int) -> str:
        if col in TAG_COLUMN:
            f = TAG_COLUMN[col]
            if f in it.tag_changes:
                return (f"{FIELD_LABEL.get(f, f)} wird geändert\n"
                        f"Bisher in der Datei: {_show(old_value(it, f))}\n"
                        f"Neu: {_show(it.tag_changes[f])}\n"
                        f"Herkunft: {change_source(it, f)}")
            return f"{self._text(it, col) or '(leer)'}\n(steht so in der Datei – keine Änderung)"
        if col == 8:
            return f"Neu: {self._text(it, 8)}\nBisher: {self._text(it, 9)}"
        if col == 10:
            return describe_changes(it, "\n") or "Keine Tag-Änderungen"
        return self._text(it, col)

    def flags(self, index):
        f = super().flags(index)
        if index.isValid() and COLUMNS[index.column()][1]:
            it = self.item(index.row())
            if it.kind not in ("skip",):
                f |= Qt.ItemIsEditable
        return f

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or not self.edit_callback:
            return False
        field = COLUMNS[index.column()][1]
        self.edit_callback([self.item(index.row())], field, str(value).strip())
        return True


def column_match(value: str, flt: str) -> bool:
    """Spaltenfilter: Text = enthält, !Text = enthält nicht, (leer), <1990, >2000, =1975."""
    flt = flt.strip()
    if not flt:
        return True
    v = (value or "").strip()
    low = flt.lower()
    if low in ("(leer)", "leer()", "()"):
        return not v
    if low in ("!(leer)", "(nicht leer)"):
        return bool(v)
    if flt[0] in "<>=" and flt[1:].strip().lstrip("=").strip().isdigit():
        if not v.isdigit():
            return False
        op = flt[:2] if flt[:2] in ("<=", ">=") else flt[0]
        n, x = int(flt[len(op):].strip()), int(v)
        return {"<": x < n, ">": x > n, "=": x == n, "<=": x <= n, ">=": x >= n}[op]
    if flt.startswith("!"):
        return flt[1:].lower() not in v.lower()
    return all(w in v.lower() for w in low.split())


class PlanFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.view: dict | None = None
        self.text = ""
        self.columns: dict[int, str] = {}
        self.setSortRole(Qt.UserRole)

    def set_column_filter(self, col: int, text: str):
        if text.strip():
            self.columns[col] = text
        else:
            self.columns.pop(col, None)
        self.invalidateFilter()

    def set_view(self, view: dict | None):
        self.view = view if view and view.get("conditions") else None
        self.invalidateFilter()

    def set_text(self, text: str):
        self.text = text.lower().strip()
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        model: PlanModel = self.sourceModel()
        if not model.plan:
            return False
        it = model.item(row)
        if self.view and not rules.matches({**self.view, "enabled": True}, it.context()):
            return False
        for col, flt in self.columns.items():
            if not column_match(model._text(it, col), flt):
                return False
        if self.text:
            hay = " ".join(model._text(it, c) for c in (1, 2, 3, 6, 7, 8, 9)).lower()
            return all(word in hay for word in self.text.split())
        return True

"""Seitenleiste: Tags der markierten Titel ansehen und gemeinsam bearbeiten."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ..planner import KIND_LABEL, STATUS_LABEL, PlanItem
from .models import FIELD_LABEL

MIXED = "<verschieden>"
EDIT_FIELDS = [("category", "Kategorie"), ("artist", "Interpret"), ("albumartist", "Albuminterpret"),
               ("album", "Album"), ("year", "Jahr"), ("track", "Nr"), ("disc", "CD"),
               ("title", "Titel"), ("genre", "Genre"), ("composer", "Komponist")]


def _value(it: PlanItem, f: str):
    if f == "category":
        return it.category
    v = getattr(it.meta, f)
    return "" if v in (0, None) else str(v)


class TagPanel(QWidget):
    apply = Signal(dict)      # {feld: wert}
    reset = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumWidth(300)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        inner = QWidget()
        scroll.setWidget(inner)
        lay = QVBoxLayout(inner)

        self.cover = QLabel()
        self.cover.setFixedSize(160, 160)
        self.cover.setAlignment(Qt.AlignCenter)
        self.cover.setStyleSheet("QLabel { border: 1px solid palette(mid); color: gray; }")
        self.cover.setText("kein Cover")
        self.cover.hide()
        lay.addWidget(self.cover, 0, Qt.AlignHCenter)
        self.header = QLabel("Keine Auswahl")
        self.header.setWordWrap(True)
        lay.addWidget(self.header)

        box = QGroupBox("Tags (gelten für alle markierten Titel)")
        form = QFormLayout(box)
        self.edits: dict[str, QLineEdit] = {}
        self.original: dict[str, str] = {}
        for f, label in EDIT_FIELDS:
            e = QLineEdit()
            e.returnPressed.connect(self._apply)
            self.edits[f] = e
            form.addRow(label + ":", e)
        row = QHBoxLayout()
        self.apply_btn = QPushButton("Übernehmen")
        self.apply_btn.clicked.connect(self._apply)
        self.reset_btn = QPushButton("Eigene Korrekturen verwerfen")
        self.reset_btn.clicked.connect(self.reset.emit)
        row.addWidget(self.apply_btn)
        row.addWidget(self.reset_btn)
        form.addRow(row)
        hint = QLabel("Felder mit <verschieden> bleiben unverändert, solange du sie nicht "
                      "überschreibst. Ein geleertes Feld wird beim Speichern entfernt. Geschrieben "
                      "wird erst mit „Nur Tags speichern“ oder „Einsortieren“.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray")
        form.addRow(hint)
        lay.addWidget(box)

        box = QGroupBox("Details")
        v = QVBoxLayout(box)
        self.details = QLabel()
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.RichText)
        v.addWidget(self.details)
        lay.addWidget(box)
        lay.addStretch()
        self.set_items([])

    def show_cover(self, pixmap, visible: bool = True):
        self.cover.setVisible(visible)
        if pixmap is not None and not pixmap.isNull():
            self.cover.setPixmap(pixmap)
        else:
            self.cover.setPixmap(QPixmap())
            self.cover.setText("kein Cover")

    def set_items(self, items: list[PlanItem]):
        self.items = items
        enabled = bool(items)
        for f, e in self.edits.items():
            e.setEnabled(enabled)
            vals = {_value(it, f) for it in items}
            if not items:
                text = ""
            elif len(vals) == 1:
                text = next(iter(vals))
            else:
                text = ""
            e.setText(text)
            e.setPlaceholderText(MIXED if len(vals) > 1 else "")
            self.original[f] = text
        self.apply_btn.setEnabled(enabled)
        self.reset_btn.setEnabled(enabled)
        if not items:
            self.header.setText("Keine Auswahl – Titel in der Tabelle markieren.")
            self.details.setText("")
            return
        if len(items) > 1:
            self.header.setText(f"<b>{len(items)} Titel</b> markiert")
            self.details.setText("")
            return
        it = items[0]
        t = it.track
        self.header.setText(f"<b>{t.src.name}</b>")
        mins, secs = divmod(int(t.tags.duration), 60)
        changes = "<br>".join(f"{FIELD_LABEL.get(k, k)}: {v!s}" for k, v in it.tag_changes.items()
                              if k != "tracktotal") or "keine"
        rules = "<br>".join(dict.fromkeys(it.rules)) or "keine"
        fp = "berechnet" if t.fingerprint else "–"
        self.details.setText(
            f"<b>Status:</b> {STATUS_LABEL[it.status]} ({KIND_LABEL.get(it.kind, '')})<br>"
            f"<b>Format:</b> {t.ext.lstrip('.').upper()}, {round(t.tags.bitrate / 1000)} kbit/s, "
            f"{mins}:{secs:02d} min, {t.size / 1e6:.1f} MB<br>"
            f"<b>Bisher:</b> {t.rel.as_posix()}<br>"
            f"<b>Neu:</b> {it.dest}<br>"
            f"<b>Hinweis:</b> {it.note or '–'}<br>"
            f"<b>Fingerabdruck:</b> {fp}<br><br>"
            f"<b>Tag-Änderungen:</b><br>{changes}<br><br>"
            f"<b>Angewendete Regeln:</b><br>{rules}")

    def _apply(self):
        changes = {}
        for f, e in self.edits.items():
            text = e.text().strip()
            if text != self.original.get(f, ""):
                if text == "" and e.placeholderText() == MIXED:
                    continue
                changes[f] = text
        if changes:
            self.apply.emit(changes)

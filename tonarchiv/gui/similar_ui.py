"""Fenster „Ähnliche Schreibweisen“: Vorschläge prüfen und als Schreibweisen übernehmen."""
from __future__ import annotations

from collections import Counter

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QSlider, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from .. import similar

FIELDS = {"artist": "Interpret", "albumartist": "Albuminterpret", "album": "Album",
          "composer": "Komponist", "genre": "Genre"}


class SimilarDialog(QDialog):
    """values_provider(feld) -> Counter der Werte in der Sammlung."""

    def __init__(self, values_provider, existing: set[tuple[str, str]] | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ähnliche Schreibweisen")
        self.resize(820, 620)
        self.provider = values_provider
        self.existing = existing or set()
        self.result_rows: list[tuple[str, str, str]] = []
        lay = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel("Feld:"))
        self.field = QComboBox()
        for k, v in FIELDS.items():
            self.field.addItem(v, k)
        row.addWidget(self.field)
        row.addSpacing(20)
        row.addWidget(QLabel("Ähnlichkeit:"))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(70, 100)
        self.slider.setValue(85)
        self.slider.setFixedWidth(220)
        row.addWidget(self.slider)
        self.slider_label = QLabel("85 %")
        self.slider_label.setMinimumWidth(40)
        row.addWidget(self.slider_label)
        row.addStretch()
        lay.addLayout(row)
        hint = QLabel("Niedriger = mehr Vorschläge, höher = strenger. Die fett gedruckte Zeile ist die "
                      "vorgeschlagene richtige Schreibweise – Doppelklick zum Ändern. Haken = diese "
                      "Variante wird umgeschrieben, ohne Haken bleibt sie. Es wird noch nichts in "
                      "Dateien geschrieben.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555")
        lay.addWidget(hint)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Schreibweise", "Titel"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.itemChanged.connect(self._item_changed)
        lay.addWidget(self.tree, 1)
        self.status = QLabel()
        lay.addWidget(self.status)

        row = QHBoxLayout()
        b_all = QPushButton("Alle aufklappen")
        b_all.clicked.connect(self.tree.expandAll)
        row.addWidget(b_all)
        row.addStretch()
        self.ok = QPushButton("Angehakte übernehmen")
        self.ok.setToolTip("Als feste Schreibweisen eintragen; danach kann das nächste Feld "
                           "geprüft werden")
        self.ok.clicked.connect(self._take)
        done = QPushButton("Fertig")
        done.setDefault(True)
        done.clicked.connect(self.accept)
        row.addWidget(self.ok)
        row.addWidget(done)
        lay.addLayout(row)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(350)
        self.timer.timeout.connect(self.refresh)
        self.slider.valueChanged.connect(lambda v: (self.slider_label.setText(f"{v} %"),
                                                    self.timer.start()))
        self.field.currentIndexChanged.connect(lambda _: self.refresh())
        self._updating = False
        QTimer.singleShot(0, self.refresh)

    # ------------------------------------------------------------------
    def refresh(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            f = self.field.currentData()
            values: Counter = self.provider(f)
            groups = similar.find_groups(values, self.slider.value())
        finally:
            QApplication.restoreOverrideCursor()
        self._updating = True
        self.tree.clear()
        bold = self.font()
        bold.setBold(True)
        for g in groups:
            top = QTreeWidgetItem([g.suggestion, str(g.total)])
            top.setFlags(top.flags() | Qt.ItemIsEditable | Qt.ItemIsUserCheckable)
            top.setFont(0, bold)
            top.setToolTip(0, "Vorgeschlagene Schreibweise – Doppelklick zum Ändern")
            top.setCheckState(0, Qt.Checked)
            top.setData(0, Qt.UserRole + 1, Qt.Checked)
            for variant, n in g.variants.most_common():
                ch = QTreeWidgetItem([variant, str(n)])
                ch.setData(0, Qt.UserRole, variant)
                ch.setFlags((ch.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
                known = (f, variant.lower()) in self.existing
                ch.setCheckState(0, Qt.Unchecked if known else Qt.Checked)
                if known:
                    ch.setToolTip(0, "Für diese Variante gibt es schon eine Schreibweise.")
                top.addChild(ch)
            self.tree.addTopLevelItem(top)
            top.setExpanded(len(groups) <= 40)
        self._updating = False
        self._mark()
        self.status.setText(f"{len(groups)} Gruppen ähnlicher Schreibweisen bei "
                            f"{len(values)} verschiedenen Werten."
                            if groups else "Keine ähnlichen Schreibweisen gefunden.")

    def _mark(self):
        """Variante = Vorschlag: grau, kein Haken nötig."""
        self._updating = True
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            target = top.text(0).strip()
            for j in range(top.childCount()):
                ch = top.child(j)
                same = ch.data(0, Qt.UserRole) == target
                ch.setForeground(0, QBrush(QColor("#888")) if same else self.palette().text())
                ch.setText(0, ch.data(0, Qt.UserRole) + ("   (bleibt)" if same else ""))
        self._updating = False

    def _item_changed(self, item: QTreeWidgetItem, col: int):
        if self._updating or item.parent() is not None:
            return
        state = item.checkState(0)
        if state != item.data(0, Qt.UserRole + 1):      # Haken der Gruppe umgeschaltet
            self._updating = True
            item.setData(0, Qt.UserRole + 1, state)
            for j in range(item.childCount()):
                item.child(j).setCheckState(0, state)
            self._updating = False
        self._mark()

    def selected(self) -> list[tuple[str, str, str]]:
        f = self.field.currentData()
        out = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            target = top.text(0).strip()
            if not target:
                continue
            for j in range(top.childCount()):
                ch = top.child(j)
                variant = ch.data(0, Qt.UserRole)
                if ch.checkState(0) == Qt.Checked and variant != target:
                    out.append((f, variant, target))
        return out

    def _take(self):
        rows = self.selected()
        self.result_rows.extend(rows)
        for f, variant, _ in rows:
            self.existing.add((f, variant.lower()))
        self.refresh()
        self.status.setText(f"{len(rows)} Schreibweisen übernommen (insgesamt "
                            f"{len(self.result_rows)}). " + self.status.text())

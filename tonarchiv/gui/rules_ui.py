"""Regel-Baukasten: Editor für einzelne Regeln, Regel-Listen und das Regel-Fenster."""
from __future__ import annotations

import copy

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QRadioButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from .. import rules
from ..config import Settings

FIELD_LABELS_ALIAS = {"artist": "Interpret", "albumartist": "Albuminterpret", "album": "Album",
                      "composer": "Komponist", "genre": "Genre", "category": "Kategorie"}


def combo(items: dict, current: str | None = None, editable=False) -> QComboBox:
    cb = QComboBox()
    cb.setEditable(editable)
    for key, label in items.items():
        cb.addItem(label, key)
    if current is not None:
        i = cb.findData(current)
        if i >= 0:
            cb.setCurrentIndex(i)
        elif editable:
            cb.setEditText(str(current))
    return cb


def combo_value(cb: QComboBox) -> str:
    if cb.isEditable():
        text = cb.currentText()
        i = cb.findText(text)
        if i >= 0 and cb.itemData(i) is not None:
            return cb.itemData(i)
        return text
    return cb.currentData()


# ------------------------------------------------------------------ Zeilen

class ConditionRow(QWidget):
    removed = Signal(object)

    def __init__(self, cond: dict, fields: dict):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.field = combo(fields, cond.get("field"))
        self.op = combo(rules.OPERATORS, cond.get("op", "eq"))
        self.value = QLineEdit(str(cond.get("value", "")))
        rm = QPushButton("✕")
        rm.setFixedWidth(28)
        rm.setToolTip("Bedingung entfernen")
        rm.clicked.connect(lambda: self.removed.emit(self))
        self.op.currentIndexChanged.connect(self._update)
        lay.addWidget(self.field, 3)
        lay.addWidget(self.op, 3)
        lay.addWidget(self.value, 4)
        lay.addWidget(rm)
        self._update()

    def _update(self):
        self.value.setEnabled(self.op.currentData() not in rules.NO_VALUE_OPS)

    def get(self) -> dict:
        return {"field": self.field.currentData(), "op": self.op.currentData(),
                "value": self.value.text() if self.value.isEnabled() else ""}


class ActionRow(QWidget):
    removed = Signal(object)

    def __init__(self, action: dict, actions: dict):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.type = combo(actions, action.get("type"))
        self.field = combo({f: rules.FIELDS[f] for f in rules.TAG_FIELDS}, action.get("field") or "artist")
        self.value = QComboBox()
        self.value.setEditable(True)
        self._initial_value = str(action.get("value", ""))
        rm = QPushButton("✕")
        rm.setFixedWidth(28)
        rm.setToolTip("Aktion entfernen")
        rm.clicked.connect(lambda: self.removed.emit(self))
        self.type.currentIndexChanged.connect(self._update)
        lay.addWidget(self.field, 2)
        lay.addWidget(self.type, 3)
        lay.addWidget(self.value, 5)
        rm_box = rm
        lay.addWidget(rm_box)
        self._update(first=True)

    def _update(self, *_args, first=False):
        typ = self.type.currentData()
        self.field.setVisible(typ not in rules.ACTIONS_WITHOUT_FIELD)
        options = {"fill_from": rules.FILL_SOURCES, "case": rules.CASES,
                   "interpret_from": rules.INTERPRET_SOURCES}.get(typ, {})
        keep = self._initial_value if first else combo_value(self.value) if self.value.count() == 0 else ""
        self.value.clear()
        for k, label in options.items():
            self.value.addItem(label, k)
        need_value = typ not in ("clear", "unsorted", "exclude", "as_single", "as_album")
        self.value.setEnabled(need_value)
        hints = {"set": "Wert, z. B. 1999 oder {Kategorie}", "replace": "alt => neu",
                 "regex_replace": "Muster => neu", "remove_text": "zu entfernender Text",
                 "template": "{Kategorie}\\{Interpret}\\{Album}\\{Nr} - {Titel}",
                 "category": "Kategorie", "interpret_set": "z. B. {Komponist}"}
        self.value.lineEdit().setPlaceholderText(hints.get(typ, ""))
        if options:
            i = self.value.findData(keep)
            self.value.setCurrentIndex(i if i >= 0 else 0)
        else:
            self.value.setEditText(keep if need_value else "")

    def get(self) -> dict:
        typ = self.type.currentData()
        return {"type": typ,
                "field": "" if typ in rules.ACTIONS_WITHOUT_FIELD else self.field.currentData(),
                "value": combo_value(self.value) if self.value.isEnabled() else ""}


class RowList(QWidget):
    """Senkrechte Liste von Zeilen-Widgets mit 'Hinzufügen'."""

    def __init__(self, factory, add_label: str):
        super().__init__()
        self.factory = factory
        self.rows: list[QWidget] = []
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.box = QVBoxLayout()
        self.lay.addLayout(self.box)
        add = QPushButton(add_label)
        add.clicked.connect(lambda: self.add({}))
        row = QHBoxLayout()
        row.addWidget(add)
        row.addStretch()
        self.lay.addLayout(row)

    def add(self, data: dict):
        w = self.factory(data)
        w.removed.connect(self.remove)
        self.rows.append(w)
        self.box.addWidget(w)

    def remove(self, w):
        self.rows.remove(w)
        w.setParent(None)
        w.deleteLater()

    def values(self) -> list[dict]:
        return [r.get() for r in self.rows]


# ------------------------------------------------------------------ Regel-Editor

class RuleEditor(QDialog):
    def __init__(self, rule: dict, fields: dict, actions: dict | None, parent=None,
                 title="Regel bearbeiten"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 480)
        self.rule = copy.deepcopy(rule)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(self.rule.get("name", ""))
        form.addRow("Name:", self.name)
        lay.addLayout(form)

        box = QGroupBox("Wenn")
        v = QVBoxLayout(box)
        self.match = combo({"all": "alle Bedingungen zutreffen", "any": "mindestens eine Bedingung zutrifft"},
                           self.rule.get("match", "all"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Gilt, wenn"))
        row.addWidget(self.match)
        row.addStretch()
        v.addLayout(row)
        self.conds = RowList(lambda d: ConditionRow(d, fields), "+ Bedingung")
        for c in self.rule.get("conditions", []):
            self.conds.add(c)
        v.addWidget(self.conds)
        hint = QLabel("Ohne Bedingung gilt die Regel für alle Titel.")
        hint.setStyleSheet("color: gray")
        v.addWidget(hint)
        lay.addWidget(box)

        self.acts = None
        if actions is not None:
            box = QGroupBox("Dann")
            v = QVBoxLayout(box)
            self.acts = RowList(lambda d: ActionRow(d, actions), "+ Aktion")
            for a in self.rule.get("actions", []):
                self.acts.add(a)
            v.addWidget(self.acts)
            hint = QLabel("In Werten sind Platzhalter wie {Kategorie}, {Interpret}, {Album}, "
                          "{Ordnername} oder {Dateiname} erlaubt.")
            hint.setStyleSheet("color: gray")
            hint.setWordWrap(True)
            v.addWidget(hint)
            lay.addWidget(box)
            self.stop = QCheckBox("Danach keine weiteren Regeln dieser Liste anwenden")
            self.stop.setChecked(bool(self.rule.get("stop")))
            lay.addWidget(self.stop)
        lay.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Übernehmen")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def result_rule(self) -> dict:
        r = self.rule
        r["name"] = self.name.text().strip() or "Regel"
        r["match"] = self.match.currentData()
        r["conditions"] = self.conds.values()
        if self.acts is not None:
            r["actions"] = self.acts.values()
            r["stop"] = self.stop.isChecked()
        return r


def describe(rule: dict, fields: dict, actions: dict) -> str:
    def c(cond):
        op = rules.OPERATORS.get(cond.get("op"), cond.get("op"))
        val = "" if cond.get("op") in rules.NO_VALUE_OPS else f" „{cond.get('value', '')}“"
        return f"{fields.get(cond.get('field'), cond.get('field'))} {op}{val}"

    def a(act):
        label = actions.get(act.get("type"), act.get("type"))
        f = rules.FIELDS.get(act.get("field"), "")
        val = act.get("value", "")
        val = {**rules.FILL_SOURCES, **rules.CASES, **rules.INTERPRET_SOURCES}.get(val, val)
        return " ".join(x for x in (f, label, f"„{val}“" if val else "") if x)

    joiner = " und " if rule.get("match") != "any" else " oder "
    cond = joiner.join(c(x) for x in rule.get("conditions", [])) or "immer"
    act = "; ".join(a(x) for x in rule.get("actions", [])) or "–"
    return f"Wenn {cond} → {act}"


class RuleListEditor(QWidget):
    """Liste von Regeln mit An/Aus, Reihenfolge, Hinzufügen, Bearbeiten, Löschen."""

    def __init__(self, rule_list: list[dict], fields: dict, actions: dict):
        super().__init__()
        self.rules = copy.deepcopy(rule_list)
        self.fields, self.actions = fields, actions
        lay = QHBoxLayout(self)
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setWordWrap(True)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setStyleSheet("QListWidget::item { padding: 4px; }"
                                "QListWidget::item:selected { background: palette(highlight);"
                                " color: palette(highlighted-text); }")
        self.list.itemDoubleClicked.connect(lambda _i: self.edit())
        self.list.model().rowsMoved.connect(self._reordered)
        lay.addWidget(self.list, 1)
        col = QVBoxLayout()
        self.row_buttons = []
        for label, fn in (("Neu …", self.new), ("Bearbeiten …", self.edit), ("Kopieren", self.copy),
                          ("Nach oben", lambda: self.move(-1)), ("Nach unten", lambda: self.move(1)),
                          ("Löschen", self.delete)):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, f=fn: f())
            col.addWidget(b)
            if label != "Neu …":
                self.row_buttons.append(b)
        self.list.currentRowChanged.connect(self._update_buttons)
        col.addStretch()
        lay.addLayout(col)
        self.refresh()

    def refresh(self, select: int | None = None):
        self.list.blockSignals(True)
        self.list.clear()
        for r in self.rules:
            it = QListWidgetItem(f"{r.get('name')}\n    {describe(r, self.fields, self.actions)}")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if r.get("enabled", True) else Qt.Unchecked)
            it.setData(Qt.UserRole, r.get("id"))
            self.list.addItem(it)
        self.list.blockSignals(False)
        if select is None:
            select = 0
        if 0 <= select < self.list.count():
            self.list.setCurrentRow(select)
        self._update_buttons()

    def _update_buttons(self, *_):
        has = self.list.currentRow() >= 0
        for b in getattr(self, "row_buttons", []):
            b.setEnabled(has)

    def _sync_checks(self):
        by_id = {r.get("id"): r for r in self.rules}
        order = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            r = by_id.get(it.data(Qt.UserRole))
            if r is not None:
                r["enabled"] = it.checkState() == Qt.Checked
                order.append(r)
        if len(order) == len(self.rules):
            self.rules = order

    def _reordered(self, *args):
        self._sync_checks()

    def value(self) -> list[dict]:
        self._sync_checks()
        return self.rules

    def _edit_dialog(self, rule):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            d = RuleEditor(rule, self.fields, self.actions, self)
        finally:
            QApplication.restoreOverrideCursor()
        return d.result_rule() if d.exec() else None

    def new(self):
        self._sync_checks()
        r = self._edit_dialog(rules.new_rule())
        if r:
            self.rules.append(r)
            self.refresh(len(self.rules) - 1)

    def edit(self):
        self._sync_checks()
        row = self.list.currentRow()
        if row < 0:
            return
        r = self._edit_dialog(self.rules[row])
        if r:
            self.rules[row] = r
            self.refresh(row)

    def copy(self):
        self._sync_checks()
        row = self.list.currentRow()
        if row < 0:
            return
        r = copy.deepcopy(self.rules[row])
        r["id"] = rules.new_rule()["id"]
        r["name"] += " (Kopie)"
        self.rules.insert(row + 1, r)
        self.refresh(row + 1)

    def move(self, d):
        self._sync_checks()
        row = self.list.currentRow()
        new = row + d
        if row < 0 or not 0 <= new < len(self.rules):
            return
        self.rules[row], self.rules[new] = self.rules[new], self.rules[row]
        self.refresh(new)

    def delete(self):
        self._sync_checks()
        row = self.list.currentRow()
        if row < 0:
            return
        if QMessageBox.question(self, "Löschen", f"Regel „{self.rules[row]['name']}“ löschen?") \
                == QMessageBox.Yes:
            del self.rules[row]
            self.refresh(min(row, len(self.rules) - 1))


# ------------------------------------------------------------------ Regel-Fenster

class RulesDialog(QDialog):
    def __init__(self, settings: Settings, top_folders: list[str], variants_provider=None,
                 parent=None, start_tab: int = 0):
        super().__init__(parent)
        self.setWindowTitle("Regeln und Einstellungen")
        self.resize(1000, 700)
        self.s = settings
        self.variants_provider = variants_provider
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs)

        # --- Tags
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(self._hint("Diese Regeln ergänzen und korrigieren Tags. Sie laufen von oben nach "
                               "unten für jeden Titel. Haken entfernen = Regel aus. Doppelklick zum "
                               "Bearbeiten, Reihenfolge per Ziehen."))
        self.tag_rules = RuleListEditor(settings.tag_rules, rules.FIELDS, rules.TAG_ACTIONS)
        v.addWidget(self.tag_rules)
        self.tabs.addTab(w, "Tags ergänzen && korrigieren")

        # --- Schreibweisen
        w = QWidget()
        v = QVBoxLayout(w)
        self.auto_unify = QCheckBox("Schreibvarianten automatisch vereinheitlichen "
                                    "(„Andre Rieu“ / „André Rieu“ → häufigste Schreibweise)")
        self.auto_unify.setChecked(settings.auto_unify)
        v.addWidget(self.auto_unify)
        v.addWidget(self._hint("Feste Zuordnungen haben Vorrang. Groß-/Kleinschreibung der Variante "
                               "spielt keine Rolle."))
        rows = [(f, var, can) for f, m in (settings.aliases or {}).items() for var, can in m.items()]
        self.alias_table = QTableWidget(0, 3)
        self.alias_table.setHorizontalHeaderLabels(["Feld", "Variante", "Richtige Schreibweise"])
        self.alias_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.alias_table.verticalHeader().hide()
        for r in rows:
            self._add_alias(*r)
        v.addWidget(self.alias_table)
        row = QHBoxLayout()
        b = QPushButton("+ Zuordnung")
        b.clicked.connect(lambda: self._add_alias("artist", "", ""))
        row.addWidget(b)
        b = QPushButton("Entfernen")
        b.clicked.connect(lambda: [self.alias_table.removeRow(i.row()) for i in
                                   sorted(self.alias_table.selectionModel().selectedRows(),
                                          key=lambda x: -x.row())])
        row.addWidget(b)
        b = QPushButton("Ähnliche Schreibweisen finden …")
        b.setToolTip("Tippfehler, Akzente und abgekürzte Vornamen in der eingelesenen Sammlung "
                     "suchen – mit einstellbarer Ähnlichkeit")
        b.setEnabled(variants_provider is not None)
        b.clicked.connect(self._suggest_variants)
        row.addWidget(b)
        row.addStretch()
        v.addLayout(row)
        self.tabs.addTab(w, "Schreibweisen")

        # --- Duplikate
        d = settings.duplicates
        w = QWidget()
        g = QGridLayout(w)
        g.addWidget(self._hint("Zwei Titel gelten als gleich, wenn Interpret und Titel übereinstimmen und "
                               "die Laufzeit passt. Der Audio-Fingerabdruck bestätigt das (lokal "
                               "berechnet, ohne Internet)."), 0, 0, 1, 2)
        self.dup_enabled = QCheckBox("Duplikate erkennen")
        self.dup_enabled.setChecked(d["enabled"])
        self.dup_album = QCheckBox("Zusätzlich gleiches Album verlangen")
        self.dup_album.setChecked(d["match_album"])
        self.dup_brackets = QCheckBox("Zusätze in Klammern ignorieren, z. B. „(Remastered)“")
        self.dup_brackets.setChecked(d["ignore_brackets"])
        self.dup_tol = QSpinBox()
        self.dup_tol.setRange(0, 60)
        self.dup_tol.setSuffix(" s")
        self.dup_tol.setValue(int(d["duration_tolerance"]))
        self.dup_fp = QCheckBox("Mit Audio-Fingerabdruck bestätigen")
        self.dup_fp.setChecked(d["use_fingerprint"])
        self.dup_thr = QSpinBox()
        self.dup_thr.setRange(50, 100)
        self.dup_thr.setSuffix(" %")
        self.dup_thr.setValue(int(d["fingerprint_threshold"]))
        left = QFormLayout()
        left.addRow(self.dup_enabled)
        left.addRow(self.dup_album)
        left.addRow(self.dup_brackets)
        left.addRow("Laufzeit darf abweichen um:", self.dup_tol)
        left.addRow(self.dup_fp)
        left.addRow("Mindest-Übereinstimmung:", self.dup_thr)
        box = QGroupBox("Was gilt als Duplikat?")
        box.setLayout(left)
        g.addWidget(box, 1, 0)

        box = QGroupBox("Welche Fassung bleibt? (Reihenfolge = Wichtigkeit)")
        vb = QVBoxLayout(box)
        self.prefs = QListWidget()
        self.prefs.setDragDropMode(QAbstractItemView.InternalMove)
        active = list(d["preferences"])
        for key in active + [k for k in rules.DUP_PREFERENCES if k not in active]:
            it = QListWidgetItem(rules.DUP_PREFERENCES[key])
            it.setData(Qt.UserRole, key)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if key in active else Qt.Unchecked)
            self.prefs.addItem(it)
        vb.addWidget(self.prefs)
        vb.addWidget(QLabel("Bevorzugte Ordner (einer pro Zeile, wichtigster zuerst):"))
        self.pref_folders = QPlainTextEdit("\n".join(d.get("preferred_folders", [])))
        self.pref_folders.setMaximumHeight(80)
        vb.addWidget(self.pref_folders)
        g.addWidget(box, 1, 1, 2, 1)

        box = QGroupBox("Was passiert mit den übrigen?")
        vb = QVBoxLayout(box)
        self.dup_actions = {}
        for key, label in (("move", "Nach _Duplikate verschieben"),
                           ("keep", "Im bisherigen Ordner liegen lassen"),
                           ("mark", "Nur markieren, ganz normal mit einsortieren")):
            rb = QRadioButton(label)
            rb.setChecked(d["action"] == key)
            self.dup_actions[key] = rb
            vb.addWidget(rb)
        g.addWidget(box, 2, 0)
        g.setRowStretch(3, 1)
        self.tabs.addTab(w, "Duplikate")

        # --- Ablage
        w = QWidget()
        v = QVBoxLayout(w)
        box = QGroupBox("Ordnervorlagen")
        form = QFormLayout(box)
        self.album_t = QLineEdit(settings.album_template)
        self.comp_t = QLineEdit(settings.compilation_template)
        self.single_t = QLineEdit(settings.single_template)
        self.various = QLineEdit(settings.various_name)
        form.addRow("Album:", self.album_t)
        form.addRow("Sampler:", self.comp_t)
        form.addRow("Einzeltitel:", self.single_t)
        form.addRow("Interpret bei Samplern:", self.various)
        form.addRow(self._hint("Platzhalter: {Kategorie} {Interpret} {Album} {Jahr} {CD} {Nr} {Titel} "
                               "{Titelinterpret} {Genre} {Komponist} {Albuminterpret}. Teile in "
                               "[eckigen Klammern] entfallen, wenn ein Platzhalter darin leer ist."))
        v.addWidget(box)
        box = QGroupBox("Ablage-Regeln (laufen nach den Tag-Regeln, wenn Alben gebildet sind)")
        vb = QVBoxLayout(box)
        self.place_rules = RuleListEditor(settings.placement_rules, rules.PLACEMENT_FIELDS,
                                          rules.PLACEMENT_ACTIONS)
        vb.addWidget(self.place_rules)
        v.addWidget(box, 2)
        box = QGroupBox("Kategorien (bisheriger Hauptordner → Kategorie im Ziel; leer = keine Kategorie)")
        vb = QVBoxLayout(box)
        names = sorted(set(top_folders) | set(settings.category_map))
        self.cat_table = QTableWidget(len(names), 2)
        self.cat_table.setHorizontalHeaderLabels(["Bisheriger Ordner", "Kategorie"])
        self.cat_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.cat_table.verticalHeader().hide()
        for r, name in enumerate(names):
            a = QTableWidgetItem(name)
            a.setFlags(a.flags() & ~Qt.ItemIsEditable)
            self.cat_table.setItem(r, 0, a)
            self.cat_table.setItem(r, 1, QTableWidgetItem(settings.category_map.get(name, name)))
        vb.addWidget(self.cat_table)
        v.addWidget(box, 1)
        self.tabs.addTab(w, "Ablage")

        # --- Allgemein
        w = QWidget()
        form = QFormLayout(w)
        self.write_tags = QCheckBox("Geänderte Tags in die Dateien schreiben")
        self.write_tags.setChecked(settings.write_tags)
        self.empty = QCheckBox("Leere Ordner in der Quelle nach dem Verschieben entfernen")
        self.empty.setChecked(settings.remove_empty_source_dirs)
        self.unsorted = QLineEdit(settings.unsorted_folder)
        self.dupfolder = QLineEdit(settings.duplicates_folder)
        self.acoustid = QLineEdit(settings.acoustid_key)
        self.acoustid.setEchoMode(QLineEdit.Password)
        self.acoustid.setPlaceholderText("für die Online-Erkennung (Etappe 2)")
        form.addRow(self.write_tags)
        form.addRow(self.empty)
        form.addRow("Ordner für Unbekanntes:", self.unsorted)
        form.addRow("Ordner für Duplikate:", self.dupfolder)
        form.addRow("AcoustID-Schlüssel:", self.acoustid)
        row = QHBoxLayout()
        for label, fn in (("Profil exportieren …", self.export_profile),
                          ("Profil importieren …", self.import_profile),
                          ("Standardregeln wiederherstellen", self.reset_rules)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        form.addRow("Regel-Profil:", row)
        form.addRow(self._hint("Ein Profil enthält alle Regeln, Schreibweisen, Duplikat-Einstellungen, "
                               "Vorlagen und Kategorien – zum Sichern oder Weitergeben."))
        self.tabs.addTab(w, "Allgemein")

        self.tabs.setCurrentIndex(start_tab)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Übernehmen")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    @staticmethod
    def _hint(text):
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: gray")
        return lbl

    def _add_alias(self, field, variant, canonical):
        r = self.alias_table.rowCount()
        self.alias_table.insertRow(r)
        self.alias_table.setCellWidget(r, 0, combo(FIELD_LABELS_ALIAS, field))
        self.alias_table.setItem(r, 1, QTableWidgetItem(variant))
        self.alias_table.setItem(r, 2, QTableWidgetItem(canonical))

    def _suggest_variants(self):
        from .similar_ui import SimilarDialog
        existing = {(self.alias_table.cellWidget(r, 0).currentData(),
                     (self.alias_table.item(r, 1).text() if self.alias_table.item(r, 1) else "").lower())
                    for r in range(self.alias_table.rowCount())}
        d = SimilarDialog(self.variants_provider, existing, self)
        d.exec()
        for field, variant, canonical in d.result_rows:
            self._add_alias(field, variant, canonical)
        if d.result_rows:
            self.alias_table.scrollToBottom()
            QMessageBox.information(self, "Schreibweisen",
                                    f"{len(d.result_rows)} Schreibweisen eingetragen. Sie wirken, "
                                    "sobald du dieses Fenster mit „Übernehmen“ schließt.")

    def _collect(self, s: Settings):
        s.tag_rules = self.tag_rules.value()
        s.placement_rules = self.place_rules.value()
        s.auto_unify = self.auto_unify.isChecked()
        aliases: dict = {}
        for r in range(self.alias_table.rowCount()):
            f = self.alias_table.cellWidget(r, 0).currentData()
            var = (self.alias_table.item(r, 1).text() if self.alias_table.item(r, 1) else "").strip()
            can = (self.alias_table.item(r, 2).text() if self.alias_table.item(r, 2) else "").strip()
            if var and can:
                aliases.setdefault(f, {})[var] = can
        s.aliases = aliases
        prefs = [self.prefs.item(i).data(Qt.UserRole) for i in range(self.prefs.count())
                 if self.prefs.item(i).checkState() == Qt.Checked]
        s.duplicates = {
            "enabled": self.dup_enabled.isChecked(), "match_album": self.dup_album.isChecked(),
            "ignore_brackets": self.dup_brackets.isChecked(),
            "duration_tolerance": self.dup_tol.value(), "use_fingerprint": self.dup_fp.isChecked(),
            "fingerprint_threshold": self.dup_thr.value(), "preferences": prefs,
            "preferred_folders": [l.strip() for l in self.pref_folders.toPlainText().splitlines()
                                  if l.strip()],
            "action": next(k for k, rb in self.dup_actions.items() if rb.isChecked()),
        }
        s.album_template = self.album_t.text().strip() or Settings.album_template
        s.compilation_template = self.comp_t.text().strip() or Settings.compilation_template
        s.single_template = self.single_t.text().strip() or Settings.single_template
        s.various_name = self.various.text().strip() or "Diverse Interpreten"
        s.category_map = {self.cat_table.item(r, 0).text(): self.cat_table.item(r, 1).text().strip()
                          for r in range(self.cat_table.rowCount())}
        s.write_tags = self.write_tags.isChecked()
        s.remove_empty_source_dirs = self.empty.isChecked()
        s.unsorted_folder = self.unsorted.text().strip() or "_Unsortiert"
        s.duplicates_folder = self.dupfolder.text().strip() or "_Duplikate"
        s.acoustid_key = self.acoustid.text().strip()

    def accept(self):
        self._collect(self.s)
        self.s.save()
        super().accept()

    def export_profile(self):
        path, _ = QFileDialog.getSaveFileName(self, "Profil exportieren", "Tonarchiv-Profil.json",
                                              "Profil (*.json)")
        if path:
            tmp = copy.deepcopy(self.s)
            self._collect(tmp)
            tmp.export_profile(path)

    def import_profile(self):
        path, _ = QFileDialog.getOpenFileName(self, "Profil importieren", "", "Profil (*.json)")
        if not path:
            return
        try:
            self.s.import_profile(path)
        except Exception as exc:
            QMessageBox.warning(self, "Profil", f"Import nicht möglich: {exc}")
            return
        self.s.save()
        QMessageBox.information(self, "Profil", "Profil übernommen.")
        super().accept()

    def reset_rules(self):
        if QMessageBox.question(self, "Standardregeln",
                                "Tag-Regeln, Ablage-Regeln und Duplikat-Einstellungen auf den "
                                "Auslieferungszustand zurücksetzen?") == QMessageBox.Yes:
            self.s.reset_rules()
            self.s.save()
            super().accept()


class ViewEditor(RuleEditor):
    def __init__(self, view: dict, parent=None):
        super().__init__(view, rules.VIEW_FIELDS, None, parent, title="Ansicht bearbeiten")

    def result_view(self) -> dict:
        r = self.result_rule()
        return {"name": r["name"], "match": r["match"], "conditions": r["conditions"]}

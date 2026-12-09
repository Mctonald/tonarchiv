"""Hauptfenster der Workbench."""
from __future__ import annotations

import csv
import os
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow,
                               QMenu, QMessageBox, QProgressBar, QPushButton, QSplitter,
                               QTableView, QVBoxLayout, QWidget)

from .. import __version__, fingerprint, online, rules
from ..similar import field_values
from ..config import Settings, app_dir
from ..config import GENRE_CATEGORY
from ..executor import Journal, execute, space_needed, undo, work_items
from ..planner import (CHECK, DUPLICATE, OK, STATUS_LABEL, UNCHANGED, UNKNOWN,
                       duplicate_candidates, make_plan, plan_extras)
from ..scanner import ScanResult, scan
from .dialogs import HistoryDialog
from .filter_header import FilterHeader
from .models import COLUMNS, STATUS_COLOR, PlanFilter, PlanModel
from .rules_ui import RulesDialog, ViewEditor
from .tag_panel import TagPanel


class Worker(QObject):
    progress = Signal(int, int, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs

    def run(self):
        try:
            self.done.emit(self.fn(*self.args, progress=self.progress.emit, **self.kwargs))
        except Exception:
            self.failed.emit(traceback.format_exc())


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Tonarchiv {__version__} – Workbench für die Musiksammlung")
        self.resize(1500, 880)
        self.settings = Settings.load()
        self.journal = Journal()
        self.fp_cache = fingerprint.Cache(app_dir() / "fingerabdruecke.db")
        self.mb = online.MusicBrainz(app_dir() / "musicbrainz.db")
        self.online_years: dict = {}
        self.scan_result: ScanResult | None = None
        self.plan = None
        self.thread: QThread | None = None
        self.cancel = threading.Event()

        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)

        # Ordnerwahl
        self.src_edit = QLineEdit(self.settings.source)
        self.dst_edit = QLineEdit(self.settings.target)
        for label, edit in (("Quelle (bisherige Sammlung):", self.src_edit),
                            ("Ziel (neue Ordnerstruktur):", self.dst_edit)):
            row = QHBoxLayout()
            lbl = QLabel(label)
            lbl.setMinimumWidth(190)
            row.addWidget(lbl)
            row.addWidget(edit, 1)
            btn = QPushButton("Durchsuchen …")
            btn.clicked.connect(lambda _=False, e=edit: self.choose_dir(e))
            row.addWidget(btn)
            lay.addLayout(row)
            if edit is self.src_edit:
                self.src_is_cat = QCheckBox("Quellordner ist selbst eine Kategorie "
                                            "(z. B. E:\\Musik\\Filmmusik statt E:\\Musik)")
                self.src_is_cat.setChecked(self.settings.source_is_category)
                self.src_is_cat.toggled.connect(self.source_category_toggled)
                sub = QHBoxLayout()
                sub.addSpacing(196)
                sub.addWidget(self.src_is_cat)
                sub.addStretch()
                lay.addLayout(sub)

        row = QHBoxLayout()
        self.scan_btn = QPushButton("Einlesen")
        self.scan_btn.setDefault(True)
        self.scan_btn.clicked.connect(self.start_scan)
        self.fp_btn = QPushButton("Duplikate per Fingerabdruck prüfen")
        self.fp_btn.setEnabled(False)
        self.fp_btn.clicked.connect(self.start_fingerprints)
        self.year_btn = QPushButton("Fehlende Albumjahre online suchen")
        self.year_btn.setToolTip("Erscheinungsjahre bei MusicBrainz nachschlagen (Internet nötig, "
                                 "etwa 1 Album pro Sekunde, Ergebnisse werden gespeichert)")
        self.year_btn.setEnabled(False)
        self.year_btn.clicked.connect(self.start_year_lookup)
        rules_btn = QPushButton("Regeln …")
        rules_btn.clicked.connect(lambda: self.open_rules(0))
        history_btn = QPushButton("Verlauf / Rückgängig …")
        history_btn.clicked.connect(self.open_history)
        row.addWidget(self.scan_btn)
        row.addWidget(self.fp_btn)
        row.addWidget(self.year_btn)
        row.addStretch()
        row.addWidget(rules_btn)
        row.addWidget(history_btn)
        lay.addLayout(row)

        # Zusammenfassung, Ansichten, Suche
        row = QHBoxLayout()
        self.summary = QLabel("Noch nichts eingelesen.")
        self.summary.setTextFormat(Qt.RichText)
        row.addWidget(self.summary, 1)
        row.addWidget(QLabel("Ansicht:"))
        self.view_combo = QComboBox()
        self.view_combo.setMinimumWidth(200)
        self.view_combo.currentIndexChanged.connect(self.view_changed)
        row.addWidget(self.view_combo)
        view_btn = QPushButton("…")
        view_btn.setFixedWidth(30)
        view_btn.setToolTip("Ansichten verwalten")
        view_btn.clicked.connect(self.view_menu)
        row.addWidget(view_btn)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Suchen (Interpret, Album, Titel, Pfad) …")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda t: self.proxy.set_text(t))
        self.search.setMinimumWidth(260)
        row.addWidget(self.search)
        clear_btn = QPushButton("Filter leeren")
        clear_btn.setToolTip("Suche und alle Spaltenfilter zurücksetzen")
        clear_btn.clicked.connect(lambda: (self.search.clear(), self.filter_header.clear_filters()))
        row.addWidget(clear_btn)
        lay.addLayout(row)

        # Tabelle + Tag-Leiste
        self.model = PlanModel(self)
        self.model.edit_callback = self.apply_edit
        self.proxy = PlanFilter(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.filter_header = FilterHeader(self.table)
        self.table.setHorizontalHeader(self.filter_header)
        self.table.setModel(self.proxy)
        self.filter_header.set_filter_columns(len(COLUMNS))
        self.filter_header.filterChanged.connect(self.proxy.set_column_filter)
        self.table.horizontalScrollBar().valueChanged.connect(
            lambda _: self.filter_header.adjust_editors())
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for col, width in enumerate((85, 110, 160, 180, 50, 40, 210, 150, 360, 280, 220, 260, 85, 260)):
            self.table.setColumnWidth(col, width)
        self.table.selectionModel().selectionChanged.connect(self.selection_changed)
        self.panel = TagPanel()
        self.panel.apply.connect(self.apply_panel)
        self.panel.reset.connect(self.reset_selected)
        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(self.panel)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([1150, 330])
        lay.addWidget(split, 1)

        # Ausführen
        row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setFormat("%v / %m")
        self.progress.hide()
        self.progress_label = QLabel()
        self.cancel_btn = QPushButton("Abbrechen")
        self.cancel_btn.clicked.connect(self.cancel.set)
        self.cancel_btn.hide()
        self.export_btn = QPushButton("Vorschau als CSV …")
        self.export_btn.clicked.connect(self.export_csv)
        self.tags_btn = QPushButton("Nur Tags speichern")
        self.tags_btn.setToolTip("Tags schreiben, Dateien bleiben, wo sie sind")
        self.tags_btn.clicked.connect(lambda: self.start_execute(move=False))
        self.copy_btn = QPushButton("Als Kopie einsortieren")
        self.copy_btn.setToolTip("Dateien in die neue Struktur kopieren und dort die Tags schreiben – "
                                 "die bisherige Sammlung bleibt völlig unverändert")
        self.copy_btn.clicked.connect(lambda: self.start_execute(move=True, copy=True))
        self.run_btn = QPushButton("Einsortieren")
        self.run_btn.setToolTip("Tags schreiben und Dateien in die neue Struktur verschieben")
        self.run_btn.clicked.connect(lambda: self.start_execute(move=True))
        self.run_btn.setMinimumWidth(150)
        for b in (self.tags_btn, self.copy_btn, self.run_btn, self.export_btn):
            b.setEnabled(False)
        row.addWidget(self.progress, 1)
        row.addWidget(self.progress_label)
        row.addWidget(self.cancel_btn)
        row.addStretch()
        row.addWidget(self.export_btn)
        row.addWidget(self.tags_btn)
        row.addWidget(self.copy_btn)
        row.addWidget(self.run_btn)
        lay.addLayout(row)

        act = QAction(self)
        act.setShortcut(QKeySequence.Find)
        act.triggered.connect(self.search.setFocus)
        self.addAction(act)
        self.fill_views()

    # ---------------------------------------------------------------- Hilfen
    def choose_dir(self, edit: QLineEdit):
        d = QFileDialog.getExistingDirectory(self, "Ordner wählen", edit.text() or str(Path.home()))
        if d:
            edit.setText(os.path.normpath(d))

    def busy(self, on: bool, text: str = ""):
        for w in (self.scan_btn, self.src_edit, self.dst_edit):
            w.setEnabled(not on)
        for w in (self.run_btn, self.copy_btn, self.tags_btn, self.fp_btn, self.year_btn,
                  self.export_btn):
            w.setEnabled(not on and self.plan is not None)
        self.progress.setVisible(on)
        self.cancel_btn.setVisible(on)
        self.progress_label.setText(text)
        self.progress.setValue(0)

    def run_in_thread(self, fn, on_done, *args, **kwargs):
        self.cancel.clear()
        self.thread = QThread(self)
        self.worker = Worker(fn, *args, **kwargs)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.on_progress)
        self._on_done = on_done
        # gebundene Methode -> Aufruf im GUI-Thread (Lambdas würden im Worker-Thread laufen)
        self.worker.done.connect(self._dispatch_done)
        self.worker.failed.connect(self.on_failed)
        for sig in (self.worker.done, self.worker.failed):
            sig.connect(self.thread.quit)
        self.thread.start()

    def _dispatch_done(self, result):
        cb, self._on_done = self._on_done, None
        if cb:
            cb(result)

    def on_progress(self, n, total, name):
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(n)
        self.progress_label.setText(name[:60])

    def on_failed(self, text):
        self.busy(False)
        last = text.strip().splitlines()[-1] if text.strip() else text
        if last.startswith(("ConnectionError", "OSError", "URLError")):
            QMessageBox.warning(self, "Verbindung", last.split(":", 1)[-1].strip())
            return
        QMessageBox.critical(self, "Fehler", f"Es ist ein unerwarteter Fehler aufgetreten:\n\n{last}"
                             f"\n\nDetails:\n{text[-1500:]}")

    def check_dirs(self, need_target=True):
        src, dst = self.src_edit.text().strip(), self.dst_edit.text().strip()
        if not src or not Path(src).is_dir():
            QMessageBox.warning(self, "Quelle", "Bitte einen vorhandenen Quellordner wählen.")
            return None
        if need_target and not dst:
            QMessageBox.warning(self, "Ziel", "Bitte einen Zielordner wählen.")
            return None
        s = Path(src).resolve()
        d = Path(dst).resolve() if dst else s.parent / (s.name + "_neu")
        if s == d:
            QMessageBox.warning(self, "Ziel", "Quelle und Ziel dürfen nicht derselbe Ordner sein.")
            return None
        if d in s.parents:
            QMessageBox.warning(self, "Ziel", "Die Quelle darf nicht innerhalb des Zielordners liegen.")
            return None
        return s, d

    # ---------------------------------------------------------------- Ansichten
    def fill_views(self, select_name: str | None = None):
        self.view_combo.blockSignals(True)
        self.view_combo.clear()
        for v in rules.BUILTIN_VIEWS:
            self.view_combo.addItem(v["name"], v)
        if self.settings.views:
            self.view_combo.insertSeparator(self.view_combo.count())
            for v in self.settings.views:
                self.view_combo.addItem("★ " + v["name"], v)
        self.view_combo.blockSignals(False)
        if select_name:
            for i in range(self.view_combo.count()):
                d = self.view_combo.itemData(i)
                if d and d.get("name") == select_name:
                    self.view_combo.setCurrentIndex(i)
                    break
        self.view_changed()

    def view_changed(self):
        self.proxy.set_view(self.view_combo.currentData())

    def view_menu(self):
        menu = QMenu(self)
        a_new = menu.addAction("Neue Ansicht …")
        current = self.view_combo.currentData()
        own = current in self.settings.views
        a_edit = menu.addAction("Diese Ansicht bearbeiten …")
        a_edit.setEnabled(own)
        a_del = menu.addAction("Diese Ansicht löschen")
        a_del.setEnabled(own)
        chosen = menu.exec(self.cursor().pos())
        if chosen is a_new:
            base = dict(current or {}) if current and current.get("conditions") else \
                {"name": "Neue Ansicht", "match": "all", "conditions": []}
            base = {**base, "name": base["name"] + (" (eigene)" if current in rules.BUILTIN_VIEWS else "")}
            d = ViewEditor(base, self)
            if d.exec():
                v = d.result_view()
                self.settings.views.append(v)
                self.settings.save()
                self.fill_views(v["name"])
        elif chosen is a_edit and own:
            d = ViewEditor(current, self)
            if d.exec():
                i = self.settings.views.index(current)
                self.settings.views[i] = d.result_view()
                self.settings.save()
                self.fill_views(self.settings.views[i]["name"])
        elif chosen is a_del and own:
            self.settings.views.remove(current)
            self.settings.save()
            self.fill_views()

    # ---------------------------------------------------------------- Einlesen
    def start_scan(self):
        dirs = self.check_dirs(need_target=False)
        if not dirs:
            return
        src, dst = dirs
        if not self.dst_edit.text().strip():
            self.dst_edit.setText(str(dst))
        self.settings.source, self.settings.target = str(src), str(dst)
        self.settings.save()
        self.busy(True, "Lese Dateien …")
        self.run_in_thread(scan, self.on_scanned, src, exclude=[dst], cancel=self.cancel,
                           cache=app_dir() / "tags-zwischenspeicher.db")

    def on_scanned(self, result: ScanResult):
        if self.cancel.is_set():
            self.busy(False)
            self.progress_label.setText("Einlesen abgebrochen.")
            return
        self.scan_result = result
        for t in result.tracks:          # bekannte Fingerabdrücke aus dem Zwischenspeicher
            t.fingerprint = self.fp_cache.get(t)
        if self.settings.source_is_category:
            tops = [Path(self.settings.source).name]
        else:
            tops = sorted({t.top_folder for t in result.tracks if t.top_folder})
        new = [t for t in tops if t not in self.settings.category_map]
        for t in new:
            self.settings.category_map[t] = t
        self.settings.migrate()            # Audials-Aufnahmen: Kategorie aus dem Genre
        self.settings.save()
        self.online_years = {}
        self.replan()
        self.online_years = online.known_years(self.mb, self.plan)
        if self.online_years:
            self.replan()
        self.busy(False)
        if new:
            QMessageBox.information(
                self, "Kategorien",
                "Die bisherigen Hauptordner werden als Kategorien übernommen:\n\n  "
                + "\n  ".join(n + ("  → Kategorie aus dem Genre"
                                    if self.settings.category_map.get(n) == GENRE_CATEGORY else "")
                               for n in new)
                + "\n\nUnter „Regeln → Ablage“ kannst du sie umbenennen oder zusammenlegen "
                  "({Genre} = Kategorie aus dem Genre-Tag).")
        if self.settings.duplicates.get("enabled") and self.settings.duplicates.get("use_fingerprint"):
            self.start_fingerprints(auto=True)

    def replan(self):
        if not self.scan_result:
            return
        selected = {id(it.track) for it in self.selected_items()} if self.plan else set()
        self.plan = make_plan(self.scan_result.tracks, self.settings, Path(self.settings.target),
                              self.online_years)
        plan_extras(self.plan, self.scan_result.ignored, self.scan_result.source, self.settings)
        self.model.set_plan(self.plan, self.scan_result.source)
        self.update_summary()
        for w in (self.run_btn, self.copy_btn, self.tags_btn, self.fp_btn, self.year_btn,
                  self.export_btn):
            w.setEnabled(True)
        if selected:
            sm = self.table.selectionModel()
            from PySide6.QtCore import QItemSelection, QItemSelectionModel
            sel = QItemSelection()
            for row, it in enumerate(self.plan.items):
                if id(it.track) in selected:
                    idx = self.proxy.mapFromSource(self.model.index(row, 0))
                    if idx.isValid():
                        sel.select(idx, idx)
            sm.select(sel, QItemSelectionModel.Select | QItemSelectionModel.Rows)
        self.selection_changed()

    def update_summary(self):
        c = self.plan.counts()
        parts = [f"<b>{len(self.plan.items)}</b> Musikdateien"]
        for st in (OK, CHECK, UNKNOWN, DUPLICATE, UNCHANGED):
            if c.get(st):
                parts.append(f"<span style='color:{STATUS_COLOR[st]}'>■</span> "
                             f"{STATUS_LABEL[st]}: <b>{c[st]}</b>")
        extras = self.plan.extras
        if extras:
            covers = sum(1 for e in extras if e.kind == "begleit")
            lists = len(extras) - covers
            parts.append(f"+ {covers} Begleitdateien (Cover, Booklets)"
                         + (f", {lists} Wiedergabelisten" if lists else ""))
        rest = len(self.scan_result.ignored) - len(extras)
        if rest > 0:
            parts.append(f"{rest} andere Dateien bleiben liegen")
        self.summary.setText("&nbsp;&nbsp; ".join(parts))

    def source_category_toggled(self, on: bool):
        self.settings.source_is_category = on
        if on and self.settings.source:
            name = Path(self.settings.source).name
            self.settings.category_map.setdefault(name, name)
        self.settings.save()
        self.replan()

    # ---------------------------------------------------------------- Albumjahre online
    def start_year_lookup(self):
        if not self.plan:
            return
        reqs = online.album_requests(self.plan)
        todo = [r for r in reqs if self.mb.cached(r[0], r[1]) is None]
        if not reqs:
            QMessageBox.information(self, "Albumjahre", "Alle Alben haben bereits ein Jahr.")
            return
        if not todo:
            QMessageBox.information(self, "Albumjahre",
                                    f"Für {len(reqs)} Alben ohne Jahr wurde bereits gesucht; "
                                    "MusicBrainz kennt sie nicht.")
            return
        minutes = max(1, round(len(todo) * 2.5 / 60))
        if QMessageBox.question(self, "Albumjahre",
                                f"{len(todo)} Alben ohne Jahr werden bei MusicBrainz nachgeschlagen "
                                f"(etwa {minutes} Minute(n)). Es werden nur Interpret und Albumtitel "
                                "übertragen. Fortfahren?") != QMessageBox.Yes:
            return
        self.busy(True, "Frage MusicBrainz …")

        def done(found):
            self.online_years = online.known_years(self.mb, self.plan)
            self.busy(False)
            self.replan()
            open_ = sum(1 for r in todo if self.mb.cached(r[0], r[1]) is None)
            unknown = len(todo) - len(found) - open_
            msg = f"{len(found)} von {len(todo)} Alben haben jetzt ein Jahr."
            if unknown:
                msg += (f"\n\n{unknown} kennt MusicBrainz nicht – das Jahr bitte selbst eintragen "
                        "(Ansicht „Ohne Jahr“ oder Spaltenfilter Jahr = leer).")
            if open_:
                msg += (f"\n\n{open_} konnten nicht abgefragt werden (MusicBrainz überlastet oder "
                        "keine Verbindung) – einfach später noch einmal auf den Knopf klicken.")
            msg += "\n\nDie Jahre werden beim Speichern in die Tags geschrieben."
            if self.cancel.is_set():
                msg += " Abgebrochen."
            QMessageBox.information(self, "Albumjahre", msg)
        self.run_in_thread(online.fetch_years, done, self.mb, todo, cancel=self.cancel)

    # ---------------------------------------------------------------- Fingerabdrücke
    def start_fingerprints(self, auto=False):
        if not self.plan:
            return
        if not fingerprint.available():
            if not auto:
                QMessageBox.warning(self, "Fingerabdruck", "Das Programm fpcalc wurde nicht gefunden. "
                                    "Duplikate werden nur nach Interpret, Titel und Laufzeit erkannt.")
            return
        cands = [t for t in duplicate_candidates(self.plan, self.settings.duplicates) if not t.fingerprint]
        if not cands:
            if not auto:
                QMessageBox.information(self, "Fingerabdruck", "Alle möglichen Duplikate sind bereits geprüft.")
            return
        self.busy(True, "Berechne Fingerabdrücke …")

        def done(_n):
            self.busy(False)
            self.replan()
        self.run_in_thread(fingerprint.fingerprint_tracks, done, cands, cache=self.fp_cache,
                           cancel=self.cancel)

    # ---------------------------------------------------------------- Korrekturen
    def selected_items(self):
        if not self.plan:
            return []
        rows = {self.proxy.mapToSource(i).row() for i in self.table.selectionModel().selectedRows()}
        return [self.model.item(r) for r in sorted(rows) if r < len(self.plan.items)]

    def selection_changed(self, *args):
        self.panel.set_items(self.selected_items())

    def _set_override(self, it, field, value):
        it.track.overrides[field] = value

    def apply_panel(self, changes: dict):
        for it in self.selected_items():
            for f, v in changes.items():
                self._set_override(it, f, v)
        self.replan()

    def reset_selected(self):
        for it in self.selected_items():
            it.track.overrides.clear()
        self.replan()

    def apply_edit(self, items, field, value):
        for it in items:
            group = [x for x in self.plan.items if it.group and x.group == it.group] or [it]
            if field in ("year", "album"):
                for x in group:
                    self._set_override(x, field, value)
            elif field == "interpret":
                targets = group if it.kind in ("album", "compilation") else [it]
                for x in targets:
                    if x.kind in ("album", "compilation"):
                        self._set_override(x, "albumartist", value)
                        if x.interpret == x.meta.composer and x.meta.composer:
                            self._set_override(x, "composer", value)
                    elif x.interpret == x.meta.composer and x.meta.composer:
                        self._set_override(x, "composer", value)
                    else:
                        self._set_override(x, "artist", value)
            else:
                self._set_override(it, field, value)
        QTimer.singleShot(0, self.replan)   # nicht während setData das Modell neu aufbauen

    def context_menu(self, pos):
        items = self.selected_items()
        if not items:
            return
        menu = QMenu(self)
        a_cat = menu.addAction(f"Kategorie für {len(items)} Titel setzen …")
        a_int = menu.addAction("Interpret setzen …")
        a_alb = menu.addAction("Album setzen …")
        a_alias = menu.addAction("Schreibweise vereinheitlichen …")
        menu.addSeparator()
        a_skip = menu.addAction("Von der Ausführung ausschließen")
        a_incl = menu.addAction("Wieder einschließen")
        a_reset = menu.addAction("Eigene Korrekturen verwerfen")
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen in (a_cat, a_int, a_alb):
            label = {a_cat: "Kategorie", a_int: "Interpret", a_alb: "Album"}[chosen]
            current = {a_cat: items[0].category, a_int: items[0].meta.artist,
                       a_alb: items[0].meta.album}[chosen]
            value, ok = QInputDialog.getText(self, label, f"{label}:", text=current)
            if not ok:
                return
            field = {a_cat: "category", a_int: "artist", a_alb: "album"}[chosen]
            for it in items:
                self._set_override(it, field, value.strip())
                if field == "artist" and it.kind in ("album", "compilation"):
                    self._set_override(it, "albumartist", value.strip())
        elif chosen is a_alias:
            self.unify_dialog(items)
            return
        elif chosen is a_skip:
            for it in items:
                it.track.overrides["_skip"] = True
        elif chosen is a_incl:
            for it in items:
                it.track.overrides.pop("_skip", None)
        elif chosen is a_reset:
            for it in items:
                it.track.overrides.clear()
        self.replan()

    def unify_dialog(self, items):
        fields = {"artist": "Interpret", "albumartist": "Albuminterpret", "album": "Album",
                  "composer": "Komponist", "genre": "Genre"}
        field_label, ok = QInputDialog.getItem(self, "Schreibweise", "Welches Feld?",
                                               list(fields.values()), 0, False)
        if not ok:
            return
        field = next(k for k, v in fields.items() if v == field_label)
        values = sorted({getattr(it.meta, field) for it in items if getattr(it.meta, field)})
        if not values:
            return
        canon, ok = QInputDialog.getItem(self, "Schreibweise",
                                         f"Richtige Schreibweise für {len(values)} Varianten "
                                         "(wird dauerhaft in die Schreibweisen-Liste übernommen):",
                                         values, 0, True)
        if not ok or not canon.strip():
            return
        mapping = self.settings.aliases.setdefault(field, {})
        for v in values:
            if v != canon.strip():
                mapping[v] = canon.strip()
        self.settings.save()
        self.replan()

    # ---------------------------------------------------------------- Ausführen
    def start_execute(self, move: bool, copy: bool = False):
        if not self.plan:
            return
        todo = work_items(self.plan, move)
        if copy:
            todo = [i for i in todo if i.dest and i.dest != i.track.src]
        if not todo:
            QMessageBox.information(self, "Ausführen", "Es gibt nichts zu tun.")
            return
        space_text = ""
        if move:
            need, free = space_needed(self.plan, copy)
            gb = lambda b: f"{b / 1024 ** 3:.1f} GB".replace(".", ",")
            if need and free and need + 512 * 1024 ** 2 > free:
                QMessageBox.warning(self, "Zu wenig Platz",
                                    f"Auf dem Ziellaufwerk werden {gb(need)} gebraucht, frei sind "
                                    f"nur {gb(free)}.\n\nBitte Platz schaffen oder einen Zielordner "
                                    "auf einem anderen Laufwerk wählen. Es wurde nichts verändert.")
                return
            if need:
                space_text = f"Platzbedarf: {gb(need)} (frei: {gb(free)}).\n\n"
        if move:
            c = self.plan.counts()
            verb = "kopiert" if copy else "verschoben"
            msg = (f"{len(todo)} Dateien werden jetzt nach\n{self.plan.target}\n{verb}"
                   + (" und ihre Tags angepasst" if self.settings.write_tags else "") + ".\n\n"
                   f"Davon: {c.get(OK, 0)} sicher, {c.get(CHECK, 0)} zu prüfen, "
                   f"{c.get(UNKNOWN, 0)} nach _Unsortiert, {c.get(DUPLICATE, 0)} Duplikate.\n"
                   + (f"Dazu {len(self.plan.extras)} Begleitdateien (Cover, Booklets, Listen).\n"
                      if self.plan.extras else "") + "\n" + space_text)
            if copy:
                msg += ("Die bisherige Sammlung bleibt völlig unverändert – auch ihre Tags. "
                        "Auf dem Ziellaufwerk wird entsprechend viel Platz gebraucht.\n\n")
        else:
            msg = f"In {len(todo)} Dateien werden die Tags geändert. Die Dateien bleiben, wo sie sind.\n\n"
        msg += "Nichts wird gelöscht; der Lauf lässt sich im Verlauf komplett rückgängig machen. Fortfahren?"
        if QMessageBox.question(self, "Ausführen", msg) != QMessageBox.Yes:
            return
        self.busy(True, "Kopiere …" if copy else "Verschiebe …" if move else "Schreibe Tags …")
        self.run_in_thread(execute, lambda r: self.on_executed(r, move, copy), self.plan,
                           self.scan_result.source, self.journal, move=move, copy=copy,
                           remove_empty_dirs=self.settings.remove_empty_source_dirs, cancel=self.cancel)

    def on_executed(self, run_id, move, copy=False):
        run = next(r for r in self.journal.runs() if r.id == run_id)
        self.plan = None
        self.model.set_plan(None, Path())
        self.busy(False)
        done_text = "als Kopie einsortiert" if copy else "einsortiert" if move \
            else "mit neuen Tags gespeichert"
        text = (f"{run.moved} Dateien {done_text}."
                + (f"\n{run.errors} Dateien konnten nicht bearbeitet werden; Details im Verlauf."
                   if run.errors else "")
                + "\n\nDer Lauf kann unter „Verlauf / Rückgängig“ zurückgesetzt werden.")
        self.summary.setText(text.split("\n")[0])
        QMessageBox.information(self, "Fertig", text)
        if not move:
            # Tags neu einlesen, damit die Workbench den aktuellen Stand zeigt
            self.start_scan()

    # ---------------------------------------------------------------- Verlauf, Regeln, Export
    def open_history(self):
        HistoryDialog(self.journal, self.start_undo, self).exec()

    def start_undo(self, run_id, refresh):
        self.busy(True, "Setze zurück …")

        def done(result):
            self.busy(False)
            ok, failed = result
            refresh()
            QMessageBox.information(self, "Rückgängig",
                                    f"{ok} Dateien zurückgesetzt."
                                    + (f"\n{failed} Dateien konnten nicht zurückgesetzt werden "
                                       "(Details im Verlauf)." if failed else "")
                                    + "\n\nBitte neu einlesen, um den aktuellen Stand zu sehen.")
        self.run_in_thread(undo, done, run_id, self.journal)

    def open_rules(self, tab=0):
        tops = sorted({t.top_folder for t in self.scan_result.tracks if t.top_folder}) \
            if self.scan_result else []
        provider = (lambda f: field_values(self.plan.items, f)) if self.plan else None
        if RulesDialog(self.settings, tops, provider, self, start_tab=tab).exec():
            self.settings = Settings.load()
            self.fill_views()
            self.replan()

    def export_csv(self):
        if not self.plan:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Vorschau speichern",
                                              str(Path.home() / "Tonarchiv-Vorschau.csv"), "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow([c[0] for c in COLUMNS])
            for row in range(self.proxy.rowCount()):
                it = self.model.item(self.proxy.mapToSource(self.proxy.index(row, 0)).row())
                w.writerow([self.model._text(it, c) for c in range(len(COLUMNS))])

    def closeEvent(self, event):
        if self.thread and self.thread.isRunning():
            if QMessageBox.question(self, "Beenden", "Es läuft noch ein Vorgang. Abbrechen und beenden?") \
                    != QMessageBox.Yes:
                event.ignore()
                return
            self.cancel.set()
            self.thread.quit()
            self.thread.wait(10000)
        self.settings.source, self.settings.target = self.src_edit.text(), self.dst_edit.text()
        self.settings.save()
        event.accept()

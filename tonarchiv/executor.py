"""Ausführen eines Plans mit Protokoll (SQLite) und vollständigem Rückgängig-Machen."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import app_dir
from .planner import Plan, PlanItem
from .tags import read_tags, write_tags

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started REAL, finished REAL, source TEXT, target TEXT,
    state TEXT, moved INTEGER DEFAULT 0, errors INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER, seq INTEGER, src TEXT, dst TEXT,
    old_tags TEXT, new_tags TEXT, state TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS ops_run ON ops(run_id, seq);
"""
# Spalten ab 0.4: Art der Operation und Stand der Datei nach dem Lauf (für sicheres Rückgängig)
EXTRA_COLUMNS = {"runs": {"mode": "TEXT"},
                 "ops": {"kind": "TEXT", "after_size": "INTEGER", "after_mtime": "INTEGER"}}
MOVE, COPY, TAGS = "verschieben", "kopieren", "tags"
CHANGED_SINCE = "Datei wurde nach dem Lauf verändert – nicht zurückgesetzt"
# Zustände einer Operation
PLANNED, TAGGED, DONE, UNDONE, FAILED = "geplant", "tags", "erledigt", "rueckgaengig", "fehler"


@dataclass
class RunInfo:
    id: int
    started: float
    finished: float | None
    source: str
    target: str
    state: str
    moved: int
    errors: int
    mode: str = MOVE


class Journal:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else app_dir() / "protokoll.db"
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        for table, cols in EXTRA_COLUMNS.items():
            have = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
            for col, typ in cols.items():
                if col not in have:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        self.db.commit()
        self.lock = threading.Lock()

    def execute(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def runs(self) -> list[RunInfo]:
        rows = self.execute("SELECT id, started, finished, source, target, state, moved, errors, "
                            "COALESCE(mode, CASE WHEN target='(nur Tags)' THEN 'tags' "
                            "ELSE 'verschieben' END) FROM runs ORDER BY id DESC").fetchall()
        return [RunInfo(*r) for r in rows]

    def ops(self, run_id: int):
        return self.execute("SELECT id, src, dst, old_tags, new_tags, state FROM ops "
                            "WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()


# ------------------------------------------------------------------ Dateioperationen

def _same_volume(a: Path, b: Path) -> bool:
    try:
        return os.stat(a).st_dev == os.stat(_existing_parent(b)).st_dev
    except OSError:
        return False


def _existing_parent(p: Path) -> Path:
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_move(src: Path, dst: Path) -> None:
    """Verschiebt ohne zu überschreiben; zwischen Laufwerken mit Prüfsumme."""
    if dst.exists():
        raise FileExistsError(f"Ziel existiert bereits: {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if _same_volume(src, dst):
        os.rename(src, dst)
        return
    tmp = dst.with_name(dst.name + ".tonarchiv-tmp")
    shutil.copy2(src, tmp)
    if _sha256(src) != _sha256(tmp):
        tmp.unlink(missing_ok=True)
        raise IOError("Kopie fehlerhaft (Prüfsumme weicht ab)")
    os.rename(tmp, dst)
    os.remove(src)


def safe_copy(src: Path, dst: Path) -> None:
    """Kopiert ohne zu überschreiben und prüft die Kopie per Prüfsumme."""
    if dst.exists():
        raise FileExistsError(f"Ziel existiert bereits: {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tonarchiv-tmp")
    shutil.copy2(src, tmp)
    if _sha256(src) != _sha256(tmp):
        tmp.unlink(missing_ok=True)
        raise IOError("Kopie fehlerhaft (Prüfsumme weicht ab)")
    os.rename(tmp, dst)


def stamp(p: Path) -> tuple[int, int] | None:
    """Größe und Änderungszeit – daran erkennt Rückgängig spätere Änderungen."""
    try:
        st = p.stat()
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


def _unchanged(p: Path, size, mtime) -> bool:
    if size is None or mtime is None:          # Läufe vor Version 0.4: keine Angabe
        return True
    return stamp(p) == (size, mtime)


def _remove_empty_dirs(start: Path, stop: Path) -> None:
    """Entfernt leere Ordner von start aufwärts bis (ausschließlich) stop."""
    try:
        start, stop = start.resolve(), stop.resolve()
    except OSError:
        return
    while start != stop and stop in start.parents:
        try:
            if any(start.iterdir()):   # nur wirklich leere Ordner, nichts wird gelöscht
                return
            start.rmdir()
        except OSError:
            return
        start = start.parent


def _tag_snapshot(path: Path, fields) -> dict:
    cur = read_tags(path).fields()
    return {k: cur[k] for k in fields}


# ------------------------------------------------------------------ Ausführen

Progress = Callable[[int, int, str], None]


def work_items(plan: Plan, move: bool = True) -> list[PlanItem]:
    if move:
        return [i for i in plan.items if i.kind != "skip" and (i.changed_path or i.tag_changes)]
    return [i for i in plan.items if i.kind != "skip" and i.tag_changes]


def space_needed(plan: Plan, copy: bool) -> tuple[int, int]:
    """(benötigte Bytes auf dem Ziellaufwerk, freie Bytes). Verschieben auf demselben
    Laufwerk braucht keinen zusätzlichen Platz."""
    target = Path(plan.target)
    try:
        free = shutil.disk_usage(_existing_parent(target)).free
    except OSError:
        return 0, 0
    need = 0
    for it in work_items(plan, True):
        if not it.dest or not it.changed_path:
            continue
        if copy or not _same_volume(it.track.src, it.dest):
            need += it.track.size
    for e in getattr(plan, "extras", []):
        if copy or not _same_volume(e.src, e.dest):
            need += e.size
    return need, free


def _run_extras(plan: Plan, source: Path, journal: Journal, run_id: int, mode: str, start: int,
                remove_empty_dirs: bool, cancel) -> tuple[int, int]:
    done = errors = 0
    for n, e in enumerate(getattr(plan, "extras", []), start):
        if cancel is not None and cancel.is_set():
            break
        op_id = journal.execute(
            "INSERT INTO ops (run_id, seq, src, dst, old_tags, new_tags, state, kind) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (run_id, n, str(e.src), str(e.dest), "{}", "{}", PLANNED, mode)).lastrowid
        try:
            if mode == COPY:
                safe_copy(e.src, e.dest)
            else:
                safe_move(e.src, e.dest)
                if remove_empty_dirs:
                    _remove_empty_dirs(e.src.parent, source)
            size, mtime = stamp(e.dest) or (None, None)
            journal.execute("UPDATE ops SET state=?, after_size=?, after_mtime=? WHERE id=?",
                            (DONE, size, mtime, op_id))
            done += 1
        except Exception as exc:
            errors += 1
            journal.execute("UPDATE ops SET state=?, error=? WHERE id=?",
                            (FAILED, f"{type(exc).__name__}: {exc}", op_id))
    return done, errors


def execute(plan: Plan, source: Path, journal: Journal, *, move: bool = True,
            copy: bool = False, remove_empty_dirs: bool = True,
            progress: Progress | None = None, cancel: threading.Event | None = None) -> int:
    """move=True: verschieben; copy=True: in die neue Struktur kopieren (Original bleibt
    unverändert, Tags werden nur in der Kopie geändert); move=False: nur Tags schreiben."""
    mode = COPY if copy else MOVE if move else TAGS
    work = work_items(plan, move or copy)
    if copy:
        work = [i for i in work if i.dest and i.dest != i.track.src]
    run_id = journal.execute(
        "INSERT INTO runs (started, source, target, state, mode) VALUES (?,?,?,?,?)",
        (time.time(), str(source), "(nur Tags)" if mode == TAGS else str(plan.target),
         "laeuft", mode)).lastrowid
    moved = errors = 0
    for n, it in enumerate(work, 1):
        if cancel is not None and cancel.is_set():
            break
        src = it.track.src
        dst = it.dest if mode != TAGS else src
        changes = it.tag_changes
        op_id = None
        try:
            old = _tag_snapshot(src, changes.keys()) if changes else {}
            op_id = journal.execute(
                "INSERT INTO ops (run_id, seq, src, dst, old_tags, new_tags, state, kind) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (run_id, n, str(src), str(dst), json.dumps(old, ensure_ascii=False),
                 json.dumps(changes, ensure_ascii=False), PLANNED, mode)).lastrowid
            if mode == COPY:
                safe_copy(src, dst)
                journal.execute("UPDATE ops SET state=? WHERE id=?", (TAGGED, op_id))
                if changes:
                    write_tags(dst, changes)
                final = dst
            else:
                if changes:
                    write_tags(src, changes)
                    journal.execute("UPDATE ops SET state=? WHERE id=?", (TAGGED, op_id))
                final = src
                if mode == MOVE and it.changed_path:
                    safe_move(src, dst)
                    final = dst
                    if remove_empty_dirs:
                        _remove_empty_dirs(src.parent, source)
            size, mtime = stamp(final) or (None, None)
            journal.execute("UPDATE ops SET state=?, after_size=?, after_mtime=? WHERE id=?",
                            (DONE, size, mtime, op_id))
            moved += 1
        except Exception as exc:
            errors += 1
            msg = f"{type(exc).__name__}: {exc}"
            if op_id is None:
                journal.execute("INSERT INTO ops (run_id, seq, src, dst, state, error, kind) "
                                "VALUES (?,?,?,?,?,?,?)",
                                (run_id, n, str(src), str(dst), FAILED, msg, mode))
            else:
                journal.execute("UPDATE ops SET state=?, error=? WHERE id=?", (FAILED, msg, op_id))
        if progress:
            progress(n, len(work), src.name)
    if mode != TAGS:
        if progress:
            progress(len(work), len(work), "Begleitdateien (Cover, Booklets) …")
        d, e = _run_extras(plan, source, journal, run_id, mode, len(work) + 1, remove_empty_dirs,
                           cancel)
        moved += d
        errors += e
    state = "abgebrochen" if cancel is not None and cancel.is_set() else "fertig"
    journal.execute("UPDATE runs SET finished=?, state=?, moved=?, errors=? WHERE id=?",
                    (time.time(), state, moved, errors, run_id))
    return run_id


def undo(run_id: int, journal: Journal, progress: Progress | None = None) -> tuple[int, int]:
    """Setzt einen Lauf zurück: Dateien an den alten Ort, alte Tags wiederherstellen,
    Kopien entfernen. Dateien, die seit dem Lauf verändert wurden, bleiben unangetastet."""
    run = journal.execute("SELECT target, state FROM runs WHERE id=?", (run_id,)).fetchone()
    if not run:
        raise ValueError("Lauf nicht gefunden")
    target = Path(run[0])
    ops = journal.execute("SELECT id, src, dst, old_tags, new_tags, state, kind, after_size, "
                          "after_mtime FROM ops WHERE run_id=? ORDER BY seq DESC", (run_id,)).fetchall()
    ok = failed = 0
    for n, (op_id, src, dst, old_tags, new_tags, state, kind, size, mtime) in enumerate(ops, 1):
        if state not in (DONE, TAGGED, FAILED):
            continue
        src, dst = Path(src), Path(dst)
        try:
            if kind == COPY:
                if state == FAILED:          # nichts kopiert – vorhandene Dateien nie löschen
                    journal.execute("UPDATE ops SET state=? WHERE id=?", (UNDONE, op_id))
                    ok += 1
                    continue
                if dst.exists():
                    if state == DONE and not _unchanged(dst, size, mtime):
                        raise RuntimeError(CHANGED_SINCE)
                    if src.exists() or state != DONE:
                        dst.unlink()
                        _remove_empty_dirs(dst.parent, target)
                    else:
                        raise RuntimeError("Original fehlt – Kopie bleibt erhalten")
                journal.execute("UPDATE ops SET state=? WHERE id=?", (UNDONE, op_id))
                ok += 1
                continue
            current = src
            if src != dst and dst.exists() and not src.exists():
                if state == DONE and not _unchanged(dst, size, mtime):
                    raise RuntimeError(CHANGED_SINCE)
                safe_move(dst, src)
                _remove_empty_dirs(dst.parent, target)
            elif src == dst and state == DONE and not _unchanged(src, size, mtime):
                raise RuntimeError(CHANGED_SINCE)
            old = json.loads(old_tags or "{}")
            if old and json.loads(new_tags or "{}") and current.exists():
                # nur bei geschriebenen Tags zurückschreiben
                if state in (DONE, TAGGED):
                    write_tags(current, old)
            journal.execute("UPDATE ops SET state=? WHERE id=?", (UNDONE, op_id))
            ok += 1
        except Exception as exc:
            failed += 1
            journal.execute("UPDATE ops SET error=? WHERE id=?",
                            (f"Rückgängig fehlgeschlagen: {exc}", op_id))
        if progress:
            progress(n, len(ops), src.name)
    journal.execute("UPDATE runs SET state=? WHERE id=?",
                    ("zurueckgesetzt" if not failed else "teilweise zurueckgesetzt", run_id))
    return ok, failed

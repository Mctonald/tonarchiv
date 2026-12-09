"""Einlesen eines Quellordners."""
from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .tags import AUDIO_EXTENSIONS, TagInfo, read_tags


@dataclass
class Track:
    src: Path
    rel: Path                      # relativ zur Quelle
    size: int
    mtime: float
    tags: TagInfo = field(default_factory=TagInfo)
    overrides: dict = field(default_factory=dict)
    fingerprint: list | None = None    # Chromaprint-Rohdaten, bei Bedarf berechnet

    @property
    def ext(self) -> str:
        return self.src.suffix.lower()

    @property
    def top_folder(self) -> str:
        return self.rel.parts[0] if len(self.rel.parts) > 1 else ""


@dataclass
class ScanResult:
    source: Path
    tracks: list[Track]
    ignored: list[Path]            # keine Musikdateien (Playlisten, Bilder, ...)


def _walk(source: Path, exclude: list[Path]):
    excl = [os.path.normcase(str(p)) for p in exclude]
    for root, dirs, files in os.walk(source):
        nroot = os.path.normcase(root)
        dirs[:] = sorted(d for d in dirs
                         if not d.startswith(".") and d.lower() not in
                         ("$recycle.bin", "system volume information")
                         and os.path.normcase(os.path.join(root, d)) not in excl)
        if any(nroot == e or nroot.startswith(e + os.sep) for e in excl):
            continue
        for f in sorted(files):
            yield Path(root) / f


class TagCache:
    """Merkt sich gelesene Tags je Datei (Pfad, Größe, Änderungszeit). Ein erneutes Einlesen
    liest nur neue oder geänderte Dateien – bei zehntausenden Titeln Sekunden statt Minuten."""

    def __init__(self, path: str | Path):
        import sqlite3
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS tags (path TEXT PRIMARY KEY, size INTEGER, "
                        "mtime INTEGER, data TEXT)")
        self.rows = {r[0]: (r[1], r[2], r[3]) for r in
                     self.db.execute("SELECT path, size, mtime, data FROM tags")}
        self.new: list[tuple] = []
        self.lock = threading.Lock()

    @staticmethod
    def _key(p: Path) -> str:
        return os.path.normcase(str(p))

    def get(self, p: Path, size: int, mtime_ns: int) -> TagInfo | None:
        row = self.rows.get(self._key(p))
        if not row or row[0] != size or row[1] != mtime_ns:
            return None
        try:
            data = json.loads(row[2])
            return TagInfo(**{k: v for k, v in data.items() if k in TagInfo.__dataclass_fields__})
        except (ValueError, TypeError):
            return None

    def put(self, p: Path, size: int, mtime_ns: int, tags: TagInfo) -> None:
        if not tags.readable:
            return
        with self.lock:
            self.new.append((self._key(p), size, mtime_ns, json.dumps(asdict(tags), ensure_ascii=False)))

    def save(self) -> None:
        with self.lock:
            if self.new:
                self.db.executemany("INSERT OR REPLACE INTO tags VALUES (?,?,?,?)", self.new)
                self.db.commit()
                self.new = []


def scan(source: str | Path, exclude: list[str | Path] = (),
         progress: Callable[[int, int, str], None] | None = None,
         cancel: threading.Event | None = None, workers: int = 8,
         cache: "TagCache | str | Path | None" = None) -> ScanResult:
    source = Path(source)
    if cache is not None and not isinstance(cache, TagCache):
        try:
            cache = TagCache(cache)
        except Exception:
            cache = None
    audio, ignored = [], []
    for p in _walk(source, [Path(e) for e in exclude]):
        if p.suffix.lower() in AUDIO_EXTENSIONS:
            audio.append(p)
        elif p.name.lower() not in ("desktop.ini", "thumbs.db"):
            ignored.append(p)
    total = len(audio)
    tracks: list[Track | None] = [None] * total
    done = 0
    lock = threading.Lock()

    def work(i_p):
        nonlocal done
        i, p = i_p
        if cancel is not None and cancel.is_set():
            return
        try:
            st = p.stat()
            size, mtime, mtime_ns = st.st_size, st.st_mtime, st.st_mtime_ns
        except OSError:
            size, mtime, mtime_ns = 0, 0.0, 0
        tags = cache.get(p, size, mtime_ns) if cache is not None and size else None
        if tags is None:
            tags = read_tags(p)
            if cache is not None and size:
                cache.put(p, size, mtime_ns, tags)
        tracks[i] = Track(src=p, rel=p.relative_to(source), size=size, mtime=mtime, tags=tags)
        with lock:
            done += 1
            if progress and (done % 25 == 0 or done == total):
                progress(done, total, str(p.name))

    if progress:
        progress(0, total, f"{total} Musikdateien gefunden …")
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, enumerate(audio)))
    if cache is not None:
        cache.save()
    return ScanResult(source=source, tracks=[t for t in tracks if t is not None],
                      ignored=ignored)

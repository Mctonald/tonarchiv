"""Einlesen eines Quellordners."""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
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


def scan(source: str | Path, exclude: list[str | Path] = (),
         progress: Callable[[int, int, str], None] | None = None,
         cancel: threading.Event | None = None, workers: int = 8) -> ScanResult:
    source = Path(source)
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
            size, mtime = st.st_size, st.st_mtime
        except OSError:
            size, mtime = 0, 0.0
        tracks[i] = Track(src=p, rel=p.relative_to(source), size=size, mtime=mtime,
                          tags=read_tags(p))
        with lock:
            done += 1
            if progress and (done % 25 == 0 or done == total):
                progress(done, total, str(p.name))

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, enumerate(audio)))
    return ScanResult(source=source, tracks=[t for t in tracks if t is not None],
                      ignored=ignored)

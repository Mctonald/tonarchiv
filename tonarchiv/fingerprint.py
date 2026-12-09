"""Audio-Fingerabdruck (Chromaprint) zur Bestätigung von Duplikaten – lokal, ohne Internet.

Verwendet fpcalc (wird mit der Windows-Anwendung ausgeliefert) oder, falls vorhanden,
ffmpeg mit Chromaprint-Unterstützung.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LENGTH = 120          # Sekunden Audio für den Abdruck
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _bundled_fpcalc() -> str | None:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    for cand in (base / "fpcalc.exe", base / "fpcalc", Path(sys.executable).parent / "fpcalc.exe"):
        if cand.exists():
            return str(cand)
    return shutil.which("fpcalc")


def available() -> str | None:
    """'fpcalc', 'ffmpeg' oder None."""
    if _bundled_fpcalc():
        return "fpcalc"
    ff = shutil.which("ffmpeg")
    if ff:
        try:
            out = subprocess.run([ff, "-hide_banner", "-muxers"], capture_output=True, text=True,
                                 timeout=10, creationflags=_NO_WINDOW).stdout
            if "chromaprint" in out:
                return "ffmpeg"
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def compute(path: str | Path) -> list[int] | None:
    tool = available()
    try:
        if tool == "fpcalc":
            out = subprocess.run([_bundled_fpcalc(), "-raw", "-json", "-length", str(LENGTH),
                                  str(path)], capture_output=True, text=True, timeout=60,
                                 creationflags=_NO_WINDOW)
            if out.returncode != 0:
                return None
            return json.loads(out.stdout)["fingerprint"]
        if tool == "ffmpeg":
            out = subprocess.run(["ffmpeg", "-loglevel", "error", "-t", str(LENGTH), "-i", str(path),
                                  "-f", "chromaprint", "-fp_format", "raw", "-"],
                                 capture_output=True, timeout=60, creationflags=_NO_WINDOW)
            data = out.stdout
            if out.returncode != 0 or len(data) < 4:
                return None
            n = len(data) // 4
            return list(struct.unpack(f"<{n}I", data[: n * 4]))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        return None
    return None


def similarity(a: list[int], b: list[int], max_offset: int = 20) -> float:
    """Anteil übereinstimmender Bits (0..1) bei bester Verschiebung bis ±max_offset."""
    if not a or not b:
        return 0.0
    best = 0.0
    for off in range(-max_offset, max_offset + 1):
        if off >= 0:
            x, y = a[off:], b
        else:
            x, y = a, b[-off:]
        n = min(len(x), len(y))
        if n < 20:
            continue
        diff = sum(bin((x[i] ^ y[i]) & 0xFFFFFFFF).count("1") for i in range(n))
        score = 1 - diff / (32 * n)
        if score > best:
            best = score
    # zufällige Signale liegen bei etwa 0.5 -> auf 0..1 strecken
    return max(0.0, (best - 0.5) * 2)


class Cache:
    """Speichert Abdrücke je Datei (Pfad + Größe + Änderungszeit)."""

    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS fp (key TEXT PRIMARY KEY, data TEXT)")
        self.lock = threading.Lock()

    @staticmethod
    def key(track) -> str:
        return f"{os.path.normcase(str(track.src))}|{track.size}|{int(track.mtime)}"

    def get(self, track):
        with self.lock:
            row = self.db.execute("SELECT data FROM fp WHERE key=?", (self.key(track),)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, track, fp):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO fp VALUES (?,?)",
                            (self.key(track), json.dumps(fp)))
            self.db.commit()


def fingerprint_tracks(tracks, cache: Cache | None = None, progress=None, cancel=None,
                       workers: int = 4) -> int:
    """Berechnet fehlende Abdrücke für die übergebenen Titel. Rückgabe: Anzahl berechnet."""
    todo = []
    for t in tracks:
        if t.fingerprint:
            continue
        cached = cache.get(t) if cache else None
        if cached:
            t.fingerprint = cached
        else:
            todo.append(t)
    done = 0
    lock = threading.Lock()

    def work(t):
        nonlocal done
        if cancel is not None and cancel.is_set():
            return
        fp = compute(t.src)
        if fp:
            t.fingerprint = fp
            if cache:
                cache.put(t, fp)
        with lock:
            done += 1
            if progress:
                progress(done, len(todo), t.src.name)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, todo))
    return done

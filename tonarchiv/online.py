"""Online-Abgleich mit MusicBrainz: Erscheinungsjahr von Alben ergänzen.

MusicBrainz erlaubt höchstens eine Anfrage pro Sekunde; Ergebnisse werden dauerhaft
zwischengespeichert, damit jede Kombination aus Interpret und Album nur einmal gefragt wird.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import __version__, parse

API = "https://musicbrainz.org/ws/2/release-group/"
USER_AGENT = f"Tonarchiv/{__version__} ( https://github.com/Mctonald/tonarchiv )"
_LUCENE = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')
VARIOUS_MB = "Various Artists"


def key(artist: str, album: str) -> str:
    return f"{parse.norm_key(artist)}|{parse.norm_key(album)}"


def _q(text: str) -> str:
    return _LUCENE.sub(r"\\\1", text)


def best_year(data: dict, artist: str, album: str) -> int:
    """Wählt aus einer MusicBrainz-Antwort das passende Release-Group-Jahr."""
    want_album = parse.norm_key(parse.strip_year(album))
    want_artist = parse.norm_key(artist)
    years = []
    for rg in data.get("release-groups", []):
        try:
            score = int(rg.get("score", 0))
        except (TypeError, ValueError):
            score = 0
        if score < 85:
            continue
        if parse.norm_key(rg.get("title", "")) != want_album:
            continue
        credit = " ".join((c.get("name") or (c.get("artist") or {}).get("name", ""))
                          + c.get("joinphrase", "") for c in rg.get("artist-credit", []))
        if want_artist and parse.norm_key(credit) != want_artist \
                and want_artist not in parse.norm_key(credit):
            continue
        m = re.match(r"(\d{4})", rg.get("first-release-date") or "")
        if m:
            years.append(int(m.group(1)))
    return min(years) if years else 0


class MusicBrainz:
    def __init__(self, cache_path: str | Path):
        self.db = sqlite3.connect(str(cache_path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS years (key TEXT PRIMARY KEY, year INTEGER, "
                        "checked REAL)")
        self.lock = threading.Lock()
        self._last = 0.0

    def cached(self, artist: str, album: str) -> int | None:
        with self.lock:
            row = self.db.execute("SELECT year FROM years WHERE key=?",
                                  (key(artist, album),)).fetchone()
        return None if row is None else row[0]

    def _store(self, artist, album, year):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO years VALUES (?,?,?)",
                            (key(artist, album), year, time.time()))
            self.db.commit()

    def _get(self, query: str) -> dict:
        wait = 1.1 - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        url = API + "?" + urllib.parse.urlencode({"query": query, "fmt": "json", "limit": 10})
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                   "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        finally:
            self._last = time.time()

    def lookup_year(self, artist: str, album: str, various: bool = False) -> int | None:
        """Jahr oder 0 (nicht gefunden). None = Abfrage fehlgeschlagen (nicht gespeichert)."""
        c = self.cached(artist, album)
        if c is not None:
            return c
        title = parse.strip_year(album)
        mb_artist = VARIOUS_MB if various else artist
        query = f'releasegroup:"{_q(title)}"'
        if mb_artist:
            query += f' AND artist:"{_q(mb_artist)}"'
        try:
            data = self._get(query)
        except Exception:
            return None
        year = best_year(data, "" if various else artist, title)
        self._store(artist, album, year)
        return year


def album_requests(plan, only_missing: bool = True) -> list[tuple[str, str, bool]]:
    """Eindeutige (Interpret, Album, Sampler?) aus dem Plan, deren Jahr fehlt."""
    seen, out = set(), []
    for it in plan.items:
        m = it.meta
        if not m.album or it.kind in ("unsorted", "skip"):
            continue
        if only_missing and m.year:
            continue
        artist = m.albumartist or m.artist
        various = m.various
        k = key("" if various else artist, m.album)
        if k in seen:
            continue
        seen.add(k)
        out.append(("" if various else artist, m.album, various))
    return out


def fetch_years(client: MusicBrainz, requests, progress=None, cancel=None) -> dict:
    """Fragt fehlende Jahre ab. Rückgabe: {key: Jahr} (nur gefundene)."""
    found, failed = {}, 0
    for n, (artist, album, various) in enumerate(requests, 1):
        if cancel is not None and cancel.is_set():
            break
        y = client.lookup_year(artist, album, various)
        if y is None:
            failed += 1
            if failed >= 5 and failed == n:      # keine Verbindung
                raise ConnectionError("MusicBrainz ist nicht erreichbar. Besteht eine "
                                      "Internetverbindung?")
        elif y:
            found[key(artist, album)] = y
        if progress:
            progress(n, len(requests), f"{artist} – {album}" if artist else album)
    return found


def known_years(client: MusicBrainz, plan) -> dict:
    """Bereits zwischengespeicherte Jahre für den Plan (ohne Internet)."""
    out = {}
    for artist, album, various in album_requests(plan):
        y = client.cached(artist, album)
        if y:
            out[key(artist, album)] = y
    return out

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
import urllib.error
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


_SUFFIX = re.compile(
    r"\s*(?:[\(\[][^\)\]]*\b(?:soundtrack|score|motion picture|filmmusik|o\.?s\.?t\.?|"
    r"remaster(?:ed)?|deluxe|expanded|anniversary)\b[^\)\]]*[\)\]]"
    r"|\s-\s+(?:original\s+)?(?:soundtrack|filmmusik|score|o\.?s\.?t\.?)(?:\s+.*)?)\s*$",
    re.IGNORECASE)
_ARTIST_SPLIT = re.compile(r"\s*(?:,|;|/|\bfeat\.?|\bft\.?|\bfeaturing\b|\bund\b|\band\b|"
                           r"\bwith\b|\bmit\b|\bx\b)\s*", re.IGNORECASE)
_SKIP_TYPES = {"audiobook", "spokenword", "audio drama", "interview"}


def strip_suffix(album: str) -> str:
    """'Cars 2 (Original Motion Picture Soundtrack)' -> 'Cars 2'."""
    t = parse.strip_year(album or "")
    for _ in range(2):
        t2 = _SUFFIX.sub("", t).strip()
        if not t2 or t2 == t:
            break
        t = t2
    return t


def main_artist(artist: str) -> str:
    """Erster genannter Interpret: 'Frank Sinatra, Count Basie' -> 'Frank Sinatra'."""
    parts = [p for p in _ARTIST_SPLIT.split(artist or "") if p and p.strip()]
    return parts[0].strip() if parts else (artist or "").strip()


def _title_match(want: str, got: str) -> int:
    """2 = gleicher Titel, 1 = gesuchter Titel steckt im gefundenen, 0 = passt nicht."""
    wf, ws = parse.norm_key(parse.strip_year(want)), parse.norm_key(strip_suffix(want))
    gf, gs = parse.norm_key(got), parse.norm_key(strip_suffix(got))
    if not ws:
        return 0
    if wf == gf or (ws == gs and len(ws) >= 6):
        return 2
    if len(ws) >= 8 and ws in gf:
        return 1
    return 0


def _artist_ok(credit: str, artist: str) -> bool:
    if not artist:
        return True
    c = parse.norm_key(credit)
    for name in (artist, main_artist(artist)):
        a = parse.norm_key(name)
        if a and (a in c or (len(c) >= 4 and c in a)):
            return True
    return False


def best_year(data: dict, artist: str, album: str) -> int:
    """Wählt aus einer MusicBrainz-Antwort das passende Release-Group-Jahr.

    Maßgeblich sind Titel und Interpret, nicht der Suchscore von MusicBrainz. Ohne
    Interpret (Sampler, Soundtracks) zählen nur gleiche Titel; Hörbücher werden übergangen
    und Einträge vom Typ Soundtrack bevorzugt.
    """
    exact, contained, soundtrack = [], [], []
    for rg in data.get("release-groups", []):
        m = re.match(r"(\d{4})", rg.get("first-release-date") or "")
        if not m:
            continue
        year = int(m.group(1))
        tm = _title_match(album, rg.get("title", ""))
        if not tm:
            continue
        credit = "".join((c.get("name") or (c.get("artist") or {}).get("name", ""))
                         + (c.get("joinphrase") or "") for c in rg.get("artist-credit", []))
        if artist:
            if not _artist_ok(credit, artist):
                continue
        else:
            types = {t.lower() for t in rg.get("secondary-types") or []}
            if tm < 2 or types & _SKIP_TYPES:
                continue
            if "soundtrack" in types:
                soundtrack.append(year)
        (exact if tm == 2 else contained).append(year)
    for years in (soundtrack, exact, contained):
        if years:
            return min(years)
    return 0


class MusicBrainz:
    TABLE = "years_v2"          # neue Tabelle: ab 0.3.1 wird mit verbessertem Abgleich neu gesucht

    def __init__(self, cache_path: str | Path):
        self.db = sqlite3.connect(str(cache_path), check_same_thread=False)
        self.db.execute(f"CREATE TABLE IF NOT EXISTS {self.TABLE} (key TEXT PRIMARY KEY, "
                        "year INTEGER, checked REAL)")
        self.lock = threading.Lock()
        self._last = 0.0

    def cached(self, artist: str, album: str) -> int | None:
        with self.lock:
            row = self.db.execute(f"SELECT year FROM {self.TABLE} WHERE key=?",
                                  (key(artist, album),)).fetchone()
        return None if row is None else row[0]

    def _store(self, artist, album, year):
        with self.lock:
            self.db.execute(f"INSERT OR REPLACE INTO {self.TABLE} VALUES (?,?,?)",
                            (key(artist, album), year, time.time()))
            self.db.commit()

    def _get(self, query: str, limit: int = 25) -> dict:
        """Eine Anfrage; bei 503 (zu viele Anfragen) wird mit Pause wiederholt."""
        url = API + "?" + urllib.parse.urlencode({"query": query, "fmt": "json", "limit": limit})
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                   "Accept": "application/json"})
        pause = 2.0
        for attempt in range(5):
            wait = 1.2 - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code not in (429, 502, 503, 504) or attempt == 4:
                    raise
                try:
                    pause = max(pause, float(e.headers.get("Retry-After") or 0))
                except ValueError:
                    pass
                time.sleep(min(pause, 30))
                pause *= 2
            finally:
                self._last = time.time()
        return {}

    def queries(self, artist: str, album: str, various: bool) -> list[str]:
        title, short = parse.strip_year(album), strip_suffix(album)
        out = []
        who = "" if various else artist.strip()
        if who:
            out.append(f'releasegroup:"{_q(title)}" AND artist:"{_q(who)}"')
            out.append(f"releasegroup:({_q(short)}) AND artist:({_q(main_artist(who))})")
        else:
            out.append(f'releasegroup:"{_q(title)}"')
            if parse.norm_key(short) != parse.norm_key(title):
                out.append(f'releasegroup:"{_q(short)}"')
        return out

    def lookup_year(self, artist: str, album: str, various: bool = False) -> int | None:
        """Jahr oder 0 (nicht gefunden). None = Abfrage fehlgeschlagen (nicht gespeichert)."""
        c = self.cached(artist, album)
        if c is not None:
            return c
        who = "" if various else artist
        errors = 0
        qs = self.queries(artist, album, various)
        for q in qs:
            try:
                data = self._get(q)
            except Exception:
                errors += 1
                continue
            year = best_year(data, who, album)
            if year:
                self._store(artist, album, year)
                return year
        if errors:
            return None
        self._store(artist, album, 0)
        return 0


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

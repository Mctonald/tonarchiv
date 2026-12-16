"""Erstellt aus eingelesenen Titeln den Plan (noch ohne Dateiänderung).

Ablauf je Lauf:
1. Rohdaten aus den Tags (bereinigt)
2. Tag-Regeln (ergänzen, korrigieren), Schreibweisen-Liste, eigene Korrekturen
3. Duplikate erkennen und auflösen
4. Alben bilden
5. Ablage-Regeln (Einzeltitel/Album, Interpret-Ordner, Vorlage, Kategorie)
6. Zielpfade und Tag-Änderungen
"""
from __future__ import annotations

import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import parse, rules
from .config import GENRE_CATEGORY, Settings
from .fingerprint import similarity
from .pathing import build_relpath
from .scanner import Track

# Statuswerte (Ampel)
OK, CHECK, UNKNOWN, DUPLICATE, UNCHANGED = "ok", "pruefen", "unbekannt", "duplikat", "unveraendert"
STATUS_LABEL = {OK: "Sicher", CHECK: "Prüfen", UNKNOWN: "Unbekannt",
                DUPLICATE: "Duplikat", UNCHANGED: "Unverändert"}
KIND_LABEL = {"album": "Album", "compilation": "Sampler", "single": "Einzeltitel",
              "unsorted": "Unsortiert", "duplicate": "Duplikat", "skip": "Ausgeschlossen"}

_FEAT = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$", re.I)
_BRACKETS = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
META_FIELDS = ("artist", "albumartist", "album", "title", "year", "track", "disc", "genre",
               "composer")


@dataclass
class Meta:
    artist: str = ""
    title: str = ""
    album: str = ""
    albumartist: str = ""
    composer: str = ""
    genre: str = ""
    year: int = 0
    track: int = 0
    tracktotal: int = 0
    disc: int = 0
    various: bool = False
    inferred: set = field(default_factory=set)   # aus Namen abgeleitet
    edited: set = field(default_factory=set)     # von Hand korrigiert
    cleared: set = field(default_factory=set)    # bewusst geleert
    source: dict = field(default_factory=dict)  # Feld -> woher der neue Wert stammt


@dataclass(eq=False)
class PlanItem:
    track: Track
    meta: Meta
    category: str = ""
    kind: str = "single"            # album | compilation | single | unsorted | duplicate | skip
    interpret: str = ""             # Ordnername Interpret-Ebene
    template: str = ""
    dest: Path | None = None
    status: str = OK
    note: str = ""
    tag_changes: dict = field(default_factory=dict)
    group: str = ""
    album_size: int = 0
    multi_disc: bool = False
    rules: list = field(default_factory=list)    # Namen der angewendeten Regeln
    dup_of: "PlanItem | None" = None
    min_parts: int = 3      # ab dieser Pfadtiefe gibt es einen Album-/Interpretenordner

    @property
    def changed_path(self) -> bool:
        return self.dest is not None and \
            os.path.normcase(str(self.dest)) != os.path.normcase(str(self.track.src))

    def _static(self) -> dict:
        """Angaben, die sich während der Planung nicht ändern (einmal je Titel berechnet)."""
        st = getattr(self, "_static_ctx", None)
        if st is None:
            t = self.track
            st = {"format": t.ext.lstrip(".").upper(), "bitrate": round(t.tags.bitrate / 1000),
                  "duration": round(t.tags.duration), "filename": t.src.name,
                  "folder": t.rel.parent.name if len(t.rel.parts) > 1 else "",
                  "path": t.rel.as_posix()}
            self._static_ctx = st
        return st

    def context(self, extra: dict | None = None) -> dict:
        m = self.meta
        ctx = {"category": self.category, "artist": m.artist, "albumartist": m.albumartist,
               "album": m.album, "title": m.title, "year": m.year, "track": m.track,
               "disc": m.disc, "genre": m.genre, "composer": m.composer,
               **self._static(), "album_size": self.album_size,
               "kind": KIND_LABEL.get(self.kind, ""), "interpret": self.interpret,
               "status": STATUS_LABEL.get(self.status, ""),
               "changes": "ja" if self.tag_changes else "nein",
               "online": "ja" if "MusicBrainz" in self.meta.source.get("year", "") else "nein"}
        if extra:
            ctx.update(extra)
        return ctx


@dataclass
class Extra:
    """Begleitdatei (Cover, Booklet, Wiedergabeliste), die mit umzieht."""
    src: Path
    dest: Path
    size: int = 0
    kind: str = "begleit"          # begleit | liste

    @property
    def changed_path(self) -> bool:
        return os.path.normcase(str(self.dest)) != os.path.normcase(str(self.src))


@dataclass
class Plan:
    items: list[PlanItem]
    target: Path
    extras: list[Extra] = field(default_factory=list)

    def counts(self) -> Counter:
        return Counter(i.status for i in self.items)


# ------------------------------------------------------------------ Schritt 1: Rohdaten

def raw_meta(t: Track, min_parts: int = 3) -> Meta:
    tg = t.tags
    m = Meta()
    m.title = parse.clean(tg.title)
    m.artist = parse.clean(tg.artist)
    m.various = parse.is_various(tg.albumartist) or parse.is_various(tg.artist) or tg.compilation
    m.albumartist = "" if parse.is_various(tg.albumartist) else parse.clean(tg.albumartist)
    m.composer = "" if parse.clean(tg.composer).lower() in ("verschiedene", "various") \
        else parse.clean(tg.composer)
    m.genre = parse.clean(tg.genre)
    m.year, m.track, m.tracktotal = tg.year, tg.track, tg.tracktotal
    album, disc = parse.split_disc(tg.album)
    y = parse.year_from_name(album)
    if y:
        album = parse.strip_year(album)          # "Thriller (1982)" -> "Thriller"
        if not m.year:
            m.year = y
            m.inferred.add("year")
    if not m.year and album and len(t.rel.parts) >= min_parts:
        folder = t.rel.parent.name
        fy = parse.year_from_name(folder)
        if fy and parse.norm_key(album) in parse.norm_key(parse.strip_year(folder)):
            m.year = fy
            m.inferred.add("year")
    m.album = album
    m.disc = tg.disc or disc
    return m


# ------------------------------------------------------------------ Schritt 2: Tag-Regeln

_FILL_LABEL = {"filename": "Dateiname", "folder": "Ordnername", "category": "Kategorie"}


def _fill_value(item: PlanItem, field_name: str, source: str):
    t, m = item.track, item.meta
    if source == "filename":
        g = parse.guess_from_filename(t.src.stem)
        return getattr(g, field_name, "") if hasattr(g, field_name) else ""
    if source == "folder":
        folder = t.rel.parent.name if len(t.rel.parts) >= item.min_parts else ""
        if not folder:
            return ""
        g = parse.guess_from_folder(folder)
        if field_name == "artist":
            return g.artist or (g.album if not m.track else "")
        if field_name == "albumartist":
            return g.artist
        return getattr(g, field_name, "") if hasattr(g, field_name) else ""
    if source == "category":
        return item.category
    return getattr(m, source, "")


def _set_meta(item: PlanItem, f: str, value, src: str = "") -> None:
    m = item.meta
    if src and f != "category":
        m.source[f] = src
    if f == "category":
        item.category = parse.clean(str(value))
        return
    if f in ("year", "track", "disc"):
        value = rules._num(value)
        value = int(value) if value else 0
    else:
        value = parse.clean(str(value)) if value is not None else ""
    if value in ("", 0):
        m.cleared.add(f)
    else:
        m.cleared.discard(f)
    setattr(m, f, value)


def apply_tag_rules(item: PlanItem, rule_list: list[dict]) -> None:
    for rule in rule_list:
        if not rules.matches(rule, item.context()):
            continue
        applied = False
        for a in rule.get("actions", []):
            typ, f, val = a.get("type"), a.get("field") or "", str(a.get("value", ""))
            ctx = item.context()
            if typ == "unsorted":
                item.kind = "unsorted"
                applied = True
            elif typ == "exclude":
                item.kind = "skip"
                applied = True
            elif f not in rules.TAG_FIELDS:
                continue
            elif typ in ("set", "clear"):
                before = ctx.get(f)
                _set_meta(item, f, rules.fill_placeholders(val, ctx) if typ == "set" else "",
                          "Regel „%s“" % rule.get("name", "Regel"))
                if item.context().get(f) != before:
                    applied = True
            elif typ == "fill_from":
                cur = ctx.get(f, "")
                if cur not in ("", 0, None) and not parse.is_placeholder(str(cur)):
                    continue
                new = _fill_value(item, f, val)
                if new not in ("", 0, None) and not parse.is_placeholder(str(new)):
                    _set_meta(item, f, new, "Regel „%s“, aus %s" % (
                        rule.get("name", "Regel"), _FILL_LABEL.get(val, val)))
                    item.meta.inferred.add(f)
                    applied = True
            elif typ in ("replace", "regex_replace", "remove_text"):
                cur = str(ctx.get(f, "") or "")
                if typ == "remove_text":
                    new = cur.replace(val, "")
                elif typ == "replace":
                    old, rep = rules.split_replace(val)
                    new = cur.replace(old, rep) if old else cur
                else:
                    pat, rep = rules.split_replace(val)
                    try:
                        new = re.sub(pat, rep, cur, flags=re.I)
                    except re.error:
                        new = cur
                if new != cur:
                    _set_meta(item, f, new, "Regel „%s“" % rule.get("name", "Regel"))
                    applied = True
            elif typ == "case":
                cur = str(ctx.get(f, "") or "")
                new = rules.change_case(cur, val or "title")
                if cur and new != cur:
                    _set_meta(item, f, new, "Regel „%s“" % rule.get("name", "Regel"))
                    applied = True
        if applied:
            item.rules.append(rule.get("name", "Regel"))
        if rule.get("stop"):
            break


def apply_aliases(item: PlanItem, aliases: dict) -> None:
    for f, mapping in (aliases or {}).items():
        if f == "category":
            cur = item.category
        elif f in META_FIELDS:
            cur = getattr(item.meta, f)
        else:
            continue
        if not isinstance(cur, str) or not cur:
            continue
        low = {k.lower(): v for k, v in mapping.items()}
        if cur.lower() in low and low[cur.lower()] != cur:
            _set_meta(item, f, low[cur.lower()], "Zählliste/Schreibweisen-Liste")
            item.rules.append("Schreibweisen-Liste")


def apply_overrides(item: PlanItem) -> None:
    for k, v in item.track.overrides.items():
        if k.startswith("_"):
            continue
        _set_meta(item, k, v, "von Hand")
        item.meta.edited.add(k)
        item.meta.inferred.discard(k)
    if item.track.overrides.get("_skip"):
        item.kind = "skip"


def folder_artist(name: str) -> str:
    return parse.clean(_FEAT.sub("", name)) or name


# ------------------------------------------------------------------ Schritt 3: Duplikate

def _tag_score(m: Meta) -> int:
    return sum(bool(getattr(m, f)) for f in ("artist", "title", "album", "year", "track",
                                              "albumartist", "genre"))


def _rank(item: PlanItem, prefs: list[str], folders: list[str]) -> tuple:
    t, m = item.track, item.meta
    key = []
    for p in prefs:
        if p == "lossless":
            key.append(int(t.tags.lossless))
        elif p == "bitrate":
            key.append(t.tags.bitrate // 16000)     # kleine Unterschiede ignorieren
        elif p == "tags":
            key.append(_tag_score(m))
        elif p == "album":
            key.append(int(bool(m.album)))
        elif p == "duration":
            key.append(round(t.tags.duration))
        elif p == "newer":
            key.append(t.mtime)
        elif p == "older":
            key.append(-t.mtime)
        elif p == "folder":
            path = t.rel.as_posix().lower()
            hits = [i for i, f in enumerate(folders) if f and f.lower().strip("/\\") in path]
            key.append(-(hits[0]) if hits else -999)
        elif p == "shortpath":
            stem = t.src.stem
            key.append(int(parse.strip_copy_suffix(stem) == stem))
            key.append(-len(stem))
    key.append(t.size)
    return tuple(key)


def find_duplicates(items: list[PlanItem], cfg: dict) -> None:
    if not cfg.get("enabled", True):
        return
    tol = float(cfg.get("duration_tolerance", 3))
    use_fp = cfg.get("use_fingerprint", True)
    threshold = float(cfg.get("fingerprint_threshold", 85)) / 100
    action = cfg.get("action", "move")

    def norm(text):
        if cfg.get("ignore_brackets"):
            text = _BRACKETS.sub("", text)
        return parse.norm_key(text)

    by_key = defaultdict(list)
    for it in items:
        if it.kind in ("unsorted", "skip") or not it.meta.artist or not it.meta.title:
            continue
        key = (norm(folder_artist(it.meta.artist)), norm(it.meta.title))
        if cfg.get("match_album"):
            key += (parse.norm_key(it.meta.album),)
        by_key[key].append(it)

    for group in by_key.values():
        if len(group) < 2:
            continue
        # Paare verbinden: Laufzeit passt und (Fingerabdruck passt oder fehlt)
        parent = list(range(len(group)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        unconfirmed = set()
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i].track, group[j].track
                if abs(a.tags.duration - b.tags.duration) > tol:
                    continue
                if use_fp and a.fingerprint and b.fingerprint:
                    if similarity(a.fingerprint, b.fingerprint) < threshold:
                        continue
                elif use_fp:
                    unconfirmed.update((i, j))
                parent[find(i)] = find(j)
        clusters = defaultdict(list)
        for i in range(len(group)):
            clusters[find(i)].append(i)
        for idxs in clusters.values():
            if len(idxs) < 2:
                continue
            members = sorted((group[i] for i in idxs),
                             key=lambda x: _rank(x, cfg.get("preferences", []),
                                                 cfg.get("preferred_folders", [])),
                             reverse=True)
            best = members[0]
            idx_of = {id(x): i for i, x in enumerate(group)}
            for dup in members[1:]:
                dup.dup_of = best
                if not use_fp:
                    how = "nach Interpret, Titel und Laufzeit"
                elif idx_of[id(dup)] in unconfirmed:
                    how = "ohne Fingerabdruck-Prüfung"
                else:
                    how = "Fingerabdruck bestätigt"
                dup.note = f"Doppelt zu: {best.track.rel.as_posix()} ({how})"
                dup.rules.append("Duplikat-Regel")
                if action == "move":
                    dup.kind = "duplicate"
                elif action == "keep":
                    dup.kind = "skip"
                dup.status = DUPLICATE


# ------------------------------------------------------------------ Schritt 4+5: Alben, Ablage

def build_albums(items: list[PlanItem], settings: Settings) -> None:
    groups = defaultdict(list)
    for it in items:
        if it.kind in ("unsorted", "duplicate", "skip") or not it.meta.album:
            continue
        if it.status == DUPLICATE:   # markierte Duplikate zählen nicht zum Album
            continue
        aa = parse.norm_key(it.meta.albumartist)
        key = (it.category.lower(), parse.norm_key(it.meta.album),
               aa if aa else "dir:" + it.track.rel.parent.as_posix().lower())
        groups[key].append(it)
    for members in groups.values():
        artists = {parse.norm_key(folder_artist(m.meta.artist)) for m in members}
        aas = Counter(m.meta.albumartist for m in members if m.meta.albumartist)
        various = any(m.meta.various for m in members)
        if aas and not various:
            album_artist = aas.most_common(1)[0][0]
        elif len(artists) == 1 and not various:
            album_artist = folder_artist(members[0].meta.artist)
        else:
            album_artist, various = settings.various_name, True
        years = Counter(m.meta.year for m in members if m.meta.year)
        year = years.most_common(1)[0][0] if years else 0
        multi_disc = len({m.meta.disc for m in members if m.meta.disc}) > 1
        album_name = Counter(m.meta.album for m in members).most_common(1)[0][0]
        for m in members:
            m.kind = "compilation" if various else "album"
            m.interpret = album_artist
            m.group = f"{album_artist} – {album_name}"
            m.album_size = len(members)
            if m.meta.album != album_name:
                m.meta.source.setdefault("album", "Albumname vereinheitlicht")
            m.meta.album = album_name
            if (not m.meta.albumartist or various) and "albumartist" not in m.meta.edited:
                m.meta.albumartist = album_artist
                m.meta.source.setdefault("albumartist", "vom Album übernommen")
            if not m.meta.year and year:
                m.meta.year = year
                m.meta.source.setdefault("year", "von anderen Titeln des Albums")
            m.meta.various = various
            m.multi_disc = multi_disc


def apply_placement_rules(item: PlanItem, rule_list: list[dict], settings: Settings) -> None:
    if item.kind == "skip":
        return
    if item.kind not in ("album", "compilation", "duplicate", "unsorted"):
        item.kind = "single"
    if not item.interpret:
        item.interpret = folder_artist(item.meta.artist)
    decided_interpret = None
    for rule in rule_list:
        if not rules.matches(rule, item.context()):
            continue
        applied = False
        for a in rule.get("actions", []):
            typ, val = a.get("type"), str(a.get("value", ""))
            ctx = item.context()
            if typ == "unsorted":
                item.kind = "unsorted"
            elif typ == "exclude":
                item.kind = "skip"
            elif item.kind in ("duplicate", "unsorted", "skip"):
                continue
            elif typ == "as_single":
                if item.kind == "single":
                    continue
                item.kind = "single"
            elif typ == "as_album":
                if item.meta.album:
                    item.kind = "compilation" if item.meta.various else "album"
            elif typ == "interpret_from":
                v = getattr(item.meta, val, "") if val in rules.INTERPRET_SOURCES else ""
                if v:
                    decided_interpret = folder_artist(v) if val == "artist" else v
            elif typ == "interpret_set":
                v = rules.fill_placeholders(val, ctx).strip()
                if v:
                    decided_interpret = v
            elif typ == "template":
                if val.strip():
                    item.template = val.strip()
            elif typ == "category":
                item.category = parse.clean(rules.fill_placeholders(val, ctx))
            else:
                continue
            applied = True
        if applied:
            item.rules.append(rule.get("name", "Regel"))
        if rule.get("stop"):
            break
    # Interpret-Ordner endgültig festlegen
    if decided_interpret:
        item.interpret = decided_interpret
    elif item.kind == "single" or item.kind == "duplicate":
        item.interpret = folder_artist(item.meta.artist)
    if item.kind == "single":
        item.group = ""


# ------------------------------------------------------------------ Hauptfunktion

def make_plan(tracks: list[Track], settings: Settings, target: str | Path,
              online_years: dict | None = None) -> Plan:
    target = Path(target)
    budget = max(120, 250 - len(str(target)))
    items: list[PlanItem] = []

    fixed_category = ""
    if settings.source_is_category and settings.source:
        name = Path(settings.source).name
        fixed_category = settings.category_map.get(name, name)
    known = sorted({v for v in settings.category_map.values() if v and v != GENRE_CATEGORY})
    for t in tracks:
        cat_src = t.top_folder
        if fixed_category:
            category = fixed_category
        else:
            category = settings.category_map.get(cat_src, cat_src) if cat_src else ""
        genre_note = ""
        if category == GENRE_CATEGORY:
            category = category_from_genre(t.tags.genre, known)
            g = parse.clean(t.tags.genre)
            genre_note = (f"Kategorie aus Genre „{g}“" if category else
                          f"Genre „{g}“ passt zu keiner Kategorie" if g else "Kein Genre")
        min_parts = 2 if fixed_category else 3
        it = PlanItem(track=t, meta=raw_meta(t, min_parts), category=parse.clean(category),
                      min_parts=min_parts)
        if genre_note:
            it.rules.append(genre_note)
            if not category:
                it.note = genre_note
        if not t.tags.readable:
            it.kind, it.status = "unsorted", UNKNOWN
            it.note = f"Datei nicht lesbar ({t.tags.error})"
            items.append(it)
            continue
        apply_tag_rules(it, settings.tag_rules)
        apply_aliases(it, settings.aliases)
        # Platzhalter, die keine Regel ersetzt hat, gelten als leer
        for f in ("artist", "albumartist", "album", "title", "composer", "genre"):
            if parse.is_placeholder(getattr(it.meta, f)):
                setattr(it.meta, f, "")
        apply_overrides(it)
        items.append(it)

    # Schreibweisen automatisch vereinheitlichen ("Andre Rieu" / "André Rieu")
    if settings.auto_unify:
        unify_spellings(items)

    find_duplicates(items, settings.duplicates)
    build_albums(items, settings)
    if online_years:
        from .online import key as album_key
        for it in items:
            m = it.meta
            if m.album and not m.year and "year" not in m.edited:
                y = online_years.get(album_key("" if m.various else (m.albumartist or m.artist),
                                               m.album))
                if y:
                    m.year = y
                    m.source["year"] = "MusicBrainz (online)"
                    it.rules.append("Jahr von MusicBrainz")
    for it in items:
        if it.track.tags.readable:
            apply_placement_rules(it, settings.placement_rules, settings)

    # Interpret-Ordner einheitlich schreiben
    spellings = defaultdict(Counter)
    for it in items:
        if it.interpret:
            spellings[parse.norm_key(it.interpret)][it.interpret] += 1
    canon = {k: _best_spelling(c) for k, c in spellings.items()}
    for it in items:
        if it.interpret:
            it.interpret = canon[parse.norm_key(it.interpret)]

    used: dict[str, PlanItem] = {}
    for it in items:
        finish_item(it, settings, target, budget, used)
    return Plan(items=items, target=target)


# Englische/abweichende Genre-Bezeichnungen -> übliche Kategorienamen
GENRE_SYNONYMS = {
    "classical": "Klassik", "klassisch": "Klassik", "opera": "Klassik", "oper": "Klassik",
    "gospel": "Geistlich", "christian": "Geistlich", "christlich": "Geistlich",
    "worship": "Geistlich", "religious": "Geistlich", "religiös": "Geistlich",
    "lobpreis": "Geistlich", "kirchenmusik": "Geistlich", "spiritual": "Geistlich",
    "ccm": "Contemporary", "contemporary christian": "Contemporary",
    "folk": "Volksmusik", "volkstümlich": "Volksmusik", "volkstuemlich": "Volksmusik",
    "schlager": "Volksmusik", "country": "Bluegrass", "bluegrass": "Bluegrass",
    "comedy": "Comedy", "kabarett": "Comedy", "soundtrack": "Filmmusik", "score": "Filmmusik",
    "filmmusik": "Filmmusik",
}


def category_from_genre(genre: str, categories: list[str]) -> str:
    """Passende vorhandene Kategorie zum Genre-Tag – sonst leer (=> _Unsortiert)."""
    from .similar import similarity
    g = parse.clean(genre or "")
    if not g or parse.is_placeholder(g) or not categories:
        return ""
    by_key = {parse.norm_key(c): c for c in categories}
    for part in re.split(r"\s*[;/,|]\s*", g):
        k = parse.norm_key(part)
        if k in by_key:
            return by_key[k]
        syn = GENRE_SYNONYMS.get(part.strip().lower())
        if syn and parse.norm_key(syn) in by_key:
            return by_key[parse.norm_key(syn)]
        best = max(categories, key=lambda c: similarity(part, c))
        if similarity(part, best) >= 88:
            return best
    return ""


COMPANION_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".pdf",
                 ".txt", ".nfo", ".cue", ".log", ".md5", ".sfv", ".accurip"}
PLAYLIST_EXT = {".m3u", ".m3u8", ".pls", ".wpl", ".xspf", ".zpl"}


def plan_extras(plan: Plan, others: list[Path], source: Path, settings: Settings) -> None:
    """Ordnet Begleitdateien zu: Cover & Co. ziehen mit ins Albumverzeichnis, wenn alle
    Titel ihres Ordners dorthin gehen; Wiedergabelisten kommen gesammelt in einen Ordner.
    Alles andere (z. B. desktop.ini) bleibt liegen."""
    plan.extras = []
    if not settings.carry_companions or not others:
        return
    source = Path(source)
    dirs: dict[str, set] = defaultdict(set)
    for it in plan.items:
        key = os.path.normcase(str(it.track.src.parent))
        if it.kind == "skip" or it.dest is None:
            dirs[key].add(None)                       # bleibt liegen -> Ordner bleibt
        elif it.kind == "duplicate":
            dirs[key]                                  # Ordner bekannt, aber kein Ziel
        else:
            dirs[key].add(os.path.normcase(str(it.dest.parent)) + "|" + str(it.dest.parent))
    used = {os.path.normcase(str(it.dest)).lower() for it in plan.items if it.dest}
    src_key = os.path.normcase(str(source))

    def album_target(folder: Path) -> Path | None:
        for up in range(3):                          # Unterordner wie „Scans“ mitnehmen
            k = os.path.normcase(str(folder))
            if k == src_key or len(folder.parts) <= len(source.parts):
                return None
            if k in dirs:
                t = dirs[k]
                if len(t) == 1 and None not in t:
                    return Path(next(iter(t)).split("|", 1)[1]), up
                return None
            folder = folder.parent
        return None

    for f in sorted(others):
        ext = f.suffix.lower()
        try:
            size = f.stat().st_size
        except OSError:
            continue
        if ext in PLAYLIST_EXT:
            try:
                rel = f.relative_to(source)
            except ValueError:
                continue
            dest = plan.target / settings.playlists_folder / rel
            kind = "liste"
        elif ext in COMPANION_EXT:
            found = album_target(f.parent)
            if not found:
                continue
            base, up = found
            sub = f.parent.relative_to(f.parents[up]) if up else Path()
            dest = base / sub / f.name
            kind = "begleit"
        else:
            continue
        n, b = 2, dest
        while os.path.normcase(str(dest)).lower() in used:
            dest = b.with_name(f"{b.stem} ({n}){b.suffix}")
            n += 1
        used.add(os.path.normcase(str(dest)).lower())
        e = Extra(src=f, dest=dest, size=size, kind=kind)
        if e.changed_path:
            plan.extras.append(e)


def _best_spelling(counter: Counter) -> str:
    return max(counter.items(), key=lambda kv: (kv[1], sum(ord(ch) > 127 for ch in kv[0])))[0]


def unify_spellings(items: list[PlanItem]) -> None:
    for f in ("artist", "albumartist", "composer"):
        spellings = defaultdict(Counter)
        for it in items:
            v = getattr(it.meta, f)
            if v:
                spellings[parse.norm_key(v)][v] += 1
        canon = {k: _best_spelling(c) for k, c in spellings.items() if len(c) > 1}
        for it in items:
            v = getattr(it.meta, f)
            if v and f not in it.meta.edited:
                c = canon.get(parse.norm_key(v))
                if c and c != v:
                    setattr(it.meta, f, c)
                    it.meta.source.setdefault(f, "Schreibweise vereinheitlicht")


def find_variants(items: list[PlanItem], f: str = "artist") -> list[tuple[str, Counter]]:
    """Schreibvarianten eines Feldes: [(häufigste, Counter aller Varianten)]."""
    spellings = defaultdict(Counter)
    for it in items:
        v = getattr(it.track.tags, f, "") if f != "category" else it.category
        v = parse.clean(str(v))
        if v and not parse.is_placeholder(v):
            spellings[parse.norm_key(v)][v] += 1
    out = [(_best_spelling(c), c) for c in spellings.values() if len(c) > 1]
    return sorted(out, key=lambda x: x[0].lower())


def finish_item(it: PlanItem, settings: Settings, target: Path, budget: int,
                used: dict[str, PlanItem]) -> None:
    m = it.meta
    if it.kind == "skip":
        it.dest = it.track.src
        it.status = DUPLICATE if it.status == DUPLICATE else UNCHANGED
        if not it.note:
            it.note = "Von der Ausführung ausgeschlossen"
        it.tag_changes = {}
        return
    if it.kind == "unsorted":
        rel = Path(settings.unsorted_folder, *it.track.rel.parts)
        it.status = UNKNOWN
        if not it.note:
            missing = [n for f, n in (("artist", "Interpret"), ("title", "Titel"))
                       if not getattr(m, f)]
            it.note = (", ".join(missing) + " fehlt") if missing else \
                ("Keine Kategorie" if not it.category else "Per Regel nach _Unsortiert")
    else:
        if it.template:
            template = it.template
        elif it.kind == "compilation":
            interpret_by_rule = it.interpret != settings.various_name
            template = settings.album_template if interpret_by_rule else settings.compilation_template
        elif it.kind == "album":
            template = settings.album_template
        else:
            template = settings.single_template
        values = {
            "Kategorie": it.category, "Interpret": it.interpret, "Album": m.album,
            "Jahr": m.year or "", "Nr": f"{m.track:02d}" if m.track else "",
            "CD": m.disc if it.multi_disc and m.disc else "",
            "Titel": m.title, "Titelinterpret": m.artist, "Genre": m.genre,
            "Komponist": m.composer, "Albuminterpret": m.albumartist,
        }
        parts = build_relpath(template, values, it.track.ext, budget)
        if it.kind == "duplicate":
            parts = [settings.duplicates_folder, *parts]
        rel = Path(*parts)
    dest = target / rel
    n, base = 2, dest
    while os.path.normcase(str(dest)).lower() in used:
        dest = base.with_name(f"{base.stem} ({n}){base.suffix}")
        n += 1
    used[os.path.normcase(str(dest)).lower()] = it
    it.dest = dest

    if it.status == OK:
        guessed = m.inferred & {"artist", "title", "album"}
        if guessed:
            it.status = CHECK
            it.note = "Aus Datei-/Ordnernamen abgeleitet: " + ", ".join(
                rules.FIELDS[f] for f in sorted(guessed))
    it.tag_changes = tag_changes(it) if settings.write_tags else {}
    if not it.changed_path and it.status in (OK, CHECK) and not it.tag_changes:
        it.status = UNCHANGED


def tag_changes(it: PlanItem) -> dict:
    """Welche Tag-Felder sollen geschrieben werden?"""
    if it.kind in ("unsorted", "skip") or not it.track.tags.readable:
        return {}
    cur = it.track.tags
    m = it.meta
    want = {f: getattr(m, f) for f in META_FIELDS}
    if it.kind == "compilation":
        want["compilation"] = True
    changes = {}
    for k, v in want.items():
        old = getattr(cur, k)
        if v in ("", 0, None, False):
            if k in m.cleared and old not in ("", 0, None, False):
                changes[k] = "" if isinstance(old, str) else 0
            continue
        if k == "albumartist" and it.kind == "single" and not old and "albumartist" not in m.edited:
            continue    # bei Einzeltiteln keinen Albuminterpret erfinden
        if isinstance(v, str):
            if parse.clean(str(old)) != v:
                changes[k] = v
        elif old != v:
            changes[k] = v
    if "track" in changes and cur.tracktotal:
        changes["tracktotal"] = cur.tracktotal
    return changes


def duplicate_candidates(plan: Plan, cfg: dict) -> list[Track]:
    """Titel, die nach Interpret/Titel/Laufzeit doppelt sein könnten (für Fingerabdrücke)."""
    tol = float(cfg.get("duration_tolerance", 3))
    by_key = defaultdict(list)
    for it in plan.items:
        if it.meta.artist and it.meta.title and it.track.tags.readable:
            t = it.meta.title
            if cfg.get("ignore_brackets"):
                t = _BRACKETS.sub("", t)
            by_key[(parse.norm_key(folder_artist(it.meta.artist)), parse.norm_key(t))].append(it.track)
    out = []
    for group in by_key.values():
        for i, a in enumerate(group):
            if any(abs(a.tags.duration - b.tags.duration) <= tol for j, b in enumerate(group) if j != i):
                out.append(a)
    return out


# ------------------------------------------------------------------ Herkunft der Änderungen

ONLINE = "MusicBrainz (online)"
BY_HAND = "von Hand"


def change_source(it: PlanItem, f: str) -> str:
    """Woher stammt der neue Wert eines Tag-Feldes?"""
    m = it.meta
    if f in m.edited:
        return BY_HAND
    if f in m.source:
        return m.source[f]
    if f in m.inferred:
        return "aus Datei-/Ordnernamen"
    if f == "compilation":
        return "Sampler erkannt"
    if f == "tracktotal":
        return "bleibt erhalten"
    if f in m.cleared:
        return "geleert"
    return "bereinigt (Leerzeichen, Schreibung)"


def old_value(it: PlanItem, f: str):
    return getattr(it.track.tags, f, "")


def change_list(it: PlanItem) -> list[tuple[str, object, object, str]]:
    """[(Feld, bisher in der Datei, neu, Herkunft)] – ohne Gesamtzahl der Titel."""
    return [(f, old_value(it, f), v, change_source(it, f))
            for f, v in it.tag_changes.items() if f != "tracktotal"]

"""Regel-Baukasten: Wenn (Bedingungen) dann (Aktionen).

Regeln werden als einfache Dicts gespeichert (JSON-tauglich):
{"name": "...", "enabled": true, "match": "all"|"any", "stop": false,
 "conditions": [{"field": "artist", "op": "missing", "value": ""}],
 "actions":    [{"type": "fill_from", "field": "artist", "value": "filename"}]}
"""
from __future__ import annotations

import re
import uuid

from . import parse

# ------------------------------------------------------------------ Felder
# interner Name -> Anzeigename
FIELDS = {
    "category": "Kategorie",
    "artist": "Interpret",
    "albumartist": "Albuminterpret",
    "album": "Album",
    "title": "Titel",
    "year": "Jahr",
    "track": "Nr",
    "disc": "CD",
    "genre": "Genre",
    "composer": "Komponist",
    "format": "Format",
    "bitrate": "Bitrate (kbit/s)",
    "duration": "Laufzeit (s)",
    "filename": "Dateiname",
    "folder": "Ordnername",
    "path": "Bisheriger Pfad",
}
PLACEMENT_FIELDS = {
    **FIELDS,
    "album_size": "Albumgröße (Titel)",
    "kind": "Art (Album/Sampler/Einzeltitel)",
    "interpret": "Interpret-Ordner",
}
VIEW_FIELDS = {
    "status": "Status (Sicher/Prüfen/Unbekannt/Duplikat/Unverändert)",
    "changes": "Tag-Änderungen (ja/nein)",
    "online": "Jahr aus dem Netz (ja/nein)",
    **PLACEMENT_FIELDS,
}
TAG_FIELDS = ["artist", "albumartist", "album", "title", "year", "track", "disc", "genre",
              "composer", "category"]
NUMERIC = {"year", "track", "disc", "bitrate", "duration", "album_size"}

OPERATORS = {
    "missing": "fehlt (leer oder Platzhalter)",
    "present": "ist vorhanden",
    "placeholder": "ist Platzhalter (Unknown, Artist …)",
    "eq": "ist gleich",
    "ne": "ist ungleich",
    "contains": "enthält",
    "not_contains": "enthält nicht",
    "starts": "beginnt mit",
    "ends": "endet mit",
    "regex": "passt auf Muster (Regex)",
    "lt": "kleiner als",
    "gt": "größer als",
}
NO_VALUE_OPS = {"missing", "present", "placeholder"}

# ------------------------------------------------------------------ Aktionen
TAG_ACTIONS = {
    "set": "setzen auf",
    "fill_from": "falls leer, übernehmen aus",
    "replace": "Text ersetzen (alt => neu)",
    "regex_replace": "Muster ersetzen (Regex => neu)",
    "remove_text": "Text entfernen",
    "case": "Schreibweise ändern",
    "clear": "leeren",
    "unsorted": "nach _Unsortiert",
    "exclude": "von Ausführung ausschließen",
}
PLACEMENT_ACTIONS = {
    "as_single": "als Einzeltitel ablegen",
    "as_album": "als Album ablegen",
    "interpret_from": "Interpret-Ordner aus",
    "interpret_set": "Interpret-Ordner setzen auf",
    "template": "Ordnervorlage verwenden",
    "category": "Kategorie setzen auf",
    "unsorted": "nach _Unsortiert",
    "exclude": "von Ausführung ausschließen",
}
FILL_SOURCES = {
    "filename": "Dateiname",
    "folder": "Ordnername",
    "albumartist": "Albuminterpret",
    "artist": "Interpret",
    "composer": "Komponist",
    "category": "Kategorie",
}
INTERPRET_SOURCES = {"composer": "Komponist", "albumartist": "Albuminterpret", "artist": "Interpret"}
CASES = {"title": "Jedes Wort Groß", "upper": "GROSS", "lower": "klein", "sentence": "Satzanfang groß"}
ACTIONS_WITHOUT_FIELD = {"unsorted", "exclude", "as_single", "as_album", "template", "category",
                         "interpret_set", "interpret_from"}


def new_rule(name="Neue Regel") -> dict:
    return {"id": uuid.uuid4().hex[:8], "name": name, "enabled": True, "match": "all",
            "stop": False, "conditions": [], "actions": []}


def _num(v) -> float | None:
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def check(cond: dict, ctx: dict) -> bool:
    field, op, value = cond.get("field"), cond.get("op"), str(cond.get("value", ""))
    raw = ctx.get(field, "")
    text = "" if raw in (None, 0) and field in NUMERIC else str(raw if raw is not None else "")
    if op == "missing":
        return text.strip() == "" or parse.is_placeholder(text)
    if op == "present":
        return not (text.strip() == "" or parse.is_placeholder(text))
    if op == "placeholder":
        return text.strip() != "" and parse.is_placeholder(text)
    if op in ("lt", "gt"):
        a, b = _num(raw), _num(value)
        if a is None or b is None:
            return False
        return a < b if op == "lt" else a > b
    t, v = text.lower(), value.lower()
    if op == "eq":
        return t == v if field not in NUMERIC else _num(raw) == _num(value)
    if op == "ne":
        return t != v if field not in NUMERIC else _num(raw) != _num(value)
    if op == "contains":
        return v in t
    if op == "not_contains":
        return v not in t
    if op == "starts":
        return t.startswith(v)
    if op == "ends":
        return t.endswith(v)
    if op == "regex":
        try:
            return re.search(value, text, re.I) is not None
        except re.error:
            return False
    return False


def matches(rule: dict, ctx: dict) -> bool:
    if not rule.get("enabled", True):
        return False
    conds = rule.get("conditions") or []
    if not conds:
        return True
    results = (check(c, ctx) for c in conds)
    return any(results) if rule.get("match") == "any" else all(results)


def fill_placeholders(text: str, ctx: dict) -> str:
    """'{Kategorie}' oder '{category}' im Aktionswert durch Werte ersetzen."""
    rev = {v.lower(): k for k, v in FIELDS.items()}

    def sub(m):
        key = m.group(1)
        k = key if key in ctx else rev.get(key.lower(), key)
        v = ctx.get(k, "")
        return "" if v in (None, 0) else str(v)
    return re.sub(r"\{([^{}]+)\}", sub, text)


def change_case(text: str, mode: str) -> str:
    if mode == "upper":
        return text.upper()
    if mode == "lower":
        return text.lower()
    if mode == "sentence":
        return text[:1].upper() + text[1:].lower()
    small = {"a", "an", "and", "of", "the", "in", "on", "to", "und", "der", "die", "das", "von"}
    words = text.split(" ")
    out = []
    for i, w in enumerate(words):
        if i and w.lower() in small:
            out.append(w.lower())
        elif w.isupper() and len(w) <= 4:      # Abkürzungen (ABBA, ELO) behalten
            out.append(w)
        else:
            out.append(w[:1].upper() + w[1:].lower())
    return " ".join(out)


def split_replace(value: str) -> tuple[str, str]:
    if "=>" in value:
        a, b = value.split("=>", 1)
        return a.strip(), b.strip()
    return value, ""


# ------------------------------------------------------------------ Standardprofil

def _r(name, conds, actions, match="all", stop=False):
    r = new_rule(name)
    r.update(match=match, stop=stop,
             conditions=[dict(zip(("field", "op", "value"), c)) for c in conds],
             actions=[dict(zip(("type", "field", "value"), a)) for a in actions])
    return r


def default_tag_rules() -> list[dict]:
    return [
        _r("Interpret fehlt → aus Dateiname, sonst Ordnername",
           [("artist", "missing", "")],
           [("fill_from", "artist", "filename"), ("fill_from", "artist", "folder"),
            ("fill_from", "artist", "albumartist")]),
        _r("Titel fehlt → aus Dateiname",
           [("title", "missing", "")], [("fill_from", "title", "filename")]),
        _r("Album fehlt, Titel nummeriert → Album aus Ordnername",
           [("album", "missing", ""), ("track", "gt", "0"), ("folder", "present", "")],
           [("fill_from", "album", "folder")]),
        _r("Nr fehlt → aus Dateiname",
           [("track", "missing", "")], [("fill_from", "track", "filename")]),
        _r("Links aus Album entfernen",
           [("album", "regex", r"https?:|www\.")],
           [("regex_replace", "album", r"(?:https?:/+|www\.)\S+ => ")]),
        _r("Kategorie als Genre eintragen",
           [("category", "present", "")], [("set", "genre", "{Kategorie}")]),
    ]


def default_placement_rules() -> list[dict]:
    return [
        _r("Interpret oder Titel fehlt → _Unsortiert",
           [("artist", "missing", ""), ("title", "missing", "")], [("unsorted", "", "")],
           match="any", stop=True),
        _r("Keine Kategorie → _Unsortiert",
           [("category", "missing", "")], [("unsorted", "", "")], stop=True),
        _r("Alben mit weniger als 3 Titeln als Einzeltitel",
           [("album", "present", ""), ("album_size", "lt", "3")], [("as_single", "", "")]),
        _r("Klassik: Komponist als Interpret-Ordner",
           [("category", "eq", "Klassik"), ("composer", "present", ""),
            ("composer", "not_contains", ",")],
           [("interpret_from", "", "composer")]),
    ]


DUP_PREFERENCES = {
    "lossless": "Verlustfreies Format bevorzugen",
    "bitrate": "Höhere Bitrate bevorzugen",
    "tags": "Vollständigere Tags bevorzugen",
    "album": "Titel mit Album bevorzugen",
    "duration": "Längere Laufzeit bevorzugen",
    "newer": "Neuere Datei bevorzugen",
    "older": "Ältere Datei bevorzugen",
    "folder": "Bevorzugte Ordner (siehe Liste)",
    "shortpath": "Kürzeren Dateinamen bevorzugen (ohne „.1“, „_2“)",
}


def default_duplicates() -> dict:
    return {
        "enabled": True,
        "match_album": False,           # zusätzlich gleiches Album verlangen
        "ignore_brackets": False,       # "(Live)", "(Remastered)" beim Vergleich ignorieren
        "duration_tolerance": 3,
        "use_fingerprint": True,
        "fingerprint_threshold": 85,    # Prozent Übereinstimmung
        "preferences": ["lossless", "bitrate", "tags", "album", "shortpath"],
        "preferred_folders": [],
        "action": "move",               # move | keep | mark
    }


def _view(name, conds, match="all"):
    return {"name": name, "match": match,
            "conditions": [dict(zip(("field", "op", "value"), c)) for c in conds]}


BUILTIN_VIEWS = [
    _view("Alle", []),
    _view("Prüfen", [("status", "eq", "Prüfen")]),
    _view("Unbekannt", [("status", "eq", "Unbekannt")]),
    _view("Duplikate", [("status", "eq", "Duplikat")]),
    _view("Sicher", [("status", "eq", "Sicher")]),
    _view("Unverändert", [("status", "eq", "Unverändert")]),
    _view("Mit Tag-Änderungen", [("changes", "eq", "ja")]),
    _view("Jahr aus dem Netz (MusicBrainz)", [("online", "eq", "ja")]),
    _view("Ohne Jahr", [("year", "missing", "")]),
    _view("Ohne Album", [("album", "missing", "")]),
    _view("Bitrate unter 128 kbit/s", [("bitrate", "lt", "128")]),
    _view("Alben", [("kind", "eq", "Album")]),
    _view("Sampler", [("kind", "eq", "Sampler")]),
    _view("Einzeltitel", [("kind", "eq", "Einzeltitel")]),
    _view("Ausgeschlossen", [("kind", "eq", "Ausgeschlossen")]),
]

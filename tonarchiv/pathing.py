"""Pfadvorlagen und Windows-taugliche Datei-/Ordnernamen."""
from __future__ import annotations

import re
from functools import lru_cache

_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}
_REPLACE = {":": " -", "/": "-", "\\": "-", "|": "-", "?": "", "*": "",
            "<": "", ">": "", '"': "'"}
MAX_COMPONENT = 120   # Zeichen je Ordner-/Dateiname
MAX_PATH = 250        # Gesamtpfad, Reserve zur Windows-Grenze von 260

PLACEHOLDER = re.compile(r"\{(\w+)\}")
OPTIONAL = re.compile(r"\[([^\[\]]*)\]")


@lru_cache(maxsize=200_000)
def safe_component(name: str, max_len: int = MAX_COMPONENT) -> str:
    for bad, good in _REPLACE.items():
        name = name.replace(bad, good)
    name = "".join(c for c in name if ord(c) >= 32)
    name = re.sub(r"\s+", " ", name).strip()
    if len(name) > max_len:
        name = name[:max_len].rstrip()
    name = name.rstrip(" .")
    if not name:
        name = "_"
    if name.split(".")[0].upper() in _RESERVED:
        name += "_"
    return name


def render(template: str, values: dict) -> list[str]:
    """Füllt eine Vorlage wie '{Kategorie}\\{Interpret}\\{Album}[ ({Jahr})]\\[{Nr} - ]{Titel}'.

    Teile in eckigen Klammern entfallen, wenn ein darin enthaltener Platzhalter leer ist.
    Ein Ordnerteil, der leer bleibt, entfällt ebenfalls. Rückgabe: Liste der Pfadteile
    (ohne Dateiendung).
    """
    def opt(m: re.Match) -> str:
        inner = m.group(1)
        names = PLACEHOLDER.findall(inner)
        if any(not str(values.get(n, "")).strip() for n in names):
            return ""
        return inner

    filled_opt = OPTIONAL.sub(opt, template)
    parts = re.split(r"[\\/]", filled_opt)
    out = []
    for part in parts:
        text = PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), "")), part)
        if text.strip():
            out.append(text)
    return out


def build_relpath(template: str, values: dict, ext: str, max_total: int = MAX_PATH) -> list[str]:
    parts = render(template, values)
    if not parts:
        parts = ["_"]
    safe = [safe_component(p) for p in parts]
    safe[-1] = safe[-1] + ext.lower()
    # Gesamtlänge begrenzen: Dateiname kürzen
    total = sum(len(p) + 1 for p in safe)
    if total > max_total:
        stem = safe[-1][: -len(ext)] if ext else safe[-1]
        cut = max(20, len(stem) - (total - max_total))
        safe[-1] = stem[:cut].rstrip(" .") + ext.lower()
    return safe

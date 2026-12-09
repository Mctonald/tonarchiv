"""Bereinigung von Tag-Werten und Ableitung fehlender Angaben aus Datei- und Ordnernamen."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

PLACEHOLDERS = {
    "", "unknown", "unbekannt", "unknown artist", "unbekannter interpret",
    "unknown album", "unbekanntes album", "no artist", "no title", "no album",
    "artist", "album", "title", "untitled", "ohne titel", "track", "-", "?",
    "various", "various artists", "va", "v.a.", "v. a.", "diverse",
    "diverse interpreten", "verschiedene", "verschiedene interpreten",
    "sampler", "<unknown>", "[unknown]", "unknown title",
}
VARIOUS = {"various", "various artists", "va", "v.a.", "v. a.", "diverse",
           "diverse interpreten", "verschiedene", "verschiedene interpreten", "sampler"}
_PLACEHOLDER_TITLE = re.compile(r"^(audio\s*track|track|titel|title|unbenannt)\s*\d*$", re.I)

COPY_SUFFIX = re.compile(r"(?:\.\d{1,2}|_\d{1,2}|\s\(\d{1,2}\)|\s-\s(?:kopie|copy))$", re.I)
DISC_IN_NAME = re.compile(r"[\s\-_,]*[\[(]?\s*(?:cd|disc|disk|teil)\s*(\d{1,2})\s*[\])]?\s*$", re.I)


@lru_cache(maxsize=200_000)
def clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = text.replace("’", "'").replace("´", "'")
    text = re.sub(r"(?:https?:/+|www\.)\S+", "", text)
    return re.sub(r"\s+", " ", text).strip(" \t-_")


@lru_cache(maxsize=200_000)
def is_placeholder(value: str) -> bool:
    v = clean(value).lower()
    return v in PLACEHOLDERS or bool(_PLACEHOLDER_TITLE.match(v))


@lru_cache(maxsize=200_000)
def is_various(value: str) -> bool:
    return clean(value).lower() in VARIOUS


@lru_cache(maxsize=200_000)
def norm_key(text: str) -> str:
    """Vergleichsschlüssel: klein, ohne Akzente, ohne Satzzeichen."""
    t = unicodedata.normalize("NFKD", clean(text).lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.replace("ß", "ss").replace("&", "and")
    t = re.sub(r"\b(the|der|die|das)\b", " ", t)
    return re.sub(r"[^a-z0-9]+", "", t)


def split_disc(album: str) -> tuple[str, int]:
    """'Musical Memories  CD 2' -> ('Musical Memories', 2)."""
    m = DISC_IN_NAME.search(album or "")
    if m and m.start() > 0:
        return clean(album[: m.start()]), int(m.group(1))
    return clean(album), 0


@dataclass
class Guess:
    artist: str = ""
    title: str = ""
    album: str = ""
    track: int = 0
    disc: int = 0


def strip_copy_suffix(stem: str) -> str:
    prev = None
    while prev != stem:
        prev = stem
        stem = COPY_SUFFIX.sub("", stem)
    return stem


def guess_from_filename(stem: str) -> Guess:
    g = Guess()
    s = clean(strip_copy_suffix(stem))
    m = re.match(r"^(\d{1,2})-(\d{1,3})\s+(.*)$", s)          # 1-05 Titel
    if m:
        g.disc, g.track, s = int(m.group(1)), int(m.group(2)), m.group(3)
    else:
        m = re.match(r"^(\d{1,3})\s*(?:[-.]\s*|\s+)(.*)$", s)  # 05 - Titel / 05. Titel
        if m and m.group(2):
            g.track, s = int(m.group(1)), m.group(2)
    s = clean(s)
    if " - " in s:
        left, right = s.split(" - ", 1)
        g.artist, g.title = clean(left), clean(right)
    else:
        m = re.match(r"^([^\-]{2,}?)-([^\-].+)$", s)           # Interpret-Titel (Audials)
        if m and " " in s:
            g.artist, g.title = clean(m.group(1)), clean(m.group(2))
        else:
            g.title = s
    g.title = g.title.replace("_ ", ": ")
    return g


def guess_from_folder(folder: str) -> Guess:
    """Ordnername 'Interpret - Album' oder 'Album [Disc 1]'."""
    g = Guess()
    name, g.disc = split_disc(folder)
    name = re.sub(r"\s*\((?:LP|MC|CD)\)\s*$", "", name, flags=re.I)
    if " - " in name:
        left, right = name.split(" - ", 1)
        g.artist, g.album = clean(left), clean(right)
    else:
        g.album = clean(name)
    return g


YEAR_IN_NAME = re.compile(r"[\(\[]\s*((?:19[0-9]|20[0-4])\d)\s*[\)\]]|^((?:19[0-9]|20[0-4])\d)\s*-\s+")


def year_from_name(name: str) -> int:
    """'Thriller (1982)', '1982 - Thriller', 'Hits [1995]' -> Jahr, sonst 0."""
    m = YEAR_IN_NAME.search(name or "")
    if not m:
        return 0
    return int(m.group(1) or m.group(2))


def strip_year(name: str) -> str:
    return clean(YEAR_IN_NAME.sub("", name or ""))

"""Ähnliche Schreibweisen finden (Tippfehler, Abkürzungen, Akzente).

Nur Vorschläge: Übernommen wird erst, was der Nutzer bestätigt. Ohne Zusatzpakete
(difflib), mit Vorsortierung nach Anfangsbuchstaben, damit auch einige tausend
Interpreten in Sekunden verglichen sind.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from . import parse

_DIGITS = re.compile(r"\d+")


def _words(text: str) -> list[str]:
    t = parse.clean(text).lower()
    t = t.replace("&", " and ").replace("+", " and ")
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    t = t.replace("ß", "ss")
    words = re.findall(r"[a-z0-9]+", t)
    return [w for w in words if w not in ("the", "der", "die", "das")]


def _phonetic(word: str) -> str:
    """Sehr grobe Laut-Angleichung für lateinische Schreibweisen (keine Übersetzung)."""
    w = word
    for a, b in (("ph", "f"), ("th", "t"), ("ck", "k"), ("ie", "i"), ("ee", "i"), ("y", "i"),
                 ("tz", "z"), ("c", "k"), ("w", "v"), ("dt", "t"), ("ou", "u")):
        w = w.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", w)          # doppelte Buchstaben


def similarity(a: str, b: str) -> int:
    """0–100. Unterschiedliche Zahlen (Vol. 1 / Vol. 2, Sinfonie Nr. 5 / 6) => 0."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0
    if _DIGITS.findall(" ".join(wa)) != _DIGITS.findall(" ".join(wb)):
        return 0
    ja, jb = "".join(wa), "".join(wb)
    if ja == jb:
        return 100
    scores = [SequenceMatcher(None, ja, jb).ratio(),
              SequenceMatcher(None, " ".join(sorted(wa)), " ".join(sorted(wb))).ratio()]
    pa, pb = "".join(map(_phonetic, wa)), "".join(map(_phonetic, wb))
    if pa == pb:
        scores.append(0.95)
    # Vorname abgekürzt oder verlängert: „Geoff Mack“ / „Geoffrey Mack“, „J. S. Bach“ / „Bach“
    if len(wa) == len(wb) and len(wa) > 1 and wa[-1] == wb[-1] and \
            all(x.startswith(y) or y.startswith(x) for x, y in zip(wa[:-1], wb[:-1])):
        scores.append(0.92)
    return round(max(scores) * 100)


@dataclass
class Group:
    suggestion: str                              # vorgeschlagene richtige Schreibweise
    variants: Counter = field(default_factory=Counter)

    @property
    def total(self) -> int:
        return sum(self.variants.values())


def _bucket_keys(value: str) -> set[str]:
    w = _words(value)
    if not w:
        return set()
    return {w[0][:1], w[-1][:2], "".join(w)[:2]}


def best_spelling(counter: Counter) -> str:
    """Häufigste Schreibweise; bei Gleichstand die mit Sonderzeichen/Akzenten."""
    return max(counter.items(), key=lambda kv: (kv[1], sum(ord(ch) > 127 for ch in kv[0]),
                                                 len(kv[0])))[0]


def find_groups(values: Counter, threshold: int = 85) -> list[Group]:
    """Fasst ähnliche Werte zusammen. Nur Gruppen mit mindestens zwei Schreibweisen."""
    vals = [v for v in values if v and not parse.is_placeholder(v)]
    buckets: dict[str, list[str]] = defaultdict(list)
    for v in vals:
        for k in _bucket_keys(v):
            buckets[k].append(v)
    parent = {v: v for v in vals}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    pre = {}
    for v in vals:
        w = _words(v)
        pre[v] = ("".join(w), "".join(map(_phonetic, w)), w[-1] if w else "")
    limit = threshold / 100
    checked = set()
    for members in buckets.values():
        for i, a in enumerate(members):
            ja, pa, la = pre[a]
            for b in members[i + 1:]:
                if (a, b) in checked or find(a) == find(b):
                    continue
                checked.add((a, b))
                jb, pb, lb = pre[b]
                if not ja or not jb or min(len(ja), len(jb)) / max(len(ja), len(jb)) < 0.5:
                    continue
                if pa != pb and la != lb:
                    sm = SequenceMatcher(None, ja, jb)
                    if sm.real_quick_ratio() < limit or sm.quick_ratio() < limit:
                        continue
                if similarity(a, b) >= threshold:
                    parent[find(a)] = find(b)
    groups: dict[str, Counter] = defaultdict(Counter)
    for v in vals:
        groups[find(v)][v] += values[v]
    out = [Group(best_spelling(c), c) for c in groups.values() if len(c) > 1]
    return sorted(out, key=lambda g: (-g.total, g.suggestion.lower()))


def field_values(items, f: str = "artist") -> Counter:
    """Alle Werte eines Feldes im Plan (nach den Regeln) mit Anzahl der Titel."""
    out = Counter()
    for it in items:
        if it.kind == "skip":
            continue
        v = getattr(it.meta, f, "") if f != "category" else it.category
        v = parse.clean(str(v or ""))
        if v and not parse.is_placeholder(v):
            out[v] += 1
    return out

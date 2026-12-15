"""Cover-Bilder: eingebettet in der Datei oder als Bild im Albumordner."""
from __future__ import annotations

import base64
import os
from pathlib import Path

import mutagen
from mutagen.id3 import ID3

FOLDER_NAMES = ("folder", "cover", "front", "albumart", "album", "albumartsmall")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp")


def embedded_cover(path: str | Path) -> bytes | None:
    """Erstes eingebettetes Bild (Vorderseite bevorzugt) oder None."""
    path = Path(path)
    try:
        if path.suffix.lower() == ".aac":
            tags = ID3(path)
            audio = None
        else:
            audio = mutagen.File(path)
            tags = audio.tags if audio is not None else None
        # FLAC: eigene Bildblöcke
        pics = getattr(audio, "pictures", None) if audio is not None else None
        if pics:
            front = [p for p in pics if getattr(p, "type", 0) == 3]
            return (front or pics)[0].data
        if tags is None:
            return None
        if isinstance(tags, ID3) or hasattr(tags, "getall"):
            frames = tags.getall("APIC") if hasattr(tags, "getall") else []
            if frames:
                front = [f for f in frames if getattr(f, "type", 0) == 3]
                return (front or frames)[0].data
        if "covr" in tags:                                     # MP4/M4A
            covr = tags["covr"]
            return bytes(covr[0]) if covr else None
        if "WM/Picture" in tags:                               # WMA
            raw = tags["WM/Picture"][0].value
            # Aufbau: Typ(1) Länge(4) MIME(utf-16, 0-terminiert) Beschreibung(utf-16) Daten
            i = 5
            for _ in range(2):
                while i + 1 < len(raw) and raw[i:i + 2] != b"\x00\x00":
                    i += 2
                i += 2
            return raw[i:] or None
        for key in ("metadata_block_picture", "METADATA_BLOCK_PICTURE"):  # OGG/Opus
            if key in tags:
                from mutagen.flac import Picture
                return Picture(base64.b64decode(tags[key][0])).data
        for key in ("Cover Art (Front)", "cover art (front)"):           # APEv2
            if key in tags:
                data = bytes(tags[key].value)
                cut = data.find(b"\x00")
                return data[cut + 1:] if cut >= 0 else data
    except Exception:
        return None
    return None


def folder_cover(path: str | Path) -> Path | None:
    """folder.jpg, cover.jpg … im Ordner der Datei."""
    folder = Path(path).parent
    try:
        names = {n.lower(): n for n in os.listdir(folder)}
    except OSError:
        return None
    for base in FOLDER_NAMES:
        for ext in IMAGE_EXT:
            n = names.get(base + ext)
            if n:
                return folder / n
    images = sorted(n for low, n in names.items() if low.endswith(IMAGE_EXT))
    return folder / images[0] if len(images) == 1 else None


def cover_bytes(path: str | Path) -> bytes | None:
    """Cover zur Datei: eingebettet, sonst Bild im Ordner, sonst eingebettet in einer
    anderen Datei desselben Ordners (oft hat nur ein Titel das Bild)."""
    path = Path(path)
    data = embedded_cover(path)
    if data:
        return data
    f = folder_cover(path)
    if not f:
        try:
            siblings = sorted(p for p in path.parent.iterdir()
                              if p != path and p.suffix.lower() == path.suffix.lower())
        except OSError:
            siblings = []
        for other in siblings[:4]:
            data = embedded_cover(other)
            if data:
                return data
    if f:
        try:
            return f.read_bytes()
        except OSError:
            return None
    return None

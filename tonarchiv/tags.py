"""Lesen und Schreiben von Musik-Tags über alle unterstützten Formate.

Alle Formate werden auf ein gemeinsames Feld-Set abgebildet:
title, artist, albumartist, album, year, track, tracktotal, disc, disctotal,
composer, genre, compilation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from pathlib import Path

import mutagen
from mutagen.aac import AAC
from mutagen.asf import ASF
from mutagen.id3 import (ID3, ID3NoHeaderError, TALB, TCMP, TCOM, TCON, TDRC,
                         TIT2, TPE1, TPE2, TPOS, TRCK, TYER)
from mutagen.mp4 import MP4

AUDIO_EXTENSIONS = {
    ".mp3", ".flac", ".m4a", ".m4b", ".mp4", ".aac", ".ogg", ".oga", ".opus",
    ".wma", ".wav", ".aif", ".aiff", ".ape", ".wv", ".mpc",
}
LOSSLESS_EXTENSIONS = {".flac", ".wav", ".aif", ".aiff", ".ape", ".wv"}

TEXT_FIELDS = ("title", "artist", "albumartist", "album", "composer", "genre")
NUM_FIELDS = ("year", "track", "tracktotal", "disc", "disctotal")
ALL_FIELDS = TEXT_FIELDS + NUM_FIELDS + ("compilation",)


@dataclass
class TagInfo:
    title: str = ""
    artist: str = ""
    albumartist: str = ""
    album: str = ""
    composer: str = ""
    genre: str = ""
    year: int = 0
    track: int = 0
    tracktotal: int = 0
    disc: int = 0
    disctotal: int = 0
    compilation: bool = False
    # technische Angaben (werden nicht geschrieben)
    duration: float = 0.0
    bitrate: int = 0
    lossless: bool = False
    readable: bool = True
    error: str = ""

    def fields(self) -> dict:
        d = asdict(self)
        return {k: d[k] for k in ALL_FIELDS}


# ---------------------------------------------------------------- Hilfen

def _first(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    if hasattr(value, "text"):  # ID3-Frame
        value = value.text[0] if value.text else ""
    if hasattr(value, "value"):  # ASF-Attribut
        value = value.value
    return str(value).strip().replace("\x00", "")


def _int(value) -> int:
    m = re.search(r"\d+", _first(value) if not isinstance(value, int) else str(value))
    return int(m.group()) if m else 0


def _pair(value) -> tuple[int, int]:
    s = _first(value)
    m = re.match(r"\s*(\d+)\s*(?:/\s*(\d+))?", s)
    if not m:
        return 0, 0
    return int(m.group(1)), int(m.group(2) or 0)


def _year(value) -> int:
    m = re.search(r"(1[89]\d\d|20\d\d)", _first(value))
    return int(m.group(1)) if m else 0


def _truthy(value) -> bool:
    return _first(value).lower() in ("1", "true", "yes")


# ---------------------------------------------------------------- Lesen

def _read_id3(tags, info: TagInfo) -> None:
    g = lambda k: tags.get(k)
    info.title = _first(g("TIT2"))
    info.artist = _first(g("TPE1"))
    info.albumartist = _first(g("TPE2"))
    if not info.albumartist:
        for frame in tags.getall("TXXX"):
            if "albumartist" in frame.desc.lower().replace(" ", ""):
                info.albumartist = _first(frame)
    info.album = _first(g("TALB"))
    info.composer = _first(g("TCOM"))
    info.genre = _first(g("TCON"))
    info.year = (_year(g("TDRC")) or _year(g("TYER")) or _year(g("TDOR")) or _year(g("TORY"))
                 or _year(g("TDRL")))
    if not info.year:
        for frame in tags.getall("TXXX"):
            if frame.desc.lower().replace(" ", "") in ("originalyear", "originaldate", "year", "date"):
                info.year = _year(frame)
                if info.year:
                    break
    info.track, info.tracktotal = _pair(g("TRCK"))
    info.disc, info.disctotal = _pair(g("TPOS"))
    info.compilation = _truthy(g("TCMP"))


def _read_mp4(tags, info: TagInfo) -> None:
    g = lambda k: tags.get(k)
    info.title = _first(g("\xa9nam"))
    info.artist = _first(g("\xa9ART"))
    info.albumartist = _first(g("aART"))
    info.album = _first(g("\xa9alb"))
    info.composer = _first(g("\xa9wrt"))
    info.genre = _first(g("\xa9gen"))
    info.year = _year(g("\xa9day"))
    trkn = g("trkn")
    if trkn:
        info.track, info.tracktotal = trkn[0][0] or 0, trkn[0][1] or 0
    disk = g("disk")
    if disk:
        info.disc, info.disctotal = disk[0][0] or 0, disk[0][1] or 0
    cpil = g("cpil")
    info.compilation = bool(cpil)


def _read_asf(tags, info: TagInfo) -> None:
    g = lambda k: tags.get(k)
    info.title = _first(g("Title"))
    info.artist = _first(g("Author")) or _first(g("WM/AlbumArtist"))
    info.albumartist = _first(g("WM/AlbumArtist"))
    info.album = _first(g("WM/AlbumTitle"))
    info.composer = _first(g("WM/Composer"))
    info.genre = _first(g("WM/Genre"))
    info.year = _year(g("WM/Year")) or _year(g("WM/OriginalReleaseYear")) or _year(g("WM/OriginalReleaseTime"))
    info.track = _int(g("WM/TrackNumber")) if g("WM/TrackNumber") else _int(g("WM/Track"))
    info.disc, info.disctotal = _pair(g("WM/PartOfSet"))
    info.compilation = _truthy(g("WM/IsCompilation"))


def _read_vorbis_like(tags, info: TagInfo) -> None:
    # Vorbis-Comments (FLAC/OGG/Opus) und APEv2 – Schlüssel case-insensitiv
    low = {k.lower(): v for k, v in tags.items()}
    g = low.get
    info.title = _first(g("title"))
    info.artist = _first(g("artist"))
    info.albumartist = _first(g("albumartist") or g("album artist") or g("album_artist"))
    info.album = _first(g("album"))
    info.composer = _first(g("composer"))
    info.genre = _first(g("genre"))
    info.year = (_year(g("date") or g("year")) or _year(g("originaldate"))
                 or _year(g("originalyear")))
    info.track, info.tracktotal = _pair(g("tracknumber") or g("track"))
    info.tracktotal = info.tracktotal or _int(g("tracktotal") or g("totaltracks"))
    info.disc, info.disctotal = _pair(g("discnumber") or g("disc"))
    info.compilation = _truthy(g("compilation"))


def read_tags(path: str | Path) -> TagInfo:
    path = Path(path)
    info = TagInfo(lossless=path.suffix.lower() in LOSSLESS_EXTENSIONS)
    try:
        if path.suffix.lower() == ".aac":
            audio = AAC(path)
            try:
                tags = ID3(path)
            except ID3NoHeaderError:
                tags = None
        else:
            audio = mutagen.File(path)
            tags = audio.tags if audio is not None else None
        if audio is None:
            info.readable = False
            info.error = "Format nicht erkannt"
            return info
        info.duration = float(getattr(audio.info, "length", 0) or 0)
        info.bitrate = int(getattr(audio.info, "bitrate", 0) or 0)
        if tags is None:
            return info
        if isinstance(tags, ID3):
            _read_id3(tags, info)
        elif isinstance(audio, MP4):
            _read_mp4(tags, info)
        elif isinstance(audio, ASF):
            _read_asf(tags, info)
        else:
            _read_vorbis_like(tags, info)
    except Exception as exc:  # defekte Dateien dürfen den Lauf nicht stoppen
        info.readable = False
        info.error = f"{type(exc).__name__}: {exc}"
    return info


# ---------------------------------------------------------------- Schreiben

def _drop(tags, key) -> None:
    if key in tags:
        del tags[key]


def _id3_write(tags: ID3, values: dict) -> None:
    def setf(frame_cls, key, text):
        if text in ("", 0, None, False):
            tags.delall(key)
        else:
            tags.setall(key, [frame_cls(encoding=3, text=[str(text)])])

    for name, cls, key in (("title", TIT2, "TIT2"), ("artist", TPE1, "TPE1"),
                           ("albumartist", TPE2, "TPE2"), ("album", TALB, "TALB"),
                           ("composer", TCOM, "TCOM"), ("genre", TCON, "TCON")):
        if name in values:
            setf(cls, key, values[name])
    if "year" in values:
        tags.delall("TYER")
        setf(TDRC, "TDRC", values["year"] or "")
    if "track" in values or "tracktotal" in values:
        t, tt = values.get("track", 0), values.get("tracktotal", 0)
        setf(TRCK, "TRCK", (f"{t}/{tt}" if tt else str(t)) if t else "")
    if "disc" in values or "disctotal" in values:
        d, dt = values.get("disc", 0), values.get("disctotal", 0)
        setf(TPOS, "TPOS", (f"{d}/{dt}" if dt else str(d)) if d else "")
    if "compilation" in values:
        setf(TCMP, "TCMP", "1" if values["compilation"] else "")


def _mp4_write(tags, values: dict) -> None:
    keymap = {"title": "\xa9nam", "artist": "\xa9ART", "albumartist": "aART",
              "album": "\xa9alb", "composer": "\xa9wrt", "genre": "\xa9gen"}
    for name, key in keymap.items():
        if name in values:
            if values[name]:
                tags[key] = [values[name]]
            else:
                _drop(tags, key)
    if "year" in values:
        if values["year"]:
            tags["\xa9day"] = [str(values["year"])]
        else:
            _drop(tags, "\xa9day")
    if "track" in values:
        if values["track"]:
            tags["trkn"] = [(values["track"], values.get("tracktotal", 0))]
        else:
            _drop(tags, "trkn")
    if "disc" in values:
        if values["disc"]:
            tags["disk"] = [(values["disc"], values.get("disctotal", 0))]
        else:
            _drop(tags, "disk")
    if "compilation" in values:
        tags["cpil"] = bool(values["compilation"])


def _asf_write(tags, values: dict) -> None:
    keymap = {"title": "Title", "artist": "Author", "albumartist": "WM/AlbumArtist",
              "album": "WM/AlbumTitle", "composer": "WM/Composer", "genre": "WM/Genre"}
    for name, key in keymap.items():
        if name in values:
            if values[name]:
                tags[key] = [values[name]]
            else:
                _drop(tags, key)
    if "year" in values:
        if values["year"]:
            tags["WM/Year"] = [str(values["year"])]
        else:
            _drop(tags, "WM/Year")
    if "track" in values:
        if values["track"]:
            tags["WM/TrackNumber"] = [str(values["track"])]
        else:
            _drop(tags, "WM/TrackNumber")
    if "disc" in values:
        if values["disc"]:
            dt = values.get("disctotal", 0)
            tags["WM/PartOfSet"] = [f"{values['disc']}/{dt}" if dt else str(values["disc"])]
        else:
            _drop(tags, "WM/PartOfSet")
    if "compilation" in values:
        tags["WM/IsCompilation"] = [bool(values["compilation"])]


def _vorbis_write(tags, values: dict, ape: bool) -> None:
    keymap = {"title": "title", "artist": "artist", "albumartist": "albumartist",
              "album": "album", "composer": "composer", "genre": "genre",
              "year": "date", "compilation": "compilation"}
    if ape:
        keymap.update(title="Title", artist="Artist", albumartist="Album Artist",
                      album="Album", composer="Composer", genre="Genre", year="Year",
                      compilation="Compilation")
    for name, key in keymap.items():
        if name not in values:
            continue
        v = values[name]
        if name == "compilation":
            v = "1" if v else ""
        if v:
            tags[key] = str(v)
        elif key in tags:
            del tags[key]
    tkey, dkey = ("Track", "Disc") if ape else ("tracknumber", "discnumber")
    if "track" in values:
        t, tt = values["track"], values.get("tracktotal", 0)
        if t:
            tags[tkey] = f"{t}/{tt}" if (tt and ape) else str(t)
            if tt and not ape:
                tags["tracktotal"] = str(tt)
        elif tkey in tags:
            del tags[tkey]
    if "disc" in values:
        d = values["disc"]
        if d:
            tags[dkey] = str(d)
        elif dkey in tags:
            del tags[dkey]


def write_tags(path: str | Path, values: dict) -> None:
    """Schreibt die angegebenen Felder; nicht genannte Felder bleiben unberührt.

    Leere Werte (\"\", 0, False) entfernen das Feld.
    """
    path = Path(path)
    ext = path.suffix.lower()
    if not values:
        return
    if ext == ".aac":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        _id3_write(tags, values)
        tags.save(path, v2_version=3)
        return
    audio = mutagen.File(path)
    if audio is None:
        raise ValueError("Format nicht erkannt")
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    if isinstance(tags, ID3):
        _id3_write(tags, values)
        audio.save(v2_version=3)
        return
    if isinstance(audio, MP4):
        _mp4_write(tags, values)
    elif isinstance(audio, ASF):
        _asf_write(tags, values)
    else:
        from mutagen.apev2 import APEv2
        _vorbis_write(tags, values, ape=isinstance(tags, APEv2))
    audio.save()

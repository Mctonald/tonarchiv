import shutil
from pathlib import Path

import pytest

from tonarchiv import fingerprint, rules
from tonarchiv.config import Settings
from tonarchiv.executor import Journal, execute, undo
from tonarchiv.planner import CHECK, DUPLICATE, OK, duplicate_candidates, make_plan
from tonarchiv.scanner import Track, scan
from tonarchiv.tags import TagInfo, read_tags
from test_roundtrip import make_audio

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg fehlt")


def T(rel, **tags):
    dur = tags.pop("duration", 200)
    br = tags.pop("bitrate", 192000)
    p = Path("/q") / rel
    return Track(src=p, rel=Path(rel), size=1000, mtime=0,
                 tags=TagInfo(duration=dur, bitrate=br, **tags))


def plan_of(tracks, **kw):
    s = Settings(**kw)
    return {i.track.rel.as_posix(): i for i in make_plan(tracks, s, "/z").items}


def test_condition_operators():
    ctx = {"artist": "Unknown", "year": 0, "bitrate": 128, "title": "Live in Paris"}
    assert rules.check({"field": "artist", "op": "missing"}, ctx)
    assert rules.check({"field": "artist", "op": "placeholder"}, ctx)
    assert rules.check({"field": "year", "op": "missing"}, ctx)
    assert rules.check({"field": "bitrate", "op": "lt", "value": "160"}, ctx)
    assert rules.check({"field": "title", "op": "regex", "value": r"\blive\b"}, ctx)
    assert not rules.check({"field": "title", "op": "starts", "value": "Paris"}, ctx)


def test_default_rules_fill_from_names():
    p = plan_of([T("Pop/Paul Kuhn-Die Farbe der Liebe.mp3"),
                 T("Pop/C A E - Cae Gauntt/07 AudioTrack 07.mp3", artist="no artist",
                   title="AudioTrack 07", track=7)])
    a = p["Pop/Paul Kuhn-Die Farbe der Liebe.mp3"]
    assert (a.meta.artist, a.meta.title, a.status) == ("Paul Kuhn", "Die Farbe der Liebe", CHECK)
    assert a.dest == Path("/z/Pop/Paul Kuhn/Die Farbe der Liebe.mp3")
    assert "Interpret fehlt → aus Dateiname, sonst Ordnername" in a.rules
    b = p["Pop/C A E - Cae Gauntt/07 AudioTrack 07.mp3"]
    # Titel ist nur ein Platzhalter -> nicht ermittelbar -> _Unsortiert
    assert b.meta.artist == "C A E" and b.meta.title == "" and b.status == "unbekannt"
    assert b.dest.parts[2] == "_Unsortiert"


def test_custom_tag_rules_and_aliases():
    s = Settings()
    s.tag_rules = rules.default_tag_rules() + [
        rules._r("Single Version weg", [("title", "contains", " - Single Version")],
                 [("remove_text", "title", " - Single Version")]),
        rules._r("Großschreibung", [("artist", "present", "")], [("case", "artist", "title")]),
        rules._r("Jahr fehlt → 1900", [("year", "missing", "")], [("set", "year", "1900")]),
    ]
    s.aliases = {"artist": {"Andre Rieu": "André Rieu"}}
    items = make_plan([T("Pop/x.mp3", artist="camouflage", title="Love Is A Shield - Single Version"),
                       T("Pop/y.mp3", artist="Andre Rieu", title="Clavelitos", year=2001)], s, "/z").items
    x, y = items
    assert x.meta.title == "Love Is A Shield" and x.meta.artist == "Camouflage" and x.meta.year == 1900
    assert x.tag_changes["title"] == "Love Is A Shield" and x.tag_changes["year"] == 1900
    assert y.meta.artist == "André Rieu" and y.dest == Path("/z/Pop/André Rieu/Clavelitos.mp3")


def test_placement_rules():
    album = [T(f"Klassik/Messe/{i:02d}.mp3", artist="Chor", title=f"Satz {i}", album="Messe",
               composer="Bach", track=i) for i in (1, 2)]
    p = plan_of(album)
    # 2 Titel -> laut Standardregel Einzeltitel; Klassik -> Komponist als Ordner
    assert p["Klassik/Messe/01.mp3"].dest == Path("/z/Klassik/Bach/Satz 1.mp3")
    s = Settings()
    s.placement_rules = rules.default_placement_rules() + [
        rules._r("Klassik immer als Album", [("category", "eq", "Klassik")], [("as_album", "", "")]),
        rules._r("Eigene Vorlage", [("category", "eq", "Klassik")],
                 [("template", "", "{Kategorie}\\{Interpret}\\{Album}\\{Nr}. {Titel}")]),
    ]
    items = make_plan(album, s, "/z").items
    assert items[0].dest == Path("/z/Klassik/Bach/Messe/01. Satz 1.mp3")
    assert items[0].kind == "album"


def test_duplicate_preferences_and_actions():
    tracks = [T("Pop/a/Song.mp3", artist="X", title="Song", bitrate=128000),
              T("Pop/b/Song.1.mp3", artist="X", title="Song", bitrate=320000),
              T("Pop/c/Song.flac", artist="X", title="Song", duration=201, bitrate=900000,
                lossless=True),
              T("Pop/d/Song (Live).mp3", artist="X", title="Song (Live)", duration=260)]
    p = plan_of(tracks)
    assert p["Pop/c/Song.flac"].status != DUPLICATE
    assert p["Pop/a/Song.mp3"].status == DUPLICATE and p["Pop/b/Song.1.mp3"].status == DUPLICATE
    assert p["Pop/a/Song.mp3"].dest.parts[2] == "_Duplikate"
    assert p["Pop/d/Song (Live).mp3"].status != DUPLICATE
    s = Settings()
    s.duplicates["preferences"] = ["bitrate"]
    s.duplicates["action"] = "keep"
    items = {i.track.rel.as_posix(): i for i in make_plan(tracks, s, "/z").items}
    assert items["Pop/c/Song.flac"].status != DUPLICATE        # höchste Bitrate
    assert items["Pop/a/Song.mp3"].kind == "skip" and items["Pop/a/Song.mp3"].dest == Path("/q/Pop/a/Song.mp3")


@needs_ffmpeg
@pytest.mark.skipif(fingerprint.available() is None, reason="weder fpcalc noch ffmpeg mit Chromaprint")
def test_fingerprint_separates_different_recordings(tmp_path):
    a = make_audio(tmp_path / "Pop" / "a" / "Lied.mp3", "mp3", freq=440, seconds=30,
                   artist="X", title="Lied")
    b = make_audio(tmp_path / "Pop" / "b" / "Lied.mp3", "mp3", freq=440, seconds=30,
                   artist="X", title="Lied")
    c = make_audio(tmp_path / "Pop" / "c" / "Lied.mp3", "mp3", freq=1500, seconds=30,
                   artist="X", title="Lied")
    res = scan(tmp_path)
    s = Settings()
    plan = make_plan(res.tracks, s, tmp_path / "Z")
    cands = duplicate_candidates(plan, s.duplicates)
    assert len(cands) == 3
    fingerprint.fingerprint_tracks(cands)
    by = {i.track.rel.as_posix(): i for i in make_plan(res.tracks, s, tmp_path / "Z").items}
    dups = [k for k, v in by.items() if v.status == DUPLICATE]
    assert len(dups) == 1 and "c/" not in dups[0]
    assert "Fingerabdruck bestätigt" in by[dups[0]].note


@needs_ffmpeg
def test_tags_only_mode(tmp_path):
    src = tmp_path / "Musik"
    f = make_audio(src / "Pop" / "Paul Kuhn-Die Farbe der Liebe.mp3", "mp3")
    res = scan(src)
    plan = make_plan(res.tracks, Settings(), tmp_path / "Z")
    j = Journal(tmp_path / "j.db")
    run = execute(plan, src, j, move=False)
    assert f.exists() and not (tmp_path / "Z").exists()
    assert read_tags(f).artist == "Paul Kuhn"
    undo(run, j)
    assert read_tags(f).artist == "" and f.exists()

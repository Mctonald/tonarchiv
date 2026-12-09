"""Begleitdateien, Audials nach Genre, Speicherplatz (ab 0.5)."""
from pathlib import Path

from tonarchiv.config import GENRE_CATEGORY, Settings
from tonarchiv.executor import Journal, execute, space_needed, undo
from tonarchiv.planner import category_from_genre, make_plan, plan_extras
from tonarchiv.scanner import scan
from test_roundtrip import make_audio, needs_ffmpeg


def test_category_from_genre():
    cats = ["Klassik", "Geistlich", "Contemporary", "Volksmusik", "Bluegrass", "Comedy"]
    assert category_from_genre("Classical", cats) == "Klassik"
    assert category_from_genre("klassik", cats) == "Klassik"
    assert category_from_genre("Gospel; Pop", cats) == "Geistlich"
    assert category_from_genre("Country", cats) == "Bluegrass"
    assert category_from_genre("Hip-Hop", cats) == ""
    assert category_from_genre("", cats) == ""


def test_settings_migrate_audials():
    s = Settings(category_map={"Audials Recorded Music": "Audials Recorded Music", "Klassik": "Klassik"})
    s.migrate()
    assert s.category_map["Audials Recorded Music"] == GENRE_CATEGORY
    assert s.category_map["Klassik"] == "Klassik"


def _lib(tmp_path):
    src = tmp_path / "Musik"
    alb = src / "Geistlich" / "Hymnen"
    for i in (1, 2, 3):
        make_audio(alb / f"{i:02d} Lied {i}.mp3", "mp3", title=f"Lied {i}", artist="Chor",
                   album="Hymnen", date="2001", track=str(i))
    (alb / "folder.jpg").write_bytes(b"cover")
    (alb / "Scans").mkdir()
    (alb / "Scans" / "booklet.pdf").write_bytes(b"pdf")
    (alb / "desktop.ini").write_text("x")
    (src / "Geistlich" / "liste.m3u").write_text("Hymnen/01 Lied 1.mp3")
    make_audio(src / "Audials Recorded Music" / "Song.mp3", "mp3", title="Song", artist="Sänger",
               genre="Gospel")
    make_audio(src / "Audials Recorded Music" / "Rap.mp3", "mp3", title="Rap", artist="MC",
               genre="Hip-Hop")
    return src


@needs_ffmpeg
def test_companions_move_and_undo(tmp_path):
    src = _lib(tmp_path)
    target = tmp_path / "Neu"
    s = Settings(category_map={"Geistlich": "Geistlich", "Audials Recorded Music": GENRE_CATEGORY})
    res = scan(src)
    plan = make_plan(res.tracks, s, target)
    plan_extras(plan, res.ignored, src, s)
    by = {e.src.name: e for e in plan.extras}
    album = target / "Geistlich" / "Chor" / "Hymnen (2001)"
    assert by["folder.jpg"].dest == album / "folder.jpg"
    assert by["booklet.pdf"].dest == album / "Scans" / "booklet.pdf"
    assert by["liste.m3u"].dest == target / "_Wiedergabelisten" / "Geistlich" / "liste.m3u"
    assert "desktop.ini" not in by
    cats = {i.track.src.name: (i.category, i.kind) for i in plan.items}
    assert cats["Song.mp3"][0] == "Geistlich"
    assert cats["Rap.mp3"][1] == "unsorted"                     # kein passendes Genre
    need, free = space_needed(plan, copy=True)
    assert need >= sum(i.track.size for i in plan.items) and free > 0
    journal = Journal(tmp_path / "j.db")
    run_id = execute(plan, src, journal, copy=False)
    assert (album / "folder.jpg").read_bytes() == b"cover"
    assert (album / "Scans" / "booklet.pdf").exists()
    assert not (src / "Geistlich" / "Hymnen" / "folder.jpg").exists()
    ok, failed = undo(run_id, journal)
    assert failed == 0
    assert (src / "Geistlich" / "Hymnen" / "folder.jpg").read_bytes() == b"cover"
    assert (src / "Geistlich" / "Hymnen" / "Scans" / "booklet.pdf").exists()
    assert not any(p.is_file() for p in target.rglob("*"))


@needs_ffmpeg
def test_tag_cache(tmp_path, monkeypatch):
    import tonarchiv.scanner as sc
    from tonarchiv.tags import write_tags
    src = tmp_path / "M"
    p = make_audio(src / "A" / "x.mp3", "mp3", title="Eins", artist="X")
    db = tmp_path / "c.db"
    assert scan(src, cache=db).tracks[0].tags.title == "Eins"
    calls = []
    real = sc.read_tags
    monkeypatch.setattr(sc, "read_tags", lambda q: calls.append(q) or real(q))
    assert scan(src, cache=db).tracks[0].tags.title == "Eins" and calls == []   # aus Cache
    write_tags(p, {"title": "Zwei"})
    assert scan(src, cache=db).tracks[0].tags.title == "Zwei" and len(calls) == 1

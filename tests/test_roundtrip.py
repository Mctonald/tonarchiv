import shutil
import subprocess
from pathlib import Path

import pytest

from tonarchiv import executor
from tonarchiv.config import Settings
from tonarchiv.executor import Journal, execute, undo
from tonarchiv.pathing import build_relpath, safe_component
from tonarchiv.parse import guess_from_filename, split_disc
from tonarchiv.planner import make_plan
from tonarchiv.scanner import scan
from tonarchiv.tags import read_tags, write_tags

SAMPLES = Path("/mnt/user-data/uploads/Musik")


def make_audio(path: Path, fmt: str, freq: int = 440, seconds: int = 2, **meta):
    path.parent.mkdir(parents=True, exist_ok=True)
    args = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
            f"sine=frequency={freq}:duration={seconds}"]
    for k, v in meta.items():
        args += ["-metadata", f"{k}={v}"]
    codec = {"mp3": ["-c:a", "libmp3lame"], "flac": ["-c:a", "flac"], "m4a": ["-c:a", "aac"],
             "ogg": ["-c:a", "libvorbis"], "opus": ["-c:a", "libopus"], "wma": ["-c:a", "wmav2"],
             "wav": []}[fmt]
    subprocess.run(args + codec + [str(path)], check=True)
    return path


needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg fehlt")


@needs_ffmpeg
@pytest.mark.parametrize("fmt", ["mp3", "flac", "m4a", "ogg", "opus", "wma", "wav"])
def test_tags_roundtrip_all_formats(tmp_path, fmt):
    p = make_audio(tmp_path / f"x.{fmt}", fmt)
    write_tags(p, {"title": "Grüße", "artist": "André", "albumartist": "André",
                   "album": "Ä Album", "year": 1999, "track": 3, "disc": 2,
                   "genre": "Geistlich", "composer": "Bach"})
    t = read_tags(p)
    assert (t.title, t.artist, t.album, t.year, t.track, t.genre) == \
           ("Grüße", "André", "Ä Album", 1999, 3, "Geistlich")
    assert t.albumartist == "André" and t.composer == "Bach" and t.disc == 2
    write_tags(p, {"year": 0, "composer": ""})
    t = read_tags(p)
    assert t.year == 0 and t.composer == "" and t.title == "Grüße"


def test_filename_guesses():
    g = guess_from_filename("14 How Great Thou Art.1")
    assert (g.track, g.title, g.artist) == (14, "How Great Thou Art", "")
    g = guess_from_filename("Paul Kuhn-Die Farbe der Liebe")
    assert (g.artist, g.title) == ("Paul Kuhn", "Die Farbe der Liebe")
    g = guess_from_filename("1-05 Bach_ Italian Concerto")
    assert (g.disc, g.track, g.title) == (1, 5, "Bach: Italian Concerto")
    g = guess_from_filename("Sir Peter Ustinov - Text_2")
    assert (g.artist, g.title) == ("Sir Peter Ustinov", "Text")
    assert split_disc("Musical Memories  CD 2") == ("Musical Memories", 2)
    assert split_disc("Bach Highlights [Disc 1]") == ("Bach Highlights", 1)


def test_safe_names():
    assert safe_component('AC/DC: Live? "1991".') == "AC-DC - Live '1991'"
    assert safe_component("CON") == "CON_"
    parts = build_relpath("{Kategorie}\\{Interpret}\\{Album}[ ({Jahr})]\\[CD{CD}\\][{Nr} - ]{Titel}",
                          {"Kategorie": "Pop", "Interpret": "X", "Album": "A", "Jahr": "",
                           "CD": "", "Nr": "", "Titel": "T"}, ".mp3")
    assert parts == ["Pop", "X", "A", "T.mp3"]


def _library(tmp_path):
    src = tmp_path / "Musik"
    for i in range(1, 5):
        make_audio(src / "Geistlich" / "Hymnen" / f"{i:02d} Lied {i}.mp3", "mp3",
                   title=f"Lied {i}", artist="Chor", album="Hymnen", date="2001", track=str(i))
    make_audio(src / "Geistlich" / "Hymnen" / "02 Lied 2.1.mp3", "mp3",
               title="Lied 2", artist="Chor", album="Hymnen", track="2")      # Duplikat
    make_audio(src / "Contemporary" / "Paul Kuhn-Die Farbe der Liebe.mp3", "mp3")
    make_audio(src / "Klassik" / "01 - Artist - Track 1.mp3", "mp3",
               title="Track 1", artist="Artist", album="Album")
    make_audio(src / "lose.mp3", "mp3", title="Lose", artist="Jemand")
    (src / "Geistlich" / "Hymnen" / "liste.m3u").write_text("x")
    return src


@needs_ffmpeg
def test_full_run_and_undo(tmp_path, monkeypatch):
    src = _library(tmp_path)
    target = tmp_path / "Neu"
    before = sorted(p.relative_to(src) for p in src.rglob("*") if p.is_file())
    tags_before = {p.relative_to(src): read_tags(p).fields() for p in src.rglob("*.mp3")}

    res = scan(src)
    assert len(res.tracks) == 8 and len(res.ignored) == 1
    plan = make_plan(res.tracks, Settings(), target)
    by = {i.track.rel.as_posix(): i for i in plan.items}
    assert by["Geistlich/Hymnen/01 Lied 1.mp3"].dest == target / "Geistlich/Chor/Hymnen (2001)/01 - Lied 1.mp3"
    dups = [i for i in plan.items if i.status == "duplikat"]
    assert len(dups) == 1 and str(dups[0].dest).startswith(str(target / "_Duplikate"))
    assert by["Contemporary/Paul Kuhn-Die Farbe der Liebe.mp3"].dest == \
        target / "Contemporary/Paul Kuhn/Die Farbe der Liebe.mp3"
    assert by["Contemporary/Paul Kuhn-Die Farbe der Liebe.mp3"].status == "pruefen"
    assert by["Klassik/01 - Artist - Track 1.mp3"].status == "unbekannt"
    assert by["lose.mp3"].dest == target / "_Unsortiert/lose.mp3"

    # Laufwerkswechsel simulieren -> Kopie + Prüfsumme
    monkeypatch.setattr(executor, "_same_volume", lambda a, b: False)
    journal = Journal(tmp_path / "j.db")
    run_id = execute(plan, src, journal)
    assert all(i.dest.exists() for i in plan.items)
    assert (src / "Geistlich/Hymnen/liste.m3u").exists()        # Nicht-Musik bleibt
    assert not (src / "Contemporary").exists()                  # leerer Ordner entfernt
    t = read_tags(target / "Contemporary/Paul Kuhn/Die Farbe der Liebe.mp3")
    assert (t.artist, t.title, t.genre) == ("Paul Kuhn", "Die Farbe der Liebe", "Contemporary")

    ok, failed = undo(run_id, journal)
    assert failed == 0
    after = sorted(p.relative_to(src) for p in src.rglob("*") if p.is_file())
    assert after == before
    assert {p.relative_to(src): read_tags(p).fields() for p in src.rglob("*.mp3")} == tags_before
    assert not any(p.is_file() for p in target.rglob("*"))


def test_never_overwrites(tmp_path):
    a, b = tmp_path / "a.mp3", tmp_path / "x" / "b.mp3"
    a.write_bytes(b"1"); b.parent.mkdir(); b.write_bytes(b"2")
    with pytest.raises(FileExistsError):
        executor.safe_move(a, b)
    assert b.read_bytes() == b"2" and a.exists()


@pytest.mark.skipif(not SAMPLES.exists(), reason="keine Stichprobe")
def test_real_samples_plan(tmp_path):
    work = tmp_path / "Musik"
    shutil.copytree(SAMPLES, work)
    res = scan(work)
    plan = make_plan(res.tracks, Settings(), tmp_path / "Neu")
    journal = Journal(tmp_path / "j.db")
    run_id = execute(plan, work, journal)
    assert all(i.dest.exists() for i in plan.items)
    ok, failed = undo(run_id, journal)
    assert failed == 0
    assert sorted(p.relative_to(work) for p in work.rglob("*") if p.is_file()) == \
        sorted(p.relative_to(SAMPLES) for p in SAMPLES.rglob("*") if p.is_file())

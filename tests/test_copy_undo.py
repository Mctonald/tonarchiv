"""Kopieren statt Verschieben und sicheres Rückgängig (ab 0.4)."""
from tonarchiv.config import Settings
from tonarchiv.executor import Journal, execute, undo
from tonarchiv.planner import make_plan
from tonarchiv.scanner import scan
from tonarchiv.tags import read_tags, write_tags
from test_roundtrip import _library, needs_ffmpeg


@needs_ffmpeg
def test_copy_run_and_undo(tmp_path):
    """Kopieren: Original bleibt bitgleich, Tags nur in der Kopie; Rückgängig entfernt Kopien."""
    import hashlib
    src = _library(tmp_path)
    target = tmp_path / "Neu"
    digest = lambda root: {p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in root.rglob("*") if p.is_file()}
    before = digest(src)
    plan = make_plan(scan(src).tracks, Settings(), target)
    journal = Journal(tmp_path / "j.db")
    run_id = execute(plan, src, journal, copy=True)
    assert digest(src) == before                                # Original unverändert
    copied = target / "Contemporary/Paul Kuhn/Die Farbe der Liebe.mp3"
    assert read_tags(copied).genre == "Contemporary"
    assert journal.runs()[0].mode == "kopieren"
    ok, failed = undo(run_id, journal)
    assert failed == 0 and not any(p.is_file() for p in target.rglob("*"))
    assert digest(src) == before


@needs_ffmpeg
def test_undo_skips_files_changed_after_run(tmp_path):
    src = _library(tmp_path)
    target = tmp_path / "Neu"
    plan = make_plan(scan(src).tracks, Settings(), target)
    journal = Journal(tmp_path / "j.db")
    run_id = execute(plan, src, journal, copy=True)
    changed = target / "Contemporary/Paul Kuhn/Die Farbe der Liebe.mp3"
    write_tags(changed, {"title": "Später geändert"})
    ok, failed = undo(run_id, journal)
    assert failed == 1 and changed.exists()                     # bleibt unangetastet
    assert read_tags(changed).title == "Später geändert"
    err = journal.execute("SELECT error FROM ops WHERE dst=?", (str(changed),)).fetchone()[0]
    assert "verändert" in err


def test_failed_copy_never_deletes_existing(tmp_path):
    """Lag am Ziel schon eine Datei, darf Rückgängig sie nicht löschen."""
    from types import SimpleNamespace
    a = tmp_path / "q" / "a.mp3"; a.parent.mkdir(); a.write_bytes(b"neu")
    b = tmp_path / "z" / "a.mp3"; b.parent.mkdir(); b.write_bytes(b"alt")
    item = SimpleNamespace(kind="album", track=SimpleNamespace(src=a), dest=b, changed_path=True,
                           tag_changes={})
    plan = SimpleNamespace(items=[item], target=tmp_path / "z")
    journal = Journal(tmp_path / "j.db")
    run_id = execute(plan, tmp_path / "q", journal, copy=True)
    assert journal.runs()[0].errors == 1
    undo(run_id, journal)
    assert b.read_bytes() == b"alt" and a.read_bytes() == b"neu"

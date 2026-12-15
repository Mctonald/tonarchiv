"""Cover aus Datei oder Ordner (ab 0.6)."""
from mutagen.id3 import APIC, ID3

from tonarchiv.cover import cover_bytes, embedded_cover
from test_roundtrip import make_audio, needs_ffmpeg


@needs_ffmpeg
def test_cover_sources(tmp_path):
    a = make_audio(tmp_path / "A" / "01.mp3", "mp3", title="1")
    b = make_audio(tmp_path / "A" / "02.mp3", "mp3", title="2")
    assert cover_bytes(a) is None
    t = ID3(b)
    t.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=b"JPEGDATA"))
    t.save()
    assert embedded_cover(b) == b"JPEGDATA"
    assert cover_bytes(a) == b"JPEGDATA"                 # vom Nachbartitel
    c = make_audio(tmp_path / "B" / "01.mp3", "mp3", title="3")
    (tmp_path / "B" / "Folder.jpg").write_bytes(b"FOLDER")
    assert cover_bytes(c) == b"FOLDER"

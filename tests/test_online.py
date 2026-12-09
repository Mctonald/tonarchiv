"""Abgleich mit MusicBrainz – geprüft an echten Antworten (Dezember 2026)."""
from tonarchiv import online as o


def rg(title, date, artist, types=()):
    return {"title": title, "first-release-date": date, "secondary-types": list(types),
            "artist-credit": [{"name": artist}]}


def year(artist, album, *rgs):
    return o.best_year({"release-groups": list(rgs)}, artist, album)


def test_strip_suffix():
    assert o.strip_suffix("Cars 2 (Original Motion Picture Soundtrack)") == "Cars 2"
    assert o.strip_suffix("Rapunzel Neu Verföhnt (Original Score)") == "Rapunzel Neu Verföhnt"
    assert o.strip_suffix("Hudson Hawk - Filmmusik") == "Hudson Hawk"
    assert o.strip_suffix("Stars (The Shack Version)") == "Stars (The Shack Version)"


def test_main_artist():
    assert o.main_artist("Frank Sinatra, Count Basie") == "Frank Sinatra"
    assert o.main_artist("Simon & Garfunkel") == "Simon & Garfunkel"
    assert o.main_artist("Dan + Shay") == "Dan + Shay"


def test_sampler_soundtrack_bevorzugt_hoerbuch_nicht():
    assert year("", "The Chronicles of Narnia: Prince Caspian (Original Soundtrack)",
                rg("The Chronicles of Narnia: Prince Caspian", "2003", "C.S. Lewis", ["Audiobook"]),
                rg("The Chronicles of Narnia: Prince Caspian", "2008-05-13",
                   "Harry Gregson‐Williams", ["Soundtrack"])) == 2008


def test_score_egal_titel_und_interpret_zaehlen():
    assert year("Frank Sinatra, Count Basie", "Ultimate Sinatra",
                rg("Sinatra’s Sinatra", "1963", "Frank Sinatra"),
                rg("Ultimate Sinatra", "2015-04-20", "Frank Sinatra"),
                rg("Ultimate Sinatra", "2011-10-24", "Frank Sinatra")) == 2011


def test_titel_enthalten_nur_mit_interpret():
    assert year("Jerry Lewis", "Just Sings", rg("Jerry Lewis Just Sings", "1995", "Jerry Lewis")) == 1995
    assert year("Bobby Darin", "Wild, Cool & Swingin'",
                rg("Ultra‐Lounge: Wild, Cool & Swingin’: The Artist Collection, Volume 2",
                   "1999-06-08", "Bobby Darin")) == 1999


def test_falscher_interpret_oder_titel():
    assert year("Tom Grant, Valerie Day", "Side By Side - The Duets",
                rg("Side By Side", "1991", "Tom Splitt")) == 0
    assert year("", "Cars 2 (Original Motion Picture Soundtrack)",
                rg("Project Cars 2 (Original Soundtrack)", "2017", "Stephen Baysted", ["Soundtrack"]),
                rg("Cars 2 Book and CD", "2011", "Various Artists", ["Audiobook"])) == 0


def test_abfragen():
    c = o.MusicBrainz(":memory:")
    qs = c.queries("", "Cars 2 (Original Motion Picture Soundtrack)", True)
    assert qs == ['releasegroup:"Cars 2 \\(Original Motion Picture Soundtrack\\)"',
                  'releasegroup:"Cars 2"']
    qs = c.queries("Frank Sinatra, Count Basie", "Ultimate Sinatra", False)
    assert qs[1] == "releasegroup:(Ultimate Sinatra) AND artist:(Frank Sinatra)"


def test_wiederholung_bei_503(monkeypatch):
    import io, urllib.error
    calls = []

    def fake(req, timeout=20):
        calls.append(1)
        if len(calls) < 3:
            raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, io.BytesIO())
        return io.BytesIO(b'{"release-groups": []}')
    monkeypatch.setattr(o.urllib.request, "urlopen", fake)
    monkeypatch.setattr(o.time, "sleep", lambda s: None)
    c = o.MusicBrainz(":memory:")
    assert c.lookup_year("X", "Y") == 0 and len(calls) >= 3

from collections import Counter

from tonarchiv import similar as s
from tonarchiv.gui.models import column_match


def test_similarity_typical_cases():
    assert s.similarity("Beatles", "The Beatles") == 100
    assert s.similarity("André Rieu", "Andre Rieu") == 100
    assert s.similarity("Simon & Garfunkel", "Simon and Garfunkel") == 100
    assert s.similarity("Elvis Presley", "Elvis Presly") >= 90
    assert s.similarity("Geoff Mack", "Geoffrey Mack") >= 90
    assert s.similarity("Tchaikovsky", "Tschaikowsky") >= 85
    assert s.similarity("Vol. 1", "Vol. 2") == 0                  # Zahlen verschieden
    assert s.similarity("Frank Sinatra", "Nancy Sinatra") < 85
    assert s.similarity("Pink", "Pink Floyd") < 85


def test_groups_and_suggestion():
    c = Counter({"The Beatles": 30, "Beatles": 5, "Beatels": 1, "Frank Sinatra": 20,
                 "Nancy Sinatra": 3, "Unbekannt": 9})
    groups = s.find_groups(c, 85)
    assert len(groups) == 1
    assert groups[0].suggestion == "The Beatles" and set(groups[0].variants) == {
        "The Beatles", "Beatles", "Beatels"}
    assert s.find_groups(c, 100)[0].variants.keys() == {"The Beatles", "Beatles"}


def test_column_filter():
    assert column_match("", "(leer)") and not column_match("1999", "(leer)")
    assert column_match("1999", "<2000") and not column_match("2001", "<2000")
    assert column_match("2001", ">=2001") and not column_match("", ">1990")
    assert column_match("Frank Sinatra", "sinatra") and column_match("Weezer", "!sinatra")
    assert column_match("Frank Sinatra, Count Basie", "frank basie")

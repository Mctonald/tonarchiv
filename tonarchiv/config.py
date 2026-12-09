"""Einstellungen und Regel-Profil (JSON im Benutzerprofil)."""
from __future__ import annotations

import copy
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import rules

# Wert in der Kategorie-Zuordnung: Kategorie aus dem Genre-Tag ableiten
GENRE_CATEGORY = "{Genre}"


def app_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    d = base / "Tonarchiv"
    d.mkdir(parents=True, exist_ok=True)
    return d


# Felder, die zum Regel-Profil gehören (Export/Import)
PROFILE_FIELDS = ("album_template", "compilation_template", "single_template", "various_name",
                  "unsorted_folder", "duplicates_folder", "category_map", "tag_rules",
                  "placement_rules", "aliases", "auto_unify", "duplicates", "views",
                  "write_tags", "remove_empty_source_dirs", "carry_companions",
                  "playlists_folder")


@dataclass
class Settings:
    source: str = ""
    target: str = ""
    acoustid_key: str = ""
    source_is_category: bool = False   # Quellordner selbst ist eine Kategorie (z. B. E:\\Musik\\Klassik)
    # Vorlagen: {Kategorie} {Interpret} {Album} {Jahr} {CD} {Nr} {Titel} {Titelinterpret}
    album_template: str = "{Kategorie}\\{Interpret}\\{Album}[ ({Jahr})]\\[CD{CD}\\][{Nr} - ]{Titel}"
    compilation_template: str = "{Kategorie}\\{Interpret}\\{Album}[ ({Jahr})]\\[CD{CD}\\][{Nr} - ]{Titelinterpret} - {Titel}"
    single_template: str = "{Kategorie}\\{Interpret}\\{Titel}"
    various_name: str = "Diverse Interpreten"
    unsorted_folder: str = "_Unsortiert"
    duplicates_folder: str = "_Duplikate"
    # Hauptordner der Quelle -> Kategorie im Ziel ("" = keine Kategorie)
    category_map: dict = field(default_factory=dict)
    tag_rules: list = field(default_factory=rules.default_tag_rules)
    placement_rules: list = field(default_factory=rules.default_placement_rules)
    # {"artist": {"Andre Rieu": "André Rieu"}, ...}
    aliases: dict = field(default_factory=dict)
    auto_unify: bool = True
    duplicates: dict = field(default_factory=rules.default_duplicates)
    views: list = field(default_factory=list)      # eigene Ansichten
    write_tags: bool = True
    remove_empty_source_dirs: bool = True
    carry_companions: bool = True              # Cover, Booklets usw. mit ins Albumverzeichnis
    playlists_folder: str = "_Wiedergabelisten"

    @classmethod
    def path(cls) -> Path:
        return app_dir() / "einstellungen.json"

    @classmethod
    def load(cls) -> "Settings":
        try:
            data = json.loads(cls.path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        s = cls()
        for k, v in data.items():
            if k in cls.__dataclass_fields__:
                setattr(s, k, v)
        # neue Duplikat-Optionen ergänzen
        d = rules.default_duplicates()
        d.update(s.duplicates or {})
        s.duplicates = d
        s.migrate()
        return s

    def migrate(self) -> None:
        """Audials-Aufnahmen bilden keine eigene Kategorie, sondern werden nach Genre verteilt."""
        for k, v in list((self.category_map or {}).items()):
            if "audials" in k.lower() and v == k:
                self.category_map[k] = GENRE_CATEGORY

    def save(self) -> None:
        self.path().write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False),
                               encoding="utf-8")

    def export_profile(self, path: str | Path) -> None:
        data = {k: getattr(self, k) for k in PROFILE_FIELDS}
        Path(path).write_text(json.dumps({"tonarchiv_profil": 1, **data}, indent=2,
                                         ensure_ascii=False), encoding="utf-8")

    def import_profile(self, path: str | Path) -> None:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if "tonarchiv_profil" not in data:
            raise ValueError("Keine Tonarchiv-Profildatei")
        for k in PROFILE_FIELDS:
            if k in data:
                setattr(self, k, data[k])

    def reset_rules(self) -> None:
        fresh = Settings()
        for k in ("tag_rules", "placement_rules", "duplicates"):
            setattr(self, k, copy.deepcopy(getattr(fresh, k)))

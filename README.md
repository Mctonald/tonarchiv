# Tonarchiv

Ordnet eine Musiksammlung unter Windows 10/11 in eine einheitliche Ordnerstruktur:

```
Kategorie\Interpret\Album (Jahr)\Nr - Titel
```

* liest MP3, FLAC, M4A/AAC/ALAC, OGG, Opus, WMA, WAV, AIFF, APE, WavPack
* übernimmt die bisherigen Hauptordner als Kategorien (Klassik, Geistlich, …)
* ergänzt fehlende Angaben aus Datei- und Ordnernamen, vereinheitlicht Schreibweisen
* erkennt Duplikate; die beste Fassung bleibt, der Rest geht nach `_Duplikate`
* zeigt vorher eine Vorschau; nichts wird gelöscht, jeder Lauf ist rückgängig zu machen
* **Workbench**: Regeln nach dem Muster „Wenn … dann …“ für fehlende/falsche Tags,
  Schreibweisen, Duplikate und Ablage; gespeicherte Ansichten; Tag-Editor für mehrere Titel
* Duplikate werden per Audio-Fingerabdruck (Chromaprint/fpcalc, lokal) bestätigt

## Benutzung

1. `Tonarchiv.exe` starten (aus `Tonarchiv-windows.zip`, entpacken genügt).
2. Quelle (bisherige Sammlung) und Ziel (neuer, leerer Ordner) wählen.
3. **Einlesen** – die Tabelle zeigt für jede Datei den neuen Pfad.
   Ampel: *Sicher*, *Prüfen* (aus Dateinamen abgeleitet), *Unbekannt* (→ `_Unsortiert`), *Duplikat*.
4. Unter **Regeln** festlegen, wie ergänzt, vereinheitlicht, aussortiert und abgelegt wird.
   Jede Zeile zeigt, welche Regeln gegriffen haben.
5. Einzelne Titel oder ganze Auswahlen in der Seitenleiste korrigieren.
6. **Nur Tags speichern** (Dateien bleiben liegen) oder **Einsortieren**.
   Über *Verlauf / Rückgängig* lässt sich jeder Lauf zurücksetzen.

Regeln, Schreibweisen und Ansichten lassen sich als Profil (JSON) exportieren und importieren.

Einstellungen und Protokoll liegen in `%APPDATA%\Tonarchiv`.

## Entwicklung

```
pip install -r requirements.txt pytest
python -m pytest
python -m tonarchiv
```

Die Windows-Anwendung baut GitHub Actions bei jedem Push (`.github/workflows/build.yml`);
ein Tag `v*` erzeugt zusätzlich ein Release mit der ZIP-Datei.

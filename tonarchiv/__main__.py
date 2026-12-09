"""Startpunkt: python -m tonarchiv"""
import sys


def _translation_dirs(qt_path: str) -> list[str]:
    from pathlib import Path

    import PySide6
    root = Path(PySide6.__file__).resolve().parent
    dirs = [qt_path, str(root / "translations"), str(root / "Qt" / "translations")]
    base = getattr(sys, "_MEIPASS", None)
    if base:
        dirs.append(str(Path(base) / "PySide6" / "translations"))
    return [d for d in dirs if d and Path(d).is_dir()]


def main() -> int:
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
    from PySide6.QtWidgets import QApplication

    from .gui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Tonarchiv")
    app.setOrganizationName("Tonarchiv")
    # Standardknöpfe (Ja/Nein/Abbrechen) auf Deutsch – auch im fertigen Windows-Programm
    translator = QTranslator(app)
    for folder in _translation_dirs(QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        if translator.load(QLocale(QLocale.German), "qtbase", "_", folder):
            app.installTranslator(translator)
            break
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

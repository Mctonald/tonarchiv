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


def _install_german(app) -> None:
    """Standardknöpfe (Ja/Nein/Abbrechen) auf Deutsch – auch im fertigen Windows-Programm.
    Das Ergebnis steht in %APPDATA%\\Tonarchiv\\start.log (hilft bei der Fehlersuche)."""
    from pathlib import Path

    from PySide6.QtCore import QLibraryInfo, QTranslator
    log = []
    try:
        dirs = _translation_dirs(QLibraryInfo.path(QLibraryInfo.TranslationsPath))
        log.append(f"Ordner: {dirs}")
        app._translators = []
        for name in ("qtbase_de.qm", "qt_de.qm"):
            for d in dirs:
                f = Path(d) / name
                if not f.is_file():
                    continue
                t = QTranslator(app)
                ok = t.load(str(f))
                log.append(f"{f}: {'geladen' if ok else 'nicht ladbar'}")
                if ok:
                    app.installTranslator(t)
                    app._translators.append(t)
                    break
    except Exception as exc:                      # Übersetzung ist nie ein Grund abzubrechen
        log.append(f"Fehler: {exc!r}")
    try:
        from .config import app_dir
        (app_dir() / "start.log").write_text("\n".join(log), encoding="utf-8")
    except Exception:
        pass


def _german_questions() -> None:
    """Rückfragen immer mit „Ja“/„Nein“ – unabhängig davon, ob Qt-Übersetzungen greifen."""
    from PySide6.QtWidgets import QMessageBox

    def question(parent, title, text, buttons=QMessageBox.Yes | QMessageBox.No,
                 default=QMessageBox.NoButton):
        box = QMessageBox(QMessageBox.Question, title, text, buttons, parent)
        for btn, label in ((QMessageBox.Yes, "Ja"), (QMessageBox.No, "Nein"),
                           (QMessageBox.Cancel, "Abbrechen")):
            b = box.button(btn)
            if b is not None:
                b.setText(label)
        if default != QMessageBox.NoButton:
            box.setDefaultButton(default)
        box.exec()
        clicked = box.clickedButton()
        return box.standardButton(clicked) if clicked is not None else QMessageBox.No

    QMessageBox.question = staticmethod(question)


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from .gui.workbench import Workbench as MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Tonarchiv")
    app.setOrganizationName("Tonarchiv")
    _install_german(app)
    _german_questions()
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

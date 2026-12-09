"""Startpunkt: python -m tonarchiv"""
import sys


def main() -> int:
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
    from PySide6.QtWidgets import QApplication

    from .gui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Tonarchiv")
    app.setOrganizationName("Tonarchiv")
    # Standardknöpfe (Ja/Nein/Abbrechen) auf Deutsch
    translator = QTranslator(app)
    if translator.load(QLocale(QLocale.German), "qtbase", "_",
                       QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(translator)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

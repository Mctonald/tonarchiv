"""Cover-Vorschaubilder: werden im Hintergrund geladen, nur für sichtbare Zeilen."""
from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap

from ..cover import cover_bytes


class _Signals(QObject):
    done = Signal(object, object)      # key, QImage | None


class _Job(QRunnable):
    def __init__(self, key, path, size, signals):
        super().__init__()
        self.key, self.path, self.size, self.signals = key, path, size, signals

    def run(self):
        img = None
        data = cover_bytes(self.path)
        if data:
            q = QImage()
            if q.loadFromData(data):
                img = q.scaled(self.size, self.size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.signals.done.emit(self.key, img)


class CoverCache(QObject):
    """get(key, path) liefert ein QPixmap oder None (dann wird geladen und später
    `changed` ausgelöst). Bilder werden in zwei Größen vorgehalten."""
    changed = Signal()

    def __init__(self, size: int = 160, parent=None):
        super().__init__(parent)
        self.size = size
        self.images: dict = {}          # key -> QImage | None (None = kein Cover)
        self.pixmaps: dict = {}
        self.pending: set = set()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.signals = _Signals()
        self.signals.done.connect(self._done)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.changed.emit)
        self.enabled = True

    def get(self, key, path, size: int | None = None):
        if not self.enabled:
            return None
        size = size or self.size
        pk = (key, size)
        if pk in self.pixmaps:
            return self.pixmaps[pk]
        if key in self.images:
            img = self.images[key]
            pm = QPixmap.fromImage(img.scaled(size, size, Qt.KeepAspectRatio,
                                              Qt.SmoothTransformation)) if img is not None else None
            self.pixmaps[pk] = pm
            return pm
        if key not in self.pending:
            self.pending.add(key)
            self.pool.start(_Job(key, path, self.size, self.signals))
        return None

    def _done(self, key, img):
        self.pending.discard(key)
        self.images[key] = img
        self.timer.start()

    def clear_queue(self):
        self.pool.clear()
        self.pending.clear()

# SPDX-License-Identifier: GPL-3.0-or-later
"""Volume, brightness and skipping: the part of `System` that is the same on Linux and Windows."""
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

SEEK_SLIDE, SEEK_TAP = 60, 10  # seconds for a full-width slide, and for one tap


class Levels(QObject):
    """Subclasses send the newest levels in `_flush`, and turn the sound back on in `_unmute`."""

    changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.level = {"volume": None, "brightness": None}  # 0..1, None until known
        self.muted = False
        self.skipped = 0.0  # seconds, during the current touch
        self._seek = 0.0  # seconds not yet sent to the player
        self._sent = {}
        self.timer = QTimer(self, interval=30, singleShot=True, timeout=self._flush)

    def slide(self, what, change):
        if what == "seek":
            self.skipped += change * SEEK_SLIDE
            self._seek += change * SEEK_SLIDE
        elif self.level[what] is not None:
            low = 0.01 if what == "brightness" else 0.0  # never a black screen
            high = max(1.0, self.level[what])  # don't cut volume that was already boosted
            self.level[what] = min(max(self.level[what] + change, low), high)
            if what == "volume" and self.muted and change > 0:
                self.muted = False
                self._unmute()
        if not self.timer.isActive():
            self.timer.start()

    def skip(self, forward):
        self.skipped = self._seek = SEEK_TAP if forward else -SEEK_TAP
        self._flush()

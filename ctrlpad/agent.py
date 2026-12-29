# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs in the background as you: listens to the input service, shows the map, does the actions."""
import json
import os
import sys

from PyQt6.QtCore import QFileSystemWatcher, QLockFile, QRectF, QStandardPaths, Qt, QTimer
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import QApplication, QWidget

from . import config, mapview
from .pad import Pad, match

if config.WINDOWS:
    from .winput import Input
    from .winsystem import System
else:
    from PyQt6.QtNetwork import QLocalSocket

    from .system import System


class Map(QWidget):
    """The control pad on screen. Never takes focus or clicks."""

    WIDTH = 460

    def __init__(self, agent):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.BypassWindowManagerHint | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("CtrlPad")
        self.agent = agent

    def open(self):
        pad, screen = self.agent.pad, QApplication.primaryScreen().availableGeometry()
        height = round(self.WIDTH * min(max(pad.h / pad.w, 0.45), 0.8))
        self.setGeometry(screen.center().x() - self.WIDTH // 2, screen.bottom() - height - 48, self.WIDTH, height)
        self.show()

    def paintEvent(self, _):
        a = self.agent
        mapview.paint(QPainter(self), QRectF(self.rect()), a.cfg, mapview.accent(self),
                      a.pad, a.system.level, a.caption())


class Agent:
    def __init__(self, system=None, path=config.SOCKET):
        self.system, self.path = system or System(), path
        self.cfg = config.defaults()
        self.pad, self.holding, self.note, self.later = Pad(self.cfg), False, "", None
        self.map = Map(self)
        self.system.changed.connect(self.map.update)
        if config.WINDOWS:
            self.input = Input(self.receive)
            self.system.refresh()  # so that the log says from the start what works on this computer
        else:
            self.socket = QLocalSocket()
            self.socket.connected.connect(self.send_key)
            self.socket.readyRead.connect(self.read)
            self.retry = QTimer(interval=2000, timeout=self.connect)
            self.retry.start()
        folder = config.path().parent
        folder.mkdir(parents=True, exist_ok=True)
        # Saving replaces the file, which only the folder notices. Editing it by hand may not.
        self.watcher = QFileSystemWatcher([str(folder)])
        self.watcher.directoryChanged.connect(self.load)
        self.watcher.fileChanged.connect(self.load)
        self.send_key()  # the usual one, in case the settings can't be read
        self.load()
        if not config.WINDOWS:
            self.connect()

    def load(self):
        if config.path().exists():
            self.watcher.addPath(str(config.path()))
        try:
            cfg = config.load()
        except (OSError, ValueError) as error:
            print(f"ctrlpad: keeping the previous settings, can't read {config.path()}: {error}", file=sys.stderr)
            return
        self.cfg = cfg
        self.pad.cfg = cfg
        self.send_key()

    # Input: a service on Linux, part of this process on Windows

    def connect(self):
        if self.socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self.end()
            self.socket.connectToServer(self.path)

    def send_key(self):
        if config.WINDOWS:
            self.input.hold.key = self.cfg["key"]
        elif self.socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
            self.socket.write(json.dumps({"key": self.cfg["key"]}).encode() + b"\n")

    def read(self):
        while self.socket.canReadLine():
            self.receive(json.loads(bytes(self.socket.readLine())))

    def receive(self, message):
        kind, *args = message
        getattr(self, "on_" + kind)(*args)
        self.map.update()

    def on_start(self, w, h):
        self.pad = Pad(self.cfg, w, h)
        self.holding, self.note, self.later = True, "", None
        self.system.refresh()
        if self.cfg["map"]:
            self.map.open()

    def on_down(self, x, y):
        self.note, self.system.skipped = "", 0.0
        self.pad.down(x, y)

    def on_move(self, x, y):
        slid = self.pad.move(x, y)
        if slid:
            self.system.slide(self.cfg["edges"][slid[1]], slid[2])

    def on_up(self):
        kind, *args = self.pad.up() or ("nothing",)
        if kind == "tap" and self.cfg["edges"][args[0]] == "seek":
            self.system.skip(args[1])
            self.note = self.skip_text()
        elif kind == "button":
            self.act(self.cfg["buttons"][args[0]])
        elif kind == "shape":
            item = match(args[0], self.cfg["shapes"])
            if item:
                self.act(item)
            else:
                self.note = "No matching shape"

    def on_cancel(self):
        self.pad.clear()

    def on_end(self):
        self.on_up()  # letting go of the key finishes the touch, like lifting the finger
        self.end()
        if self.later:
            item, self.later = self.later, None
            QTimer.singleShot(200, lambda: self.system.run(item))  # once the map is off the screen

    def end(self):
        self.pad.clear()
        self.holding = False
        self.map.hide()

    # What the user sees

    def act(self, item):
        if item["do"] == "screenshot":
            self.later, self.note = item, "Let go to take the screenshot"
        else:
            self.note = item["name"] if self.system.run(item) else f"{item['name']}: not available"

    def skip_text(self):
        return f"{self.system.skipped:+.0f} s"

    def caption(self):
        do = self.cfg["edges"].get(self.pad.zone)
        if do == "seek":
            return self.skip_text() if self.pad.sliding else "Tap or slide"
        if do:
            value = self.system.level[do]
            return config.EDGE_ACTIONS[do][0] + ("" if value is None else f"  {value:.0%}")
        if self.pad.zone == "top":
            return "" if self.pad.button is None else self.cfg["buttons"][self.pad.button]["name"]
        return self.note or ("Draw a shape here" if self.cfg["shapes"] else "")


def main():
    # XWayland on purpose: Wayland has no way, on every desktop, to place a window or keep it on top.
    platform = [] if config.WINDOWS else ["-platform", "xcb" if os.environ.get("DISPLAY") else "offscreen"]
    app = QApplication([sys.argv[0], *platform])
    app.setQuitOnLastWindowClosed(False)
    mapview.use_fallback_icons()
    places = QStandardPaths.StandardLocation
    runtime = QStandardPaths.writableLocation(places.TempLocation if config.WINDOWS else places.RuntimeLocation)
    lock = QLockFile(os.path.join(runtime, "ctrlpad.lock"))
    if not lock.tryLock(0):
        sys.exit("ctrlpad is already running")
    agent = Agent()  # noqa: F841 - must stay alive
    sys.exit(app.exec())

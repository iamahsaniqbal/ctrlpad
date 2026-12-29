# SPDX-License-Identifier: GPL-3.0-or-later
"""Does things on the computer: volume, brightness, media, desktop actions, commands."""
import os
import shutil
from pathlib import Path

from PyQt6.QtCore import QMetaType, QProcess, QProcessEnvironment
from PyQt6.QtDBus import QDBus, QDBusArgument, QDBusConnection, QDBusMessage

from .levels import Levels

LOGIN = "org.freedesktop.login1"
MPRIS = "org.mpris.MediaPlayer2"
SINK = "@DEFAULT_AUDIO_SINK@"


def call(bus, service, path, interface, method, *args, wait=True):
    message = QDBusMessage.createMethodCall(service, path, interface, method)
    message.setArguments(list(args))
    if not wait:
        bus.call(message, QDBus.CallMode.NoBlock)
        return None
    reply = bus.call(message, QDBus.CallMode.Block, 300)  # a hung player must not freeze the pad
    ok = reply.type() == QDBusMessage.MessageType.ReplyMessage
    return reply.arguments() if ok else None


def find_backlight(root="/sys/class/backlight"):
    """The kernel says to prefer firmware over platform over raw."""
    found = {}
    for path in sorted(Path(root).glob("*")):
        try:
            found.setdefault((path / "type").read_text().strip(), path)
        except OSError:
            continue
    return next((found[t] for t in ("firmware", "platform", "raw") if t in found), None)


class System(Levels):
    def __init__(self):
        super().__init__()
        self.session, self.sys = QDBusConnection.sessionBus(), QDBusConnection.systemBus()
        self.backlight = find_backlight()
        # wpctl takes about 50 ms a call, so only the newest volume is sent
        self.wpctl = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("LC_ALL", "C")  # decimal points, not commas
        self.wpctl.setProcessEnvironment(env)
        self.wpctl.finished.connect(self._wpctl_done)

    # Levels

    def refresh(self):
        if self.backlight:
            now, top = (int((self.backlight / f).read_text()) for f in ("brightness", "max_brightness"))
            self.level["brightness"] = self._sent["brightness"] = now / top
        if self.wpctl.state() == QProcess.ProcessState.NotRunning:
            self.wpctl.start("wpctl", ["get-volume", SINK])

    def _wpctl_done(self):
        words = bytes(self.wpctl.readAllStandardOutput()).decode().split()  # Volume: 0.85 [MUTED]
        if words[:1] == ["Volume:"]:
            self.level["volume"], self.muted = float(words[1]), "[MUTED]" in words
            self._sent["volume"] = self.level["volume"]
            self.changed.emit()
        else:
            self.timer.start()

    def _unmute(self):
        self._start("wpctl", "set-mute", SINK, "0")

    def _flush(self):
        if abs(self._seek) >= 1:
            seconds, self._seek = self._seek, 0.0
            micro = QDBusArgument(int(seconds * 1e6), QMetaType.Type.LongLong.value)
            self._player("Seek", micro)
        level = self.level["brightness"]
        if level is not None and level != self._sent.get("brightness"):
            self._sent["brightness"] = level
            self._set_brightness(level)
        level = self.level["volume"]
        idle = self.wpctl.state() == QProcess.ProcessState.NotRunning
        if idle and level is not None and level != self._sent.get("volume"):
            self._sent["volume"] = level
            self.wpctl.start("wpctl", ["set-volume", SINK, f"{level:.3f}"])

    def _set_brightness(self, level):
        # logind lets the person at the screen do this without extra rights
        top = int((self.backlight / "max_brightness").read_text())
        value = QDBusArgument(max(1, round(level * top)), QMetaType.Type.UInt.value)
        call(self.sys, LOGIN, "/org/freedesktop/login1/session/auto", LOGIN + ".Session",
             "SetBrightness", "backlight", self.backlight.name, value, wait=False)

    # Actions

    def locked(self):
        reply = call(self.sys, LOGIN, "/org/freedesktop/login1/session/auto",
                     "org.freedesktop.DBus.Properties", "Get", LOGIN + ".Session", "LockedHint")
        return reply is None or bool(reply[0])  # if we can't tell, play safe

    def run(self, item):
        """Runs a button or shape. Returns False if it couldn't."""
        if self.locked():
            return False
        do = item["do"]
        if do == "command":
            return bool(item["command"]) and self._start("/bin/sh", "-c", item["command"])
        if do == "mute":
            self.muted = not self.muted
            return self._start("wpctl", "set-mute", SINK, "toggle")
        if do == "play_pause":
            return self._player("PlayPause")
        if do in ("next", "previous"):
            return self._player(do.capitalize())
        if do == "screenshot":
            return self._screenshot()
        name = {"show_desktop": "Show Desktop", "overview": "Overview"}[do]
        return call(self.session, "org.kde.kglobalaccel", "/component/kwin",
                    "org.kde.kglobalaccel.Component", "invokeShortcut", name) is not None

    def _screenshot(self):
        if shutil.which("spectacle"):
            return self._start("spectacle", "--region")
        return call(self.session, "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                    "org.freedesktop.portal.Screenshot", "Screenshot", "", {"interactive": True}) is not None

    def _start(self, program, *args):
        return QProcess.startDetached(program, list(args), os.path.expanduser("~"))[0]

    def _player(self, method, *args):
        """Sends to the player that is playing, or else the first one there is."""
        names = self.session.interface().registeredServiceNames().value() or []
        players = [n for n in names if n.startswith(MPRIS + ".") and not n.endswith(".playerctld")]
        for name in players:
            status = call(self.session, name, "/org/mpris/MediaPlayer2",
                          "org.freedesktop.DBus.Properties", "Get", MPRIS + ".Player", "PlaybackStatus")
            if status and status[0] == "Playing":
                players = [name]
                break
        if not players:
            return False
        call(self.session, players[0], "/org/mpris/MediaPlayer2", MPRIS + ".Player", method, *args, wait=False)
        return True

# SPDX-License-Identifier: GPL-3.0-or-later
"""Does things on Windows: volume, brightness, media, desktop actions, commands.

One thread of its own talks to sound devices, screens and players, because any of them can be
slow and the main thread is the one holding the mouse back.
"""
import ctypes
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from datetime import datetime, timezone
from functools import cache

from _ctypes import COMError
from PyQt6.QtCore import pyqtSignal

from .levels import Levels

MISSING = (OSError, COMError, LookupError)  # what Windows says when there is no such device
PLAYER = {"play_pause": "try_toggle_play_pause_async", "next": "try_skip_next_async",
          "previous": "try_skip_previous_async"}
# Opened by name, not by pressing their shortcuts: those would mix with the key that is held.
OPEN = {"screenshot": "ms-screenclip:", "show_desktop": "shell:::{3080F90D-D7AD-11D9-BD95-0000947B0257}",
        "overview": "shell:::{3080F90E-D7AD-11D9-BD95-0000947B0257}"}


def _use_com():
    sys.coinit_flags = 0  # multithreaded, in this thread; the main thread belongs to Qt
    import comtypes  # noqa: F401 - importing it starts COM


@cache
def _audio():
    """The two sound interfaces we use, from mmdeviceapi.h and endpointvolume.h."""
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    def skipped(count):  # methods we don't call still have a place in the table
        return [COMMETHOD([], HRESULT, "unused") for _ in range(count)]

    class Volume(IUnknown):
        _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
        _methods_ = [
            *skipped(4),
            COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], ctypes.c_float), (["in"], ctypes.c_void_p)),
            *skipped(1),
            COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], ctypes.POINTER(ctypes.c_float))),
            *skipped(4),
            COMMETHOD([], HRESULT, "SetMute", (["in"], wintypes.BOOL), (["in"], ctypes.c_void_p)),
            COMMETHOD([], HRESULT, "GetMute", (["out"], ctypes.POINTER(wintypes.BOOL))),
        ]

    class Device(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], ctypes.POINTER(GUID)), (["in"], wintypes.DWORD),
                               (["in"], ctypes.c_void_p), (["out"], ctypes.POINTER(ctypes.POINTER(Volume))))]

    class Devices(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [*skipped(1), COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], ctypes.c_int),
                                            (["in"], ctypes.c_int),
                                            (["out"], ctypes.POINTER(ctypes.POINTER(Device))))]

    return Devices, Volume


def find_speaker():
    from comtypes import CLSCTX_ALL, GUID, CoCreateInstance

    devices, volume = _audio()
    all_of_them = CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), devices, CLSCTX_ALL)
    return all_of_them.GetDefaultAudioEndpoint(0, 1).Activate(volume._iid_, CLSCTX_ALL, None)  # output, multimedia


def wmi(kind, namespace="wmi"):
    """Every object of this kind that Windows' own management service knows."""
    from comtypes.client import CoGetObject

    return list(CoGetObject(rf"winmgmts:root\{namespace}", dynamic=True).InstancesOf(kind))


def wmi_call(thing, method, **values):
    given = thing.Methods_(method).InParameters.SpawnInstance_()
    for name, value in values.items():
        given.Properties_(name).Value = value
    return thing.ExecMethod_(method, given)


def outside_env():
    """The environment without what was added for our own copy of Qt, which other programs would trip over."""
    ours = getattr(sys, "_MEIPASS", None)
    if not ours:
        return None
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    env = {name: value for name, value in os.environ.items() if ours not in value or name.upper() == "PATH"}
    env["PATH"] = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if ours not in p)
    return env


class System(Levels):
    _learned = pyqtSignal(str, object)
    _sent_all = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.player = True  # whether there is one to control: looked up at every hold
        self._speaker = self._players = None
        self._ahead = 0.0  # seconds to skip that the thread hasn't been given yet
        self._position, self._sought = 0.0, -60.0  # where our last skip went, and when
        self._sending, self._gone = False, set()
        self._learned.connect(self._learn)
        self._sent_all.connect(self._sent_everything)
        self._thread = ThreadPoolExecutor(1, "ctrlpad-actions", _use_com)

    def _later(self, job, *args):
        def safely():
            try:
                job(*args)
            except Exception as error:  # nobody else would ever see it
                print(f"{job.__name__}: {error!r}", flush=True)

        self._thread.submit(safely)

    # Levels

    def refresh(self):
        self._later(self._look)

    def _look(self):
        for what, find in (("volume", self._get_volume), ("player", self._session),
                           ("brightness", self._get_brightness)):
            try:
                found = find()
                self._gone.discard(what)
            except MISSING as error:
                found = None
                if what not in self._gone:  # said once, not at every hold
                    self._gone.add(what)
                    print(f"{what}: not available, {error!r}", flush=True)
            self._learned.emit(what, found)

    def _learn(self, what, value):
        if what == "player":
            self.player = value is not None
            return
        if what == "volume":
            value, self.muted = value or (None, False)
        if self.level[what] == self._sent.get(what):  # else a finger has moved it since
            self.level[what] = self._sent[what] = value
        self.changed.emit()

    def _flush(self):
        self._ahead, self._seek = self._ahead + self._seek, 0.0
        if self._sending:  # called again after that, with only the newest levels
            return
        jobs = []
        if abs(self._ahead) >= 1:
            jobs.append((self._skip_by, self._ahead))
            self._ahead = 0.0
        for what, send in (("volume", self._set_volume), ("brightness", self._set_brightness)):
            level = self.level[what]
            if level is not None and level != self._sent.get(what):
                self._sent[what] = level
                jobs.append((send, level))
        if jobs:
            self._sending = True
            for job in jobs:
                self._later(*job)
            self._later(self._sent_all.emit)

    def _sent_everything(self):
        self._sending = False
        self._flush()

    def _get_volume(self):
        self._speaker = None
        self._speaker = find_speaker()  # every time: headphones may have been plugged in
        return self._speaker.GetMasterVolumeLevelScalar(), bool(self._speaker.GetMute())

    def _set_volume(self, level):
        self._speaker.SetMasterVolumeLevelScalar(level, None)

    def _set_mute(self, on):
        self._speaker.SetMute(on, None)

    def _unmute(self):
        self._later(self._set_mute, False)

    def _get_brightness(self):
        return wmi("WmiMonitorBrightness")[0].Properties_("CurrentBrightness").Value / 100

    def _set_brightness(self, level):
        for screen in wmi("WmiMonitorBrightnessMethods"):
            wmi_call(screen, "WmiSetBrightness", Timeout=0, Brightness=max(1, round(level * 100)))

    # Media

    def _session(self):
        """The player Windows itself would send a media key to, or None."""
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Players

        self._players = self._players or Players.request_async().get()
        return self._players.get_current_session()

    def _press(self, do):
        session = self._session()
        if session:
            getattr(session, PLAYER[do])()

    def _skip_by(self, seconds):
        session = self._session()
        info = session and session.get_playback_info()
        if not info or not info.controls.is_playback_position_enabled:
            return
        line, now = session.get_timeline_properties(), time.monotonic()
        playing = info.playback_status == 4
        end = (line.max_seek_time or line.end_time).total_seconds()
        if now - self._sought < 2:  # the player hasn't said yet where our last skip took it
            self._position += now - self._sought if playing else 0
        else:
            self._position = line.position.total_seconds()
            since = (datetime.now(timezone.utc) - line.last_updated_time).total_seconds()
            if playing and self._position + since < end:  # players only say where they are now and then
                self._position += since
        self._position = max(self._position + seconds, 0.0)
        if end:
            self._position = min(self._position, end)
        self._sought = now
        session.try_change_playback_position_async(int(self._position * 10_000_000))  # in units of 100 ns

    # Actions

    def run(self, item):
        """Runs a button or shape. Returns False if it couldn't."""
        do = item["do"]
        if do == "command":
            return bool(item["command"]) and self._start(item["command"], shell=True)
        if do == "mute":
            if self.level["volume"] is None:
                return False
            self.muted = not self.muted
            self._later(self._set_mute, self.muted)
            return True
        if do in PLAYER:
            if self.player:
                self._later(self._press, do)
            return self.player
        return self._start(["explorer.exe", OPEN[do]])

    def _start(self, command, shell=False):
        try:
            subprocess.Popen(command, shell=shell, cwd=os.path.expanduser("~"), env=outside_env(),
                             creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as error:
            print(f"can't start it: {error}", flush=True)
            return False
        return True

# SPDX-License-Identifier: GPL-3.0-or-later
"""What only Windows does: the settings folder, icons, actions, and the app around them."""
import ctypes
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

if sys.platform != "win32":
    pytest.skip("only for Windows", allow_module_level=True)

from PyQt6.QtGui import QFont, QFontMetrics
from PyQt6.QtWidgets import QApplication

from ctrlpad import __version__, agent, config, mapview, settings, winput, winsystem


@pytest.fixture(scope="session")
def app():
    return QApplication([])


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    return tmp_path


def test_settings_live_in_appdata(folder):
    assert config.path() == folder / "ctrlpad" / "config.json"


def test_menu_key_is_not_offered():
    assert "KEY_COMPOSE" not in config.KEYS and "KEY_RIGHTCTRL" in config.KEYS


def test_every_action_is_offered():
    assert set(settings.action_choices()) == set(config.ACTIONS)
    assert "show_desktop" in [b["do"] for b in config.defaults()["buttons"]]


def test_saving_while_the_file_is_being_read():
    cfg = config.defaults()
    config.save(cfg)
    reading = threading.Event()

    def read():
        with open(config.path()):
            reading.set()
            time.sleep(0.1)

    reader = threading.Thread(target=read)
    reader.start()
    reading.wait()
    config.save(cfg | {"map": False})
    reader.join()
    assert config.load()["map"] is False


def test_a_file_saved_by_notepad_loads():
    config.path().parent.mkdir()
    config.path().write_text('{"map": false}', encoding="utf-8-sig")
    assert config.load()["map"] is False


def test_every_icon_has_a_glyph(app):
    names = {icon for _, icon in [*config.ACTIONS.values(), *config.EDGE_ACTIONS.values()] if icon}
    for name in names | {"list-add", "list-remove", "media-seek-backward"}:
        image = mapview.icon(name, 20, 1.0).toImage()
        assert any(image.pixelColor(x, y).alpha() for x in range(20) for y in range(20)), name


@pytest.mark.skipif(hasattr(ctypes.WinDLL("ntdll"), "wine_get_version"), reason="Wine has no icon font")
@pytest.mark.parametrize("family", ["Segoe Fluent Icons", "Segoe MDL2 Assets"])
def test_the_icon_fonts_have_every_glyph(app, family):
    font = QFontMetrics(QFont(family))
    assert [name for name, char in mapview.GLYPHS.items() if not font.inFont(char)] == []


class Player:
    """A media player that is slow to say where it is, like real ones."""

    def __init__(self, at=60, end=600, playing=False, told=0, can_seek=True):
        self.sent, self.at, self.end, self.told = [], at, end, told
        self.info = SimpleNamespace(playback_status=4 if playing else 5,
                                    controls=SimpleNamespace(is_playback_position_enabled=can_seek))

    def get_playback_info(self):
        return self.info

    def get_timeline_properties(self):
        return SimpleNamespace(position=timedelta(seconds=self.at), end_time=timedelta(seconds=self.end),
                               max_seek_time=timedelta(0),
                               last_updated_time=datetime.now(timezone.utc) - timedelta(seconds=self.told))

    def try_change_playback_position_async(self, position):
        self.sent.append(round(position / 1e7))

    def try_toggle_play_pause_async(self):
        self.sent.append("play_pause")


class Computer(winsystem.System):
    """System with nothing real behind it. `done` is everything it would have done."""

    def __init__(self, player=None, volume=(0.5, False), brightness=0.5):
        self.done, self.media, self.start, self.slow = [], player, (volume, brightness), threading.Event()
        self.slow.set()
        super().__init__()
        self.refresh()
        self.settle()

    def settle(self):
        """Until everything asked for has been done and heard back."""
        for _ in range(4):
            self._thread.submit(int).result(5)
            QApplication.processEvents()

    def _session(self):
        self.slow.wait(5)
        return self.media

    def _get_volume(self):
        if self.start[0] is None:
            raise OSError("no speaker")
        return self.start[0]

    def _get_brightness(self):
        if self.start[1] is None:
            raise LookupError("no screen")
        return self.start[1]

    def _set_volume(self, level):
        self.done.append(("volume", round(level, 2)))

    def _set_mute(self, on):
        self.done.append(("mute", on))

    def _start(self, command, shell=False):
        self.done.append(command)


def test_brightness_never_goes_black(app, monkeypatch):
    pc, sent = Computer(), []
    monkeypatch.setattr(winsystem, "wmi", lambda kind: ["screen"])
    monkeypatch.setattr(winsystem, "wmi_call", lambda thing, method, **values: sent.append(values["Brightness"]))
    pc.slide("brightness", -5)
    pc._flush()
    pc.settle()
    assert sent == [1]


def test_only_the_newest_volume_is_sent(app):
    pc = Computer(Player())
    pc.slow.clear()
    pc.refresh()  # keeps the thread busy, like a slow device
    for _ in range(10):
        pc.slide("volume", 0.03)
        pc._flush()
    pc.slow.set()
    pc.settle()
    assert pc.done == [("volume", 0.53), ("volume", 0.8)]


def test_turning_the_volume_up_unmutes(app):
    pc = Computer(volume=(0.5, True))
    pc.slide("volume", 0.1)
    pc.settle()
    assert pc.done == [("mute", False)] and not pc.muted


def test_skipping_twice_counts_from_the_last_skip(app):
    pc = Computer(Player(at=60))
    pc.skip(True)
    pc.skip(True)
    pc.settle()
    assert pc.media.sent == [70, 80]


def test_skipping_uses_where_the_player_is_by_now(app):
    pc = Computer(Player(at=60, playing=True, told=30))
    pc.skip(False)
    pc.settle()
    assert pc.media.sent == [80]


@pytest.mark.parametrize("player,where", [(Player(at=595), 600), (Player(at=60, playing=True, told=1e9), 70)])
def test_skipping_stays_inside_the_track(app, player, where):
    pc = Computer(player)
    pc.skip(True)
    pc.settle()
    assert player.sent == [where]


def test_a_player_that_cannot_skip_is_left_alone(app):
    pc = Computer(Player(can_seek=False))
    pc.skip(True)
    pc.settle()
    assert pc.media.sent == []


def test_nothing_there_says_so(app):
    pc = Computer(None, None, None)
    assert pc.level == {"volume": None, "brightness": None}
    assert not pc.run({"do": "play_pause"}) and not pc.run({"do": "mute"}) and not pc.run({"do": "command", "command": ""})
    pc.slide("volume", 0.5)
    pc.slide("brightness", 0.5)
    pc._flush()
    pc.settle()
    assert pc.done == []


def test_a_stuck_player_does_not_hold_up_the_pad(app):
    pc = Computer(Player())
    pc.slow.clear()
    began = time.monotonic()
    pc.refresh()
    assert pc.run({"do": "play_pause"})
    pc.skip(True)
    assert time.monotonic() - began < 0.1
    pc.slow.set()
    pc.settle()
    assert pc.media.sent == ["play_pause", 70]


def test_a_finger_wins_over_a_late_answer(app):
    pc = Computer()
    pc.refresh()
    pc.slide("volume", 0.2)
    pc.settle()
    assert pc.level["volume"] == pytest.approx(0.7)


@pytest.mark.parametrize("do", ["screenshot", "show_desktop", "overview"])
def test_desktop_actions_press_no_keys(app, do):
    pc = Computer()
    assert pc.run({"do": do})
    pc.settle()
    (program, what), = pc.done
    assert what == winsystem.OPEN[do] and os.path.isabs(program) and os.path.exists(program)


def test_commands_do_not_see_our_copy_of_qt(tmp_path, monkeypatch):
    ours = str(tmp_path / "app")
    monkeypatch.setattr(sys, "_MEIPASS", ours, raising=False)
    monkeypatch.setenv("QT_PLUGIN_PATH", ours + "\\plugins")
    monkeypatch.setenv("PATH", ours + "\\Qt6;C:\\Windows")
    env = winsystem.outside_env()
    assert "QT_PLUGIN_PATH" not in env and env["PATH"] == "C:\\Windows"


def test_a_command_runs_in_the_home_folder(app, tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    winsystem.System._start(Computer(), "cd > where.txt", shell=True)
    end = time.monotonic() + 10
    while time.monotonic() < end and not (tmp_path / "where.txt").exists():
        time.sleep(0.05)
    time.sleep(0.2)
    assert (tmp_path / "where.txt").read_text().strip().lower() == str(tmp_path).lower()


def test_windows_answers_a_question_about_itself(app):
    """The way brightness is read, on something every computer has."""
    system = winsystem.System()
    asked = system._thread.submit(
        lambda: winsystem.wmi("Win32_OperatingSystem", "cimv2")[0].Properties_("Caption").Value)
    assert "Windows" in asked.result(30)


started = []  # Windows keeps calling each one's hidden window, so none may be thrown away


@pytest.fixture
def running(app):
    started.append(agent.Agent(system=Computer(Player())))
    return started[-1]


def test_the_map_shows_while_the_key_is_held(running):
    running.receive(["start", 100.0, 60.0])
    assert running.map.isVisible()
    running.receive(["down", 0.6, 0.1])
    running.receive(["up"])
    running.receive(["end"])
    running.system.settle()
    assert not running.map.isVisible() and running.system.media.sent == ["play_pause"]


def test_a_new_key_is_used_straight_away(running):
    assert running.input.hold.key == "KEY_RIGHTCTRL"
    config.save(running.cfg | {"key": "KEY_LEFTALT"})
    end = time.monotonic() + 5
    while time.monotonic() < end and running.input.hold.key != "KEY_LEFTALT":
        QApplication.processEvents()
        time.sleep(0.01)
    assert running.input.hold.key == "KEY_LEFTALT"


def test_starting_with_a_broken_settings_file(app, folder, capsys):
    config.path().parent.mkdir(parents=True, exist_ok=True)
    config.path().write_text("{ broken")
    started.append(agent.Agent(system=Computer()))
    assert started[-1].input.hold.key == "KEY_RIGHTCTRL"
    assert "can't read" in capsys.readouterr().err


def test_the_log_says_once_what_has_worked(running, capsys):
    for _ in range(2):
        running.input._send(["start", 100.0, 60.0])
        running.input._send(["end"])
    assert capsys.readouterr().out.count("key: first hold") == 1


def test_a_crash_at_the_start_is_in_the_log(tmp_path):
    start = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging", "windows", "run.py")
    script = ("import runpy, sys; sys.stdout = sys.stderr = None; sys.argv = ['ctrlpad', 'agent']\n"
              "sys.modules['ctrlpad.agent'] = None  # so that importing it fails\n"
              f"try: runpy.run_path({start!r})\n"
              "except ImportError: pass  # as in the packaged app, where nobody else writes it down")
    subprocess.run([sys.executable, "-c", script], env=os.environ | {"LOCALAPPDATA": str(tmp_path)}, timeout=30)
    log = (tmp_path / "ctrlpad" / "log.txt").read_text()
    assert __version__ in log and "agent" in log and "ModuleNotFoundError" in log


@pytest.mark.parametrize("found,runs,says", [
    (True, True, "Ready."), (True, False, "CtrlPad isn't running"), (False, True, "No Precision Touchpad found")])
def test_settings_say_whether_it_can_work(app, monkeypatch, found, runs, says):
    monkeypatch.setattr(winput, "touchpad_found", lambda: found)
    monkeypatch.setattr(winput, "running", lambda: runs)
    assert settings.Settings(config.defaults()).status().startswith(says)


def test_settings_can_tell_that_it_runs(running):
    assert winput.running()

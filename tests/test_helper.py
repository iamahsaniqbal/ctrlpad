"""Drives the real input service with a fake keyboard, touchpad, clock and app."""
import json
import os
import socket
from types import SimpleNamespace as NS

import pytest
from evdev import ecodes as e

from padlayer import helper

CTRL, C = e.KEY_RIGHTCTRL, e.KEY_C


class Device:
    def __init__(self, name, keys, props=()):
        self.name, self.keys, self.props = name, keys, props
        self.r, self.w = os.pipe()
        os.set_blocking(self.r, False)
        self.queue, self.held, self.abs = [], set(), {e.ABS_X: 0, e.ABS_Y: 0}
        self.grabbed = self.gone = False

    def fileno(self):
        return self.r

    def capabilities(self):
        return {e.EV_KEY: self.keys}

    def input_props(self):
        return list(self.props)

    def absinfo(self, code):
        self._check()
        return NS(value=self.abs[code], min=0, max={e.ABS_X: 1000, e.ABS_Y: 500}[code], resolution=10)

    def active_keys(self):
        self._check()
        return list(self.held)

    def _check(self):
        if self.gone:
            raise OSError(19, "No such device")

    def read(self):
        self._check()
        if not self.queue:
            raise BlockingIOError
        os.read(self.r, 4096)
        events, self.queue = self.queue, []
        return iter(events)

    def push(self, *events):
        for kind, code, value in events:
            if kind == e.EV_KEY:
                (self.held.add if value else self.held.discard)(code)
            elif kind == e.EV_ABS:
                self.abs[code] = value
            self.queue.append(NS(type=kind, code=code, value=value))
        os.write(self.w, b"x")

    def grab(self):
        self._check()
        assert not self.grabbed and e.BTN_TOUCH not in self.held, "taken with a finger on it"
        self.grabbed = True

    def ungrab(self):
        self._check()
        assert self.grabbed and e.BTN_TOUCH not in self.held, "given back with a finger on it"
        self.grabbed = False

    def close(self):
        self.grabbed = False


SYN = (e.EV_SYN, e.SYN_REPORT, 0)


class Rig:
    def __init__(self, tmp_path):
        self.now, self.uid = 100.0, os.getuid()
        self.kbd = Device("Keyboard", [CTRL, C])
        self.pad = Device("Touchpad", [e.BTN_TOUCH, e.BTN_TOOL_FINGER], [e.INPUT_PROP_POINTER])
        self.new = [((1, 1), self.kbd), ((2, 2), self.pad)]
        self.path = str(tmp_path / "input.sock")
        server = socket.socket(socket.AF_UNIX)
        server.bind(self.path)
        server.listen()
        self.h = helper.Helper(server, find=self.find, user=lambda: self.uid, clock=lambda: self.now)
        self.app = self.connect({"key": "KEY_RIGHTCTRL"})

    def find(self):
        found, self.new = self.new, []
        return found

    def connect(self, hello):
        app = socket.socket(socket.AF_UNIX)
        app.connect(self.path)
        app.setblocking(False)
        app.send(json.dumps(hello).encode() + b"\n")
        self.run()
        return app

    def run(self, seconds=0.0):
        self.now += seconds
        for _ in range(4):
            self.h.step(0)

    def key(self, code, value):
        self.kbd.push((e.EV_KEY, code, value), SYN)
        self.run()

    def touch(self, x, y):
        self.pad.push((e.EV_ABS, e.ABS_X, x), (e.EV_ABS, e.ABS_Y, y), (e.EV_KEY, e.BTN_TOUCH, 1), SYN)
        self.run()

    def lift(self):
        self.pad.push((e.EV_KEY, e.BTN_TOUCH, 0), SYN)
        self.run()

    def got(self, app=None):
        try:
            return [json.loads(line) for line in (app or self.app).recv(65536).splitlines()]
        except BlockingIOError:
            return []


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def hold(rig):
    rig.key(CTRL, 1)
    rig.run(0.2)


def test_hold_touch_release(rig):
    hold(rig)
    assert rig.pad.grabbed
    rig.touch(500, 250)
    rig.touch(600, 250)
    rig.lift()
    rig.key(CTRL, 0)
    assert rig.got() == [["start", 100.0, 50.0], ["down", 0.5, 0.5], ["move", 0.6, 0.5], ["up"], ["end"]]
    assert not rig.pad.grabbed


def test_normal_shortcut_never_takes_the_touchpad(rig):
    rig.key(CTRL, 1)
    rig.key(C, 1)
    rig.run(1)
    assert rig.got() == [] and not rig.pad.grabbed  # the app doesn't even learn it happened


def test_slow_shortcut_gives_the_touchpad_back(rig):
    hold(rig)
    rig.key(C, 1)
    assert rig.got() == [["start", 100.0, 50.0], ["cancel"], ["end"]]
    assert not rig.pad.grabbed


def test_other_keys_are_never_sent(rig):
    for _ in range(3):
        rig.key(C, 1)
        rig.key(C, 0)
    assert rig.got() == []


def test_waits_for_a_resting_finger_before_taking_the_touchpad(rig):
    rig.touch(100, 100)
    hold(rig)
    assert not rig.pad.grabbed and rig.got() == []
    rig.lift()
    assert rig.pad.grabbed and rig.got() == [["start", 100.0, 50.0]]


def test_waits_for_the_lift_before_giving_it_back(rig):
    hold(rig)
    rig.touch(100, 100)
    rig.key(CTRL, 0)
    assert rig.pad.grabbed and rig.got()[-1] == ["end"]
    rig.lift()
    assert not rig.pad.grabbed and rig.got() == []


def test_second_finger_does_not_make_the_position_jump(rig):
    hold(rig)
    rig.touch(100, 100)
    rig.pad.push((e.EV_KEY, e.BTN_TOOL_DOUBLETAP, 1), SYN)
    rig.run()
    rig.pad.push((e.EV_KEY, e.BTN_TOOL_DOUBLETAP, 0), (e.EV_ABS, e.ABS_X, 900), SYN)
    rig.run()
    rig.touch(950, 100)
    assert rig.got()[-1] == ["cancel"]
    rig.lift()
    rig.touch(200, 100)
    assert rig.got() == [["down", 0.2, 0.2]]


def test_lost_key_up_does_not_lock_the_touchpad(rig):
    hold(rig)
    rig.kbd.held.clear()
    rig.run(1)
    assert not rig.pad.grabbed


def test_app_dying_gives_the_touchpad_back(rig):
    hold(rig)
    rig.app.close()
    rig.run()
    assert not rig.pad.grabbed and rig.h.state == "idle"


def test_app_dying_while_the_finger_moves(rig):
    hold(rig)
    rig.app.close()
    rig.touch(300, 300)
    rig.lift()
    assert not rig.pad.grabbed and rig.h.state == "idle"


def test_keyboard_unplugged_while_held(rig):
    hold(rig)
    rig.kbd.gone = True
    os.write(rig.kbd.w, b"x")
    rig.run()
    assert not rig.pad.grabbed and rig.h.keyboards == {}


def test_touchpad_unplugged_and_plugged_back_in(rig):
    hold(rig)
    rig.pad.gone = True
    os.write(rig.pad.w, b"x")
    rig.run()
    assert rig.got()[-1] == ["end"] and rig.h.pad is None
    rig.key(CTRL, 0)
    fresh = Device("Touchpad 2", rig.pad.keys, rig.pad.props)
    rig.new = [((3, 3), fresh)]
    rig.run(helper.SCAN)
    hold(rig)
    assert fresh.grabbed


def test_other_users_cannot_connect(rig):
    rig.uid = 4242
    with pytest.raises(ConnectionResetError):
        rig.connect({"key": "KEY_RIGHTCTRL"}).recv(100)
    assert len(rig.h.clients) == 1


def test_only_the_person_at_the_screen_gets_events(rig):
    rig.uid = 4242
    hold(rig)
    assert rig.got() == [] and not rig.pad.grabbed


@pytest.mark.parametrize("hello", [{"key": "KEY_A"}, {"key": None}, {}, [], "x" * 400])
def test_apps_cannot_watch_other_keys(rig, hello):
    app = rig.connect(hello)
    hold(rig)
    assert app.recv(100) == b"" and not rig.pad.grabbed


def test_touchscreens_and_tablets_are_not_touchpads():
    keys = [e.BTN_TOUCH, e.BTN_TOOL_FINGER]
    assert helper.is_touchpad(Device("pad", keys, [e.INPUT_PROP_POINTER]))
    assert not helper.is_touchpad(Device("screen", keys, [e.INPUT_PROP_DIRECT]))
    assert not helper.is_touchpad(Device("tablet", keys + [e.BTN_TOOL_PEN], [e.INPUT_PROP_POINTER]))


def test_finds_devices_it_may_only_read(rig, tmp_path, monkeypatch):
    """The service has read-only access; evdev.list_devices() skips devices like that."""
    node = tmp_path / "event0"
    node.touch(0o444)
    monkeypatch.setattr(helper, "DEVICES", str(tmp_path / "event*"))
    monkeypatch.setattr(helper.evdev, "InputDevice", lambda path: path)
    assert [dev for _, dev in rig.h._find()] == [str(node)]

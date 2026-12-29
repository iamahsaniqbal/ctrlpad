# SPDX-License-Identifier: GPL-3.0-or-later
"""The rules for holding the key and following a finger on Windows. No real keyboard, touchpad or mouse."""
import base64
import ctypes
import os
import struct
import sys
import zlib

import pytest

from ctrlpad import winput
from ctrlpad.winput import Contact, Frames

START, CANCEL, UP, END = ["start", 100.0, 60.0], ["cancel"], ["up"], ["end"]


class Computer(winput.Hold):
    """A Hold with a clock we can turn, and a key we can hold."""

    def __init__(self):
        self.now, self.key_is_down, self.sent = 100.0, False, []
        super().__init__(self.sent.append, lambda: self.key_is_down, lambda: self.now)
        self.key, self.size = "KEY_RIGHTCTRL", (100.0, 60.0)

    def press(self, name="KEY_RIGHTCTRL"):
        self.key_is_down = self.key_is_down or name == self.key
        self.on_key(name, True)

    def let_go(self, name="KEY_RIGHTCTRL"):
        self.key_is_down = self.key_is_down and name != self.key
        self.on_key(name, False)

    def wait(self, seconds):
        end = self.now + seconds
        while self.now < end - 1e-9:
            self.now = min(self.now + 0.02, end)
            self.tick()

    def touch(self, *fingers):
        self.on_frame([Contact(*f) if len(f) == 5 else Contact(*f, True, True) for f in fingers])

    def new(self):
        """What was sent since the last time we asked."""
        sent = self.sent[:]
        self.sent.clear()
        return sent


@pytest.fixture
def pc():
    return Computer()


@pytest.fixture
def held(pc):
    pc.press()
    pc.wait(0.16)
    assert pc.new() == [START]
    return pc


def test_starts_after_a_short_hold(pc):
    pc.press()
    pc.wait(0.14)
    assert pc.new() == [] and not pc.swallow("move")
    pc.wait(0.02)
    assert pc.new() == [START] and pc.swallow("move")


def test_a_shortcut_does_nothing(pc):
    pc.press()
    pc.press(None)
    pc.wait(1)
    assert pc.new() == [] and not pc.busy


def test_another_key_during_the_hold_cancels(held):
    held.press(None)
    assert held.new() == [CANCEL, END]


def test_a_key_coming_up_changes_nothing(held):
    held.let_go(None)
    assert held.new() == [] and held.state == "active"


def test_altgr_counts_as_right_alt(pc):
    pc.key = "KEY_RIGHTALT"
    pc.press("KEY_RIGHTALT")
    pc.press("KEY_LEFTCTRL")
    pc.wait(0.2)
    pc.press("KEY_LEFTCTRL")
    assert pc.new() == [START]


def test_one_finger(held):
    held.touch((7, 0.1, 0.2))
    held.touch((7, 0.3, 0.2))
    held.touch((7, 0.3, 0.2, False, True))
    assert held.new() == [["down", 0.1, 0.2], ["move", 0.3, 0.2], UP]
    held.let_go()
    assert held.new() == [END]


def test_a_second_finger_is_ignored(held):
    held.touch((1, 0.1, 0.1))
    held.touch((1, 0.1, 0.1), (2, 0.9, 0.9))
    held.touch((1, 0.2, 0.1))
    assert held.new() == [["down", 0.1, 0.1], ["move", 0.1, 0.1], ["move", 0.2, 0.1]]


def test_the_followed_finger_lifting_first_cancels(held):
    held.touch((1, 0.1, 0.1), (2, 0.9, 0.9))
    held.touch((1, 0.1, 0.1, False, True), (2, 0.9, 0.9))
    held.touch((2, 0.8, 0.9))
    assert held.new() == [["down", 0.1, 0.1], CANCEL]
    held.touch()
    held.touch((3, 0.5, 0.5))
    assert held.new() == [["down", 0.5, 0.5]]


@pytest.mark.parametrize("touching", [True, False])
def test_a_palm_presses_nothing(held, touching):
    held.touch((1, 0.1, 0.1))
    held.touch((1, 0.1, 0.1, touching, False))
    assert held.new() == [["down", 0.1, 0.1], CANCEL]


def test_a_resting_palm_does_not_get_in_the_way(held):
    palm = (9, 0.9, 0.9, True, False)
    held.touch(palm, (1, 0.1, 0.1))
    held.touch(palm, (1, 0.1, 0.1, False, True))
    assert held.new() == [["down", 0.1, 0.1], UP]


def test_waits_for_a_finger_that_was_already_there(pc):
    pc.touch((1, 0.5, 0.5))
    pc.press()
    for _ in range(50):
        pc.wait(0.02)
        pc.touch((1, 0.5, 0.5))
    assert pc.new() == [] and not pc.swallow("move")
    pc.touch((1, 0.5, 0.5, False, True))
    assert pc.new() == [START]


def test_a_lift_we_never_heard_of_does_not_block_the_next_hold(pc):
    pc.touch((1, 0.5, 0.5))  # then the screen is locked, and the finger lifts there
    pc.now += 5
    pc.press()
    pc.wait(0.2)
    assert pc.new() == [START]


def test_nothing_without_a_touchpad(pc):
    pc.size = None
    pc.press()
    pc.wait(1)
    assert pc.new() == [] and not pc.busy


def test_unplugging_the_touchpad_ends_it(held):
    held.touch((1, 0.5, 0.5))
    held.new()
    held.lose_pad()
    assert held.new() == [CANCEL, END]
    held.wait(1)
    assert not held.busy


def test_a_missed_key_up_ends_it(held):
    held.key_is_down = False  # an admin window or the lock screen got the key-up instead
    held.wait(0.02)
    assert held.new() == [END] and not held.swallow("move")
    held.wait(2)
    held.press()
    held.wait(0.2)
    assert held.new() == [START]


def test_a_repeating_key_does_not_start_again(held):
    held.press(None)
    held.new()
    for _ in range(20):
        held.press()
        held.wait(0.5)
    assert held.new() == []


def test_holding_again_straight_away(held):
    held.let_go()
    held.press()
    held.wait(0.2)
    assert held.new() == [END, START]


def test_a_click_that_began_before_the_hold_can_end(held):
    assert not held.swallow("up", "left")


def test_a_click_during_the_hold_never_shows(held):
    assert held.swallow("down", "left") and held.swallow("wheel")
    assert held.swallow("up", "left") and not held.swallow("up", "left")


def test_a_late_tap_after_letting_go_never_shows(held):
    held.touch((1, 0.5, 0.5))
    held.let_go()
    assert not held.swallow("move") and held.swallow("down", "left")
    held.touch((1, 0.5, 0.5, False, True))
    held.wait(0.48)
    assert held.swallow("up", "left") and held.swallow("down", "left")


def test_a_finger_left_on_the_touchpad_does_not_block_the_mouse(held):
    held.touch((1, 0.5, 0.5))
    held.let_go()
    held.wait(0.52)
    assert not held.swallow("down", "left") and not held.swallow("wheel") and not held.busy


def test_a_moment_in_several_reports():
    frames, (a, b, c) = Frames(), (Contact(i, 0, 0, True, True) for i in range(3))
    assert [frames.add(3, [a]), frames.add(0, [b]), frames.add(0, [c])] == [None, None, [a, b, c]]
    assert frames.add(1, [a, b, c]) == [a]  # the other slots hold old data
    assert frames.add(0, [a]) == []


# A touchpad with two fingers a report, 105 by 60 mm, the way a Precision Touchpad describes itself.

FINGER = """05 0D 09 22 A1 02  09 47 09 42 15 00 25 01 75 01 95 02 81 02  95 06 81 03  09 51 25 0F 75 08 95 01 81 02
            05 01 09 30 26 FF 0F 35 00 46 1A 04 55 0E 65 11 75 10 81 02  09 31 26 FF 07 46 58 02 81 02  C0"""
DESCRIPTION = "05 0D 09 05 A1 01 85 04" + FINGER * 2 + "05 0D 09 54 25 7F 75 08 95 01 81 02 C0"
# The same after Windows has parsed it, which is what an app gets. Wine makes it here, see the first test below.
PARSED = zlib.decompress(base64.b85decode(
    "c-ozmL2kn!5Jd+t0Vl<2w_Q~^L3@R&QX_TKR$cS}+4K}SdisGGf)vX({$B=zz)y_7IR2eJpFZBcEd|O7@Q_CJbF>D1rxayt%xUz2"
    "4s=KJdWDw?99qkHhedJ!v^uS5L-8>cXP`Fe8BRQpPiOJzJcc=b!MDHQD@T|2{m5Dc&OKU#Hm<Y{oM%{MQZ=$J40`N{9?%aJ$1=w?"
    "a9-e2eYkL3?tk@_BYAV2gIK*ad9(1CDh{pX)Op*$Qyj^g<Gcx{HE(W)BYE?jx1Kqzd2{4$@>c&J$wALK*fntKy!mR!RNi*X2@RY&"
    "Z#_Jdw^X;lb<1;h5$6XMZDG-Qq;C1H)#c_ml)E?2%2@IEAMG|4Mg"))


class COLLECTION(ctypes.Structure):
    _fields_ = [("page", ctypes.c_ushort), ("usage", ctypes.c_ushort), ("number", ctypes.c_ubyte),
                ("reserved", ctypes.c_ubyte * 15), ("input", ctypes.c_ushort), ("output", ctypes.c_ushort),
                ("feature", ctypes.c_ushort), ("length", ctypes.c_ushort), ("parsed", ctypes.c_void_p)]


class DEVICE(ctypes.Structure):
    _fields_ = [("collections", ctypes.POINTER(COLLECTION)), ("count", ctypes.c_ulong), ("rest", ctypes.c_ubyte * 256)]


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="uses the parser in Windows")


@windows_only
def test_the_parsed_description_is_up_to_date():
    if not hasattr(ctypes.WinDLL("ntdll"), "wine_get_version"):
        pytest.skip("Windows keeps this half of its parser to itself")
    parser = ctypes.WinDLL(os.path.join(os.environ["SystemRoot"], "system32", "drivers", "hidparse.sys"))
    raw, device = bytes.fromhex(DESCRIPTION), DEVICE()
    assert parser.HidP_GetCollectionDescription(raw, len(raw), 1, ctypes.byref(device)) == winput.HIDP_OK
    found = device.collections[0]
    assert (found.page, found.usage, found.input) == (0x0D, 0x05, 14)
    assert ctypes.string_at(found.parsed, found.length) == PARSED


@windows_only
def test_reports_of_a_touchpad():
    pad = winput.Touchpad(ctypes.create_string_buffer(PARSED, len(PARSED)))
    assert pad.size == pytest.approx((105.0, 60.0)) and len(pad.fingers) == 2 and pad.spots_palms

    def report(count, *fingers):
        return struct.pack("<B" + "BBHH" * 2 + "B", 4, *(v for f in fingers for v in f), count)

    assert pad.read(report(1, (3, 5, 4095, 0), (0, 0, 0, 0))) == [Contact(5, 1.0, 0.0, True, True)]
    assert pad.read(report(2, (2, 5, 0, 2047), (0, 6, 0, 0))) == [
        Contact(5, 0.0, 1.0, True, False), Contact(6, 0.0, 0.0, False, False)]
    assert pad.read(report(3, (3, 1, 0, 0), (3, 2, 0, 0))) is None
    assert [c.id for c in pad.read(report(0, (3, 3, 0, 0), (0, 0, 0, 0)))] == [1, 2, 3]
    assert pad.read(b"\x09" + report(1, (3, 1, 0, 0), (0, 0, 0, 0))[1:]) is None  # some other kind of report

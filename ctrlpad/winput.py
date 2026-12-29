# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows: notices the held key, reads the touchpad, and holds the mouse back meanwhile.

The counterpart of helper.py, sending the same messages. It runs inside the app instead of in a
service of its own: on Windows any program running as you can see the keyboard, so a separate
service would protect nothing. It never sends, stores or logs any other key.
"""
import ctypes
import sys
import time
from ctypes import wintypes
from typing import NamedTuple

from .config import HOLD

SETTLE = 0.5  # seconds after the hold in which Windows may still turn a short touch into a click
REPEAT = 1.1  # a held key repeats faster than this, so a slower second press is a new one
STALE = 0.5  # a finger on the touchpad is reported all the time, so after this silence it has gone
WINDOW = "ctrlpad-input"  # the title of a window nobody sees, by which the settings know that this runs


class Contact(NamedTuple):
    id: int
    x: float  # 0..1, from the left
    y: float  # 0..1, from the top
    touching: bool
    sure: bool  # False for a palm


class Frames:
    """Some touchpads send one moment in several reports: the first says how many fingers, the rest say 0."""

    def __init__(self):
        self.missing, self.contacts = 0, []

    def add(self, count, contacts):
        """Every contact of this moment, or None while some are still to come."""
        if count or not self.missing:
            self.missing, self.contacts = count, []
        new = contacts[:self.missing]
        self.contacts += new
        self.missing -= len(new)
        return None if self.missing else self.contacts


class Hold:
    """The rules, with no Windows calls in them.

    idle -> armed (key down, waiting HOLD) -> waiting (for a finger to lift) -> active -> idle

    Windows always sees the touchpad too. What it makes of it, a moving pointer or a click, is
    what `swallow` holds back.
    """

    def __init__(self, send, held, clock=time.monotonic):
        self.send, self.held, self.clock = send, held, clock
        self.key = self.size = None  # which key to watch; the touchpad's size in mm, None without one
        self.state, self.deadline, self.last_down = "idle", 0.0, None
        self.touching, self.finger, self.ignore = False, None, False
        self.seen = 0.0  # when the touchpad last said anything
        self.settled = 0.0  # when clicks are safe again after a hold
        self.pressed = set()  # buttons that Windows doesn't know are down

    @property
    def settling(self):
        return self.clock() < self.settled

    @property
    def holding_back(self):
        return self.state == "active" or self.settling

    @property
    def busy(self):
        return self.state != "idle" or self.settling

    def on_key(self, name, down):
        """`name` is None for every key that can't be chosen."""
        if name != self.key:
            both = name == "KEY_LEFTCTRL" and self.key == "KEY_RIGHTALT"  # AltGr can send the two together
            if down and not both:  # part of a normal shortcut
                self.release(cancel=True)
        elif not down:
            self.last_down = None
            self.release()
        else:
            now, before = self.clock(), self.last_down
            self.last_down = now
            if self.state == "idle" and self.size and (before is None or now - before > REPEAT):
                self.state, self.deadline = "armed", now + HOLD

    def tick(self):
        if self.state != "idle" and not self.held():
            self.release()  # the key-up never reached us
        if self.state == "armed" and self.clock() >= self.deadline:
            self.state = "waiting"
        # A finger can lift without us hearing of it, on the lock screen for one.
        if self.state == "waiting" and (not self.touching or self.clock() - self.seen > STALE):
            self.begin()

    def begin(self):
        self.state, self.finger, self.ignore = "active", None, False
        self.pressed.clear()
        self.send(["start", *(round(mm, 1) for mm in self.size)])

    def release(self, cancel=False):
        """The key is up, or something else means we should stop."""
        active, self.state = self.state == "active", "idle"
        if active:
            self.settled = self.clock() + SETTLE
            if cancel:
                self.send(["cancel"])
            self.send(["end"])

    def lose_pad(self):
        self.size, self.touching = None, False
        self.release(cancel=True)

    def on_frame(self, contacts):
        """Follows one finger. `contacts` is everything on the touchpad right now."""
        fingers = {c.id: c for c in contacts if c.touching and c.sure}
        self.touching, self.seen = bool(fingers), self.clock()
        if self.state == "waiting" and not fingers:
            self.begin()
        elif self.state == "active":
            self._follow(fingers, contacts)

    def _follow(self, fingers, contacts):
        if self.finger in fingers:
            self.send(["move", *self._at(fingers[self.finger])])
        elif self.finger is not None:
            palm = any(c.id == self.finger and not c.sure for c in contacts)
            # If another finger is still there, this wasn't a clean touch: wait for a fresh start.
            self.finger, self.ignore = None, bool(fingers)
            self.send(["cancel"] if palm or fingers else ["up"])
        elif not fingers:
            self.ignore = False
        elif not self.ignore:
            first = next(iter(fingers.values()))
            self.finger = first.id
            self.send(["down", *self._at(first)])

    @staticmethod
    def _at(contact):
        return [round(min(max(v, 0), 1), 4) for v in (contact.x, contact.y)]

    def swallow(self, event, button=None):
        """Whether to keep a mouse event from the desktop. `event` is move, wheel, down or up."""
        if event == "up":  # the desktop must hear about every button it saw go down
            mine = button in self.pressed
            self.pressed.discard(button)
            return mine
        hide = self.state == "active" if event == "move" else self.holding_back
        if hide and event == "down":
            self.pressed.add(button)
        return hide


# From here on: Windows. Names and numbers are from winuser.h, hidpi.h and hidusage.h.

if sys.platform == "win32":
    from PyQt6.QtCore import QTimer

    user32, hid = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("hid")

LRESULT = ctypes.c_ssize_t
PROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
WNDPROC = PROC(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
HOOKPROC = PROC(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

WM_INPUT_DEVICE_CHANGE, WM_INPUT = 0x00FE, 0x00FF
RIM_TYPEKEYBOARD, RIM_TYPEHID = 1, 2
RID_INPUT, RIDI_DEVICEINFO, RIDI_PREPARSEDDATA = 0x10000003, 0x2000000B, 0x20000005
RIDEV_INPUTSINK, RIDEV_DEVNOTIFY = 0x100, 0x2000
RI_KEY_BREAK, RI_KEY_E0 = 1, 2
HIDP_OK, HIDP_INPUT = 0x00110000, 0
DESKTOP, DIGITIZER = 0x01, 0x0D  # HID usage pages
X, Y, TOUCHPAD, FINGER, TIP, CONFIDENCE, CONTACT_ID, CONTACT_COUNT = 0x30, 0x31, 0x05, 0x22, 0x42, 0x47, 0x51, 0x54

NO_KEY = 0xE8  # means nothing to anyone: pressing it stops Alt from opening the window's menu
KEYS = {  # (virtual key, extended)
    (0x11, False): "KEY_LEFTCTRL", (0x11, True): "KEY_RIGHTCTRL",
    (0x12, False): "KEY_LEFTALT", (0x12, True): "KEY_RIGHTALT",
}
KEY_CODES = {"KEY_LEFTCTRL": 0xA2, "KEY_RIGHTCTRL": 0xA3, "KEY_LEFTALT": 0xA4, "KEY_RIGHTALT": 0xA5}
MOUSE = {
    0x0200: ("move", None), 0x020A: ("wheel", None), 0x020E: ("wheel", None),
    0x0201: ("down", "left"), 0x0202: ("up", "left"), 0x0204: ("down", "right"), 0x0205: ("up", "right"),
    0x0207: ("down", "middle"), 0x0208: ("up", "middle"), 0x020B: ("down", "side"), 0x020C: ("up", "side"),
}


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("page", wintypes.USHORT), ("usage", wintypes.USHORT), ("flags", wintypes.DWORD),
                ("target", wintypes.HWND)]


class RAWINPUTDEVICELIST(ctypes.Structure):
    _fields_ = [("handle", wintypes.HANDLE), ("type", wintypes.DWORD)]


class DEVICEINFO(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("type", wintypes.DWORD), ("vendor", wintypes.DWORD),
                ("product", wintypes.DWORD), ("version", wintypes.DWORD), ("page", wintypes.USHORT),
                ("usage", wintypes.USHORT), ("unused", wintypes.DWORD * 2)]


class HEADER(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("size", wintypes.DWORD), ("device", wintypes.HANDLE),
                ("wparam", wintypes.WPARAM)]


class KEYBOARD(ctypes.Structure):
    _fields_ = [("code", wintypes.USHORT), ("flags", wintypes.USHORT), ("reserved", wintypes.USHORT),
                ("key", wintypes.USHORT), ("message", wintypes.UINT), ("extra", wintypes.ULONG)]


class REPORTS(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("count", wintypes.DWORD)]  # the reports themselves follow


class CAPS(ctypes.Structure):
    """HIDP_VALUE_CAPS. HIDP_BUTTON_CAPS has the same size and is only counted, never read."""

    _fields_ = [("page", wintypes.USHORT), ("report", ctypes.c_ubyte), ("alias", ctypes.c_ubyte),
                ("bits", wintypes.USHORT), ("link", wintypes.USHORT), ("link_usage", wintypes.USHORT),
                ("link_page", wintypes.USHORT), ("flags", ctypes.c_ubyte * 6), ("bit_size", wintypes.USHORT),
                ("report_count", wintypes.USHORT), ("reserved", wintypes.USHORT * 5), ("exponent", wintypes.ULONG),
                ("unit", wintypes.ULONG), ("low", wintypes.LONG), ("high", wintypes.LONG),
                ("physical_low", wintypes.LONG), ("physical_high", wintypes.LONG), ("usage", wintypes.USHORT),
                ("rest", wintypes.USHORT * 7)]

    def millimetres(self):
        """The length of this axis, or None if the touchpad doesn't say."""
        unit = {0x11: 10.0, 0x13: 25.4}.get(self.unit)  # cm, inch
        if unit is None:
            return None
        length = (self.physical_high - self.physical_low) * unit * 10.0 ** (((self.exponent & 15) ^ 8) - 8)
        return length if 10 < length < 500 else None


class MOUSEEVENT(ctypes.Structure):
    _fields_ = [("at", wintypes.POINT), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class Touchpad:
    """Takes a Precision Touchpad's reports apart, using the description it gives of itself."""

    def __init__(self, parsed):
        self.parsed, self.frames = parsed, Frames()
        caps, count = (CAPS * 256)(), wintypes.USHORT(256)
        if hid.HidP_GetValueCaps(HIDP_INPUT, caps, ctypes.byref(count), parsed) != HIDP_OK:
            raise ValueError("can't read the touchpad's description")
        axes = {(c.link, c.usage): c for c in caps[:count.value] if c.page == DESKTOP and c.link_usage == FINGER}
        self.fingers = sorted(link for link, usage in axes if usage == X and (link, Y) in axes)
        if not self.fingers:
            raise ValueError("the touchpad reports no finger positions")
        self.x, self.y = axes[self.fingers[0], X], axes[self.fingers[0], Y]
        width = self.x.millimetres() or 100.0
        self.size = width, self.y.millimetres() or width * (self.y.high - self.y.low) / (self.x.high - self.x.low)
        count = wintypes.USHORT(256)
        self.spots_palms = hid.HidP_GetSpecificButtonCaps(
            HIDP_INPUT, DIGITIZER, 0, CONFIDENCE, caps, ctypes.byref(count), parsed) == HIDP_OK

    def _value(self, report, page, link, usage):
        value = wintypes.ULONG()
        ok = hid.HidP_GetUsageValue(HIDP_INPUT, page, link, usage, ctypes.byref(value), self.parsed,
                                    report, len(report)) == HIDP_OK
        return value.value if ok else None

    def _contact(self, report, link):
        on, count = (wintypes.USHORT * 32)(), wintypes.ULONG(32)
        ok = hid.HidP_GetUsages(HIDP_INPUT, DIGITIZER, link, on, ctypes.byref(count), self.parsed,
                                report, len(report)) == HIDP_OK
        on = on[:count.value] if ok else []
        x, y = (self._value(report, DESKTOP, link, usage) or 0 for usage in (X, Y))
        return Contact(self._value(report, DIGITIZER, link, CONTACT_ID),
                       (x - self.x.low) / (self.x.high - self.x.low), (y - self.y.low) / (self.y.high - self.y.low),
                       TIP in on, CONFIDENCE in on or not self.spots_palms)

    def read(self, report):
        """Every contact on the touchpad, or None if this report is only a part."""
        count = self._value(report, DIGITIZER, 0, CONTACT_COUNT)
        if count is None:  # not about fingers
            return None
        return self.frames.add(count, [self._contact(report, link) for link in self.fingers])


def _check(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    return ok


def _touchpads():
    """Handles of the Precision Touchpads there are."""
    size, count = ctypes.sizeof(RAWINPUTDEVICELIST), wintypes.UINT()
    user32.GetRawInputDeviceList(None, ctypes.byref(count), size)
    count.value += 8  # in case some are plugged in right now
    devices = (RAWINPUTDEVICELIST * count.value)()
    found = user32.GetRawInputDeviceList(devices, ctypes.byref(count), size)
    for device in devices[:max(found, 0)]:
        info = DEVICEINFO(size=ctypes.sizeof(DEVICEINFO))
        length = wintypes.UINT(info.size)
        if device.type == RIM_TYPEHID and user32.GetRawInputDeviceInfoW(
                device.handle, RIDI_DEVICEINFO, ctypes.byref(info), ctypes.byref(length)) > 0:
            if (info.page, info.usage) == (DIGITIZER, TOUCHPAD):
                yield device.handle


def touchpad_found():
    return any(True for _ in _touchpads())


def running():
    """Whether some CtrlPad is listening right now."""
    return bool(user32.FindWindowExW(-3, None, "STATIC", WINDOW))


def _open(handle):
    length = wintypes.UINT()
    user32.GetRawInputDeviceInfoW(handle, RIDI_PREPARSEDDATA, None, ctypes.byref(length))
    parsed = ctypes.create_string_buffer(max(length.value, 1))
    if user32.GetRawInputDeviceInfoW(handle, RIDI_PREPARSEDDATA, parsed, ctypes.byref(length)) <= 0:
        raise ValueError("the touchpad doesn't describe itself")
    return Touchpad(parsed)


class Input:
    """Connects the rules to Windows. Needs a running Qt event loop, and calls `receive` from it.

    Must stay alive as long as that loop: Windows calls it directly.
    """

    def __init__(self, receive):
        self.receive, self.pad, self.handle, self.hook = receive, None, None, None
        self.hold = Hold(self._send, self._held)
        self.timer = QTimer(interval=20, timeout=self._tick)
        self.buffer, self.said = ctypes.create_string_buffer(8192), set()
        self.window_proc, self.mouse_proc = WNDPROC(self._on_message), HOOKPROC(self._on_mouse)  # kept alive here
        # A window that is never shown: Windows needs one to send the input to.
        self.window = _check(user32.CreateWindowExW(0, "STATIC", WINDOW, 0, 0, 0, 0, 0, -3, None, None, None))
        user32.SetWindowLongPtrW(self.window, -4, ctypes.cast(self.window_proc, ctypes.c_void_p).value)
        flags = RIDEV_INPUTSINK | RIDEV_DEVNOTIFY
        wanted = (RAWINPUTDEVICE * 2)((DESKTOP, 6, flags, self.window), (DIGITIZER, TOUCHPAD, flags, self.window))
        _check(user32.RegisterRawInputDevices(wanted, 2, ctypes.sizeof(RAWINPUTDEVICE)))
        self.find_pad()

    def find_pad(self):
        """shortcut: one touchpad, the first found; add a chooser if people plug in a second"""
        handles = list(_touchpads())
        if self.pad and self.handle not in handles:
            self.pad = self.handle = None
            self.hold.lose_pad()
            print("touchpad: unplugged", flush=True)
        for handle in handles if not self.pad else ():
            try:
                self.pad, self.handle = _open(handle), handle
            except ValueError as error:
                print(f"touchpad: skipped one, {error}", flush=True)
                continue
            self.hold.size = self.pad.size
            print("touchpad: {:.0f} x {:.0f} mm, ".format(*self.pad.size)
                  + f"{len(self.pad.fingers)} fingers a report, spots palms: {self.pad.spots_palms}", flush=True)
            return
        if not self.pad:
            print("touchpad: none yet", flush=True)

    def _once(self, text):
        """What has worked at least once is what we need to know when someone says that nothing happens."""
        if text not in self.said:
            self.said.add(text)
            print(text, flush=True)

    def _held(self):
        return bool(user32.GetAsyncKeyState(KEY_CODES[self.hold.key]) & 0x8000)

    def _send(self, message):
        if message[0] == "start":
            self._once("key: first hold")
            if "ALT" in self.hold.key:
                user32.keybd_event(NO_KEY, 0, 0, 0)
                user32.keybd_event(NO_KEY, 0, 2, 0)
        self.receive(message)

    def _tick(self):
        self.hold.tick()
        self._update()

    def _update(self):
        """The mouse hook is only there while it's needed. If CtrlPad dies, Windows removes it."""
        if self.hold.holding_back and not self.hook:
            self.hook = user32.SetWindowsHookExW(14, self.mouse_proc, None, 0)
            if not self.hook:
                print(f"can't hold the mouse back: {ctypes.WinError(ctypes.get_last_error())}", flush=True)
        elif self.hook and not self.hold.holding_back:
            if not user32.UnhookWindowsHookEx(self.hook):
                print("the mouse hook was gone already", flush=True)
            self.hook = None
        if self.hold.busy != self.timer.isActive():
            self.timer.start() if self.hold.busy else self.timer.stop()

    def _on_mouse(self, code, message, data):
        if code == 0 and message in MOUSE:
            event, button = MOUSE[message]
            if button == "side":
                button = ctypes.cast(data, ctypes.POINTER(MOUSEEVENT))[0].data >> 16
            if self.hold.swallow(event, button):
                return 1
        return user32.CallNextHookEx(None, code, message, data)

    def _on_message(self, window, message, wparam, lparam):
        if message == WM_INPUT:
            self._on_input(lparam)
        elif message == WM_INPUT_DEVICE_CHANGE:
            self.find_pad()
            self._update()
        return user32.DefWindowProcW(window, message, wparam, lparam)

    def _on_input(self, handle):
        size = wintypes.UINT(len(self.buffer))
        got = user32.GetRawInputData(handle, RID_INPUT, self.buffer, ctypes.byref(size), ctypes.sizeof(HEADER))
        if got <= 0:
            self._once(f"input: can't read it, {ctypes.WinError(ctypes.get_last_error())}")
            return
        header, body = HEADER.from_buffer(self.buffer), ctypes.sizeof(HEADER)
        if header.type == RIM_TYPEKEYBOARD:
            key = KEYBOARD.from_buffer(self.buffer, body)
            if key.key not in (0xFF, NO_KEY):  # 0xFF is part of a longer code, not a key
                self.hold.on_key(KEYS.get((key.key, bool(key.flags & RI_KEY_E0))), not key.flags & RI_KEY_BREAK)
                if self.hold.state == "armed":
                    self._once("key: first press")
        elif header.type == RIM_TYPEHID and self.pad and header.device == self.handle:
            self._once("touchpad: first report")
            reports = REPORTS.from_buffer(self.buffer, body)
            start = body + ctypes.sizeof(REPORTS)
            for i in range(start, start + reports.size * reports.count, reports.size):
                contacts = self.pad.read(self.buffer[i:i + reports.size])
                if contacts is not None:
                    self.hold.on_frame(contacts)
            if self.hold.touching:
                self._once("touchpad: first finger")
        self._update()


if sys.platform == "win32":
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       *[ctypes.c_int] * 4, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE,
                                       wintypes.LPVOID]
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    user32.SetWindowLongPtrW.restype = ctypes.c_void_p
    user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowExW.restype = wintypes.HWND
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID,
                                       ctypes.POINTER(wintypes.UINT), wintypes.UINT]
    user32.GetRawInputDeviceInfoW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID,
                                              ctypes.POINTER(wintypes.UINT)]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, wintypes.DWORD, ctypes.c_size_t]
    for _function in (hid.HidP_GetValueCaps, hid.HidP_GetSpecificButtonCaps, hid.HidP_GetUsageValue,
                      hid.HidP_GetUsages):
        _function.restype = wintypes.ULONG

# SPDX-License-Identifier: GPL-3.0-or-later
"""The input service: the only part of PadLayer that can see the keyboard.

It watches for one modifier key. While that key is held it takes the touchpad away from the
desktop and sends finger positions to the app of whoever is logged in at the screen.
It never sends, stores or logs any other key.
"""
import ctypes
import glob
import json
import os
import selectors
import socket
import struct
import time

import evdev
from evdev import ecodes as e

from .config import KEYS, SOCKET

DEVICES = "/dev/input/event*"
SYSTEMD = ctypes.CDLL("libsystemd.so.0")
HOLD = 0.15  # seconds the key must be held alone, so normal shortcuts don't trigger the pad
SCAN = 5.0  # shortcut: polls for new devices, use udev events if the wakeups ever matter
KEY_CODES = {name: e.ecodes[name] for name in KEYS}
MANY = {e.BTN_TOOL_DOUBLETAP, e.BTN_TOOL_TRIPLETAP, e.BTN_TOOL_QUADTAP, e.BTN_TOOL_QUINTTAP}


def active_user():
    """uid of the person at the screen, or None."""
    uid = ctypes.c_uint32()
    ok = SYSTEMD.sd_seat_get_active(b"seat0", None, ctypes.byref(uid))
    return uid.value if ok >= 0 else None


def is_touchpad(dev):
    keys = dev.capabilities().get(e.EV_KEY, [])
    props = dev.input_props()
    return (
        e.BTN_TOUCH in keys
        and e.BTN_TOOL_FINGER in keys
        and e.BTN_TOOL_PEN not in keys
        and e.INPUT_PROP_POINTER in props
        and e.INPUT_PROP_DIRECT not in props
    )


def is_keyboard(dev):
    return bool(set(KEY_CODES.values()) & set(dev.capabilities().get(e.EV_KEY, [])))


class Touchpad:
    """Follows one finger using the kernel's single-touch events, which every touchpad has."""

    def __init__(self, dev):
        self.dev = dev
        self.ax, self.ay = dev.absinfo(e.ABS_X), dev.absinfo(e.ABS_Y)
        across, along = self.ax.max - self.ax.min, self.ay.max - self.ay.min
        self.w = across / self.ax.resolution if self.ax.resolution else 100.0
        self.h = along / self.ay.resolution if self.ay.resolution else self.w * along / across
        self.reset()

    def reset(self):
        """Forget queued events and read where things stand right now."""
        try:
            for _ in self.dev.read():
                pass
        except BlockingIOError:
            pass
        self._read_state()
        self.down = self.ignore = False

    def _read_state(self):
        self.x, self.y = self.dev.absinfo(e.ABS_X).value, self.dev.absinfo(e.ABS_Y).value
        keys = set(self.dev.active_keys())
        self.touch, self.many = e.BTN_TOUCH in keys, keys & MANY

    def _at(self, kind):
        fx = (self.x - self.ax.min) / (self.ax.max - self.ax.min)
        fy = (self.y - self.ay.min) / (self.ay.max - self.ay.min)
        return [kind, round(min(max(fx, 0), 1), 4), round(min(max(fy, 0), 1), 4)]

    def read(self):
        out, had_many = [], bool(self.many)
        for ev in self.dev.read():
            if ev.type == e.EV_ABS and ev.code == e.ABS_X:
                self.x = ev.value
            elif ev.type == e.EV_ABS and ev.code == e.ABS_Y:
                self.y = ev.value
            elif ev.type == e.EV_KEY and ev.code == e.BTN_TOUCH:
                self.touch = bool(ev.value)
            elif ev.type == e.EV_KEY and ev.code in MANY:
                self.many = self.many | {ev.code} if ev.value else self.many - {ev.code}
            elif ev.type == e.EV_SYN and ev.code == e.SYN_DROPPED:
                self._read_state()
            elif ev.type == e.EV_SYN and ev.code == e.SYN_REPORT:
                if not self.touch:
                    if self.down:
                        out.append(["up"])
                    self.down = self.ignore = False
                elif had_many and not self.many:
                    # The position may now belong to a different finger: wait for a clean start.
                    if self.down:
                        out.append(["cancel"])
                    self.down, self.ignore = False, True
                elif not self.ignore:
                    out.append(self._at("move" if self.down else "down"))
                    self.down = True
                had_many = bool(self.many)
        return out


class Client:
    def __init__(self, sock):
        self.sock, self.key, self.buffer = sock, None, b""


class Helper:
    # idle -> armed (key down, waiting HOLD) -> waiting (for a finger to lift) -> active
    #      -> draining (key up, waiting for the finger to lift) -> idle
    # The touchpad is only taken or given back with no finger on it. Otherwise the desktop
    # misses the lift and believes a finger is still there.

    def __init__(self, server, find=None, user=active_user, clock=time.monotonic):
        self.find, self.user, self.clock = find or self._find, user, clock
        self.sel = selectors.DefaultSelector()
        self.state, self.deadline, self.next_scan = "idle", 0.0, 0.0
        self.known, self.keyboards, self.pad = set(), {}, None
        self.clients, self.client, self.keyboard, self.code = {}, None, None, None
        self.server = server
        self.sel.register(server, selectors.EVENT_READ, self.on_connect)

    def step(self, longest=SCAN):
        wait = self.next_scan - self.clock()
        if self.state == "armed":
            wait = min(wait, self.deadline - self.clock())
        elif self.state in ("waiting", "active"):
            wait = min(wait, 1.0)
        for item, _ in self.sel.select(max(0, min(wait, longest))):
            if item in self.sel.get_map().values():  # an earlier callback may have dropped it
                item.data(item.fileobj)
        if self.clock() >= self.next_scan:
            self.scan()
        if self.state in ("waiting", "active") and self.code not in self._held_keys():
            self.release()  # the key-up never reached us
        if self.state == "armed" and self.clock() >= self.deadline:
            self.take()

    # Devices

    def _find(self):
        # Not evdev.list_devices(): it skips devices we can't write to, and we only get to read.
        for path in sorted(glob.glob(DEVICES)):
            try:
                ident = path, os.stat(path).st_ino
                if ident not in self.known:
                    yield ident, evdev.InputDevice(path)
            except OSError:
                continue

    def scan(self):
        self.next_scan = self.clock() + SCAN
        for ident, dev in self.find():
            self.known.add(ident)
            # shortcut: one touchpad, the first found; add a chooser if people plug in a second
            if self.pad is None and is_touchpad(dev):
                self.pad = Touchpad(dev)
                self.note_touchpad(dev.name)
            elif is_keyboard(dev):
                self.keyboards[ident] = dev
                self.sel.register(dev, selectors.EVENT_READ, self.on_key)
            else:
                dev.close()

    def note_touchpad(self, name):
        """Lets the settings window say which touchpad is in use."""
        with open(os.path.join(os.path.dirname(self.server.getsockname()), "touchpad"), "w") as f:
            f.write(name)
        print(f"touchpad: {name or 'none yet'}", flush=True)

    def _held_keys(self):
        try:
            return self.keyboard.active_keys()
        except OSError:
            return []

    # Keyboard

    def on_key(self, dev):
        try:
            events = list(dev.read())
        except BlockingIOError:
            return
        except OSError:  # unplugged
            self.sel.unregister(dev)
            self.keyboards = {i: d for i, d in self.keyboards.items() if d is not dev}
            if dev is self.keyboard:
                self.release()
            return
        for ev in events:
            if ev.type != e.EV_KEY or ev.code >= e.BTN_MISC or ev.value == 2:
                continue
            if self.state == "idle":
                if ev.value == 1 and ev.code in KEY_CODES.values():
                    self.arm(dev, ev.code)
            elif self.state != "draining":
                if ev.value == 1:  # part of a normal shortcut
                    if self.state == "active":  # otherwise the app was never told, and shouldn't be
                        self.send(["cancel"])
                    self.release()
                elif ev.code == self.code and dev is self.keyboard:
                    self.release()

    def arm(self, dev, code):
        client = self.clients.get(self.user())
        if client and client.key == code and self.pad:
            self.client, self.keyboard, self.code = client, dev, code
            self.state, self.deadline = "armed", self.clock() + HOLD

    # Touchpad

    def take(self):
        try:
            self.pad.reset()
            self.sel.register(self.pad.dev, selectors.EVENT_READ, self.on_touch)
            self.state = "waiting"
            if not self.pad.touch:
                self.grab()
        except OSError:
            self.lose_pad()

    def grab(self):
        self.pad.dev.grab()
        self.pad.reset()
        if self.pad.touch:  # a finger landed just before we took it: wait for the next lift
            self.pad.dev.ungrab()
            return
        self.state = "active"
        self.send(["start", round(self.pad.w, 1), round(self.pad.h, 1)])

    def release(self):
        """The key is up, or something else means we should stop."""
        if self.state == "active":
            self.state = "draining"  # before sending: a failed send comes back here
            self.send(["end"])
            if self.state == "draining":
                self.give_back()
        elif self.state == "waiting":
            self.sel.unregister(self.pad.dev)
            self.state = "idle"
        elif self.state == "armed":
            self.state = "idle"

    def give_back(self):
        """Does nothing while a finger is down; called again on the next touchpad event."""
        try:
            # Ask the device: a touch may have landed that we haven't read yet.
            if e.BTN_TOUCH not in self.pad.dev.active_keys():
                self.sel.unregister(self.pad.dev)
                self.state = "idle"
                self.pad.dev.ungrab()
        except OSError:
            self.lose_pad()

    def on_touch(self, _):
        try:
            messages = self.pad.read()
            if self.state == "waiting" and not self.pad.touch:
                self.grab()
                return
        except BlockingIOError:
            return
        except OSError:
            self.lose_pad()
            return
        if self.state == "active":
            for message in messages:
                self.send(message)
        if self.state == "draining":
            self.give_back()

    def lose_pad(self):
        """Unplugged or broken. Closing it also gives it back to the desktop."""
        if self.pad.dev in self.sel.get_map():
            self.sel.unregister(self.pad.dev)
        self.known = set(self.keyboards)  # look at everything else again, there may be a second one
        self.pad.dev.close()
        self.pad, self.state = None, "idle"
        self.send(["cancel"])
        self.send(["end"])
        self.note_touchpad("")

    # Apps

    def on_connect(self, server):
        sock, _ = server.accept()
        uid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        if uid != self.user():  # their app keeps trying, and gets in when they're at the screen
            sock.close()
            return
        if uid in self.clients:
            self.drop(self.clients[uid])
        sock.setblocking(False)
        client = self.clients[uid] = Client(sock)
        client.uid = uid
        self.sel.register(sock, selectors.EVENT_READ, lambda _: self.on_client(client))

    def on_client(self, client):
        """An app can only say which of the allowed modifier keys to watch."""
        try:
            data = client.sock.recv(256)
            client.buffer += data
            if not data or len(client.buffer) > 256:
                raise ValueError
            *lines, client.buffer = client.buffer.split(b"\n")
            for line in lines:
                client.key = KEY_CODES[json.loads(line)["key"]]
        except (OSError, ValueError, KeyError, TypeError):
            self.drop(client)

    def drop(self, client):
        if self.clients.get(client.uid) is not client:
            return
        del self.clients[client.uid]
        self.sel.unregister(client.sock)
        client.sock.close()
        if client is self.client:
            self.client = None
            self.release()

    def send(self, message):
        if self.client:
            try:
                self.client.sock.sendall(json.dumps(message).encode() + b"\n")
            except OSError:  # gone, or too slow to keep up
                self.drop(self.client)


def main():
    if os.path.exists(SOCKET):
        os.unlink(SOCKET)
    server = socket.socket(socket.AF_UNIX)
    server.bind(SOCKET)
    os.chmod(SOCKET, 0o666)  # anyone may connect; only the person at the screen gets in
    server.listen()
    helper = Helper(server)
    helper.note_touchpad("")
    while True:
        helper.step()

# SPDX-License-Identifier: GPL-3.0-or-later
"""The background app in a nested KDE desktop, with stand-ins for everything that would touch the real one.

    tests/nested.sh python3 rust/tests/desktop.py rust/target/debug/ctrlpad

Needs kwin_wayland, Xwayland, Xvfb, xrandr, xwininfo and python3-gi. Takes about 20 seconds.
"""
import json
import math
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from gi.repository import Gio, GLib

LOGIN = """<node><interface name="org.freedesktop.login1.Session">
<method name="SetBrightness"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="u" direction="in"/></method>
<property name="LockedHint" type="b" access="read"/></interface></node>"""
PLAYER = """<node><interface name="org.mpris.MediaPlayer2.Player">
<method name="PlayPause"/><method name="Next"/><method name="Previous"/><method name="Seek"><arg type="x" direction="in"/></method>
<property name="PlaybackStatus" type="s" access="read"/></interface></node>"""
PORTAL = """<node><interface name="org.freedesktop.portal.Settings">
<method name="ReadOne"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method></interface>
<interface name="org.freedesktop.portal.Screenshot"><method name="Screenshot">
<arg type="s" direction="in"/><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method></interface></node>"""

LOOK = {"accent-color": GLib.Variant("(ddd)", (1.0, 0.0, 0.5)), "font-name": GLib.Variant("s", "Noto Sans 10"),
        "text-scaling-factor": GLib.Variant("d", 1.0)}
calls = []  # what the app asked for
locked = False
stuck = False  # nobody answers
failed = 0


def stand_in(bus, name, path, xml, read=None):
    """Answers on the bus and writes down every call."""
    def called(_bus, _sender, _path, _interface, method, body, invocation):
        calls.append((name.split(".")[-1], method, *body.unpack()))
        if stuck:
            return
        answer = {"ReadOne": ("(v)", (LOOK.get(calls[-1][-1], GLib.Variant("b", False)),)), "Screenshot": ("(o)", ("/x",))}.get(method)
        invocation.return_value(GLib.Variant(*answer) if answer else None)

    for interface in Gio.DBusNodeInfo.new_for_xml(xml).interfaces:
        bus.register_object(path, interface, called, (lambda *_: read()) if read else None, None)
    Gio.bus_own_name_on_connection(bus, name, Gio.BusNameOwnerFlags.NONE, None, None)


def check(what, right):
    global failed
    end = time.monotonic() + 3
    while not (good := right()) and time.monotonic() < end:
        time.sleep(0.05)
    failed += not good
    print("ok:" if good else "FAILED:", what, "" if good else f"\n    calls: {calls}", flush=True)


def connect(address):
    flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
    return Gio.DBusConnection.new_for_address_sync(address, flags, None, None)


def outside():
    """Starts the second bus and the nested desktop, which runs the rest."""
    folder = Path(tempfile.mkdtemp(dir=os.environ["XDG_RUNTIME_DIR"]))
    tools = folder / "bin"
    tools.mkdir()
    for name, does in {"wpctl": '[ "$1" = get-volume ] && echo "Volume: 0.50"', "spectacle": ":"}.items():
        (tools / name).write_text(f'#!/bin/sh\necho "{name} $@" >> {folder}/ran\n{does}\n')
        (tools / name).chmod(0o755)
    for name in ("sh", "touch", "fc-match"):
        (tools / name).symlink_to(f"/usr/bin/{name}")
    login = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address"], stdout=subprocess.PIPE, text=True)
    env = os.environ | {"LOGIN_BUS": login.stdout.readline().strip(), "FOLDER": str(folder), "XDG_CONFIG_HOME": str(folder)}
    inside = f"{sys.executable} {os.path.abspath(__file__)} {os.path.abspath(sys.argv[1])} inside"
    # Without privileges KWin doesn't make itself real-time, for which some systems kill it when the computer is busy.
    kwin = ["setpriv", "--no-new-privs", "kwin_wayland", "--virtual", "--xwayland", "--no-lockscreen", "--width", "1280", "--height", "800",
            "--exit-with-session", inside]
    subprocess.run(kwin, env=env, stderr=subprocess.DEVNULL, timeout=60)
    login.terminate()
    sys.exit(None if (folder / "passed").exists() else "FAILED")


def inside():
    global locked, stuck
    folder = Path(os.environ["FOLDER"])
    session, system = connect(os.environ["DBUS_SESSION_BUS_ADDRESS"]), connect(os.environ["LOGIN_BUS"])
    playing = {"quiet": "Paused", "loud": "Playing", "playerctld": "Playing"}
    stand_in(system, "org.freedesktop.login1", "/org/freedesktop/login1/session/auto", LOGIN, lambda: GLib.Variant("b", locked))
    stand_in(session, "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", PORTAL)
    for name in playing:  # each player has its own connection, or they would all share one object
        bus = connect(os.environ["DBUS_SESSION_BUS_ADDRESS"])
        stand_in(bus, "org.mpris.MediaPlayer2." + name, "/org/mpris/MediaPlayer2", PLAYER, lambda name=name: GLib.Variant("s", playing[name]))
    threading.Thread(target=GLib.MainLoop().run, daemon=True).start()

    names = ["play_pause", "next", "previous", "mute", "show_desktop", "command"]
    buttons = [{"name": do, "do": do, "command": f"touch {folder}/pressed"} for do in names]
    tick = [[0, 0.5], [0.35, 1], [1, 0]]
    circle = [[0.5 + math.sin(i / 2) / 2, 0.5 - math.cos(i / 2) / 2] for i in range(13)]
    (folder / "ctrlpad").mkdir()
    settings = folder / "ctrlpad/config.json"
    settings.write_text(json.dumps({"buttons": buttons}))

    server = socket.socket(socket.AF_UNIX)
    server.bind(str(folder / "sock"))
    server.listen()
    env = os.environ | {"PATH": str(folder / "bin"), "CTRLPAD_SOCKET": str(folder / "sock"),
                        "DBUS_SYSTEM_BUS_ADDRESS": os.environ["LOGIN_BUS"], "XDG_CURRENT_DESKTOP": "KDE"}
    app = subprocess.Popen([sys.argv[1], "agent"], env=env)
    sock, _ = server.accept()

    def say(*messages):
        sock.sendall(b"".join(json.dumps(message).encode() + b"\n" for message in messages))

    def told(key):
        sock.settimeout(1)
        try:
            return key in sock.recv(1000)
        except TimeoutError:
            return False

    def press(i):
        calls.clear()
        say(["down", (i + 0.5) / len(buttons), 0.1], ["up"])

    def draw(points):
        calls.clear()
        line = [(a[0] + (b[0] - a[0]) * i / 9, a[1] + (b[1] - a[1]) * i / 9) for a, b in zip(points, points[1:]) for i in range(10)]
        spots = [(0.4 + 0.21 * x, 0.35 + 0.35 * y) for x, y in line]  # as high as it is wide, on a pad of 100 by 60 mm
        say(["down", *spots[0]], *[["move", *spot] for spot in spots[1:]], ["up"])

    def visible(display=os.environ["DISPLAY"]):
        tree = subprocess.run(["xwininfo", "-display", display, "-root", "-tree"], capture_output=True, text=True).stdout
        found = re.search(r'(0x\w+) "CtrlPad".* 460x(\d+)\+\d+\+\d+ +\+(\d+)\+(\d+)', tree)
        window = ["xwininfo", "-display", display, "-id", found[1]] if found else ["true"]
        shown = "IsViewable" in subprocess.run(window, capture_output=True, text=True).stdout
        return found if shown else None

    def ran():
        return (folder / "ran").read_text().splitlines()

    def kwin(path, interface, name):
        ask = GLib.Variant("(ss)", (interface, name))
        return session.call_sync("org.kde.KWin", path, "org.freedesktop.DBus.Properties", "Get", ask, None, 0, 500, None).unpack()[0]

    def showing_desktop():
        return kwin("/KWin", "org.kde.KWin", "showingDesktop")

    def overview():
        return "overview" in kwin("/Effects", "org.kde.kwin.Effects", "activeEffects")

    check("the app watches the key from the settings", lambda: told(b"KEY_RIGHTCTRL"))
    say(["start", 100.0, 60.0])
    check("the map is in the middle at the bottom", lambda: (m := visible()) and (m[2], m[3], m[4]) == ("276", "410", "476"))
    check("it asks the portal for the accent colour", lambda: ("Desktop", "ReadOne", "org.freedesktop.appearance", "accent-color") in calls)
    for i, method in enumerate(["PlayPause", "Next", "Previous"]):
        press(i)
        check(f"{method} goes to the player that is playing", lambda: calls == [("loud", method)])
    playing["loud"] = "Stopped"
    press(0)
    check("with none playing it goes to one of them", lambda: calls in ([("loud", "PlayPause")], [("quiet", "PlayPause")]))
    playing["loud"] = "Playing"
    press(3)
    check("mute", lambda: ran()[-1] == "wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle")
    press(4)
    check("KWin shows the desktop", showing_desktop)
    press(4)
    check("and the windows again", lambda: not showing_desktop())
    draw(circle)
    check("a circle opens KWin's overview", overview)
    draw(circle)
    check("and closes it", lambda: not overview())
    press(5)
    check("a command runs", (folder / "pressed").exists)
    (folder / "pressed").unlink()
    locked = True
    press(5)
    press(0)
    time.sleep(0.5)
    check("nothing runs on a locked screen", lambda: not calls and not (folder / "pressed").exists())
    locked = False

    calls.clear()
    say(["down", 0.05, 0.9], *[["move", 0.05, 0.9 - i / 50] for i in range(1, 11)], ["up"])
    lights = sorted(os.listdir("/sys/class/backlight"))
    if lights:
        check("sliding on the left asks for more brightness", lambda: calls and calls[-1][:3] == ("login1", "SetBrightness", "backlight")
              and calls[-1][3] in lights and calls[-1][4] > 0)
    say(["down", 0.95, 0.9], *[["move", 0.95, 0.9 - i / 50] for i in range(1, 11)], ["up"])
    check("sliding on the right turns the volume up", lambda: ran()[-1].startswith("wpctl set-volume") and 0.5 < float(ran()[-1].split()[-1]) <= 1)
    calls.clear()
    say(["down", 0.5, 0.95], *[["move", 0.5 + i / 50, 0.95] for i in range(1, 11)], ["up"])
    check("sliding along the bottom skips forward", lambda: calls and calls[-1][:2] == ("loud", "Seek") and calls[-1][2] > 0)

    draw(tick)
    time.sleep(0.5)
    check("the screenshot waits until the key is let go", lambda: not any(line.startswith("spectacle") for line in ran()))
    say(["end"])
    check("then the map goes away", lambda: not visible())
    check("and Spectacle starts", lambda: ran()[-1] == "spectacle --region")
    (folder / "bin/spectacle").unlink()
    say(["start", 100.0, 60.0])
    draw(tick)
    say(["end"])
    check("without Spectacle the portal is asked", lambda: ("Desktop", "Screenshot", "", {"interactive": True}) in calls)

    say(["start", 100.0, 60.0])
    check("the map comes back", visible)
    stuck = True
    say(["end"])
    time.sleep(0.05)
    say(["start", 100.0, 60.0])
    time.sleep(0.1)
    check("a portal that never answers doesn't hold it up", lambda now=visible(): now)
    say(["end"])
    stuck = False

    settings.unlink()
    check("without a file it's the usual settings", lambda: told(b"KEY_RIGHTCTRL"))
    real = folder / "dotfile.json"
    real.write_text(json.dumps({"key": "KEY_COMPOSE"}))
    settings.symlink_to(real)
    check("settings can be a link", lambda: told(b"KEY_COMPOSE"))
    time.sleep(0.2)
    real.write_text(json.dumps({"key": "KEY_LEFTALT", "buttons": buttons}))
    check("and the file behind it is noticed", lambda: told(b"KEY_LEFTALT"))
    settings.unlink()
    settings.write_text(json.dumps({"key": "KEY_LEFTALT"}))
    check("a new file is noticed", lambda: told(b"KEY_LEFTALT"))
    settings.rename(folder / "elsewhere.json")
    check("and one that is moved away", lambda: told(b"KEY_RIGHTCTRL"))

    settings.write_text(json.dumps({"key": "KEY_RIGHTALT", "map": False}))
    check("new settings are picked up", lambda: told(b"KEY_RIGHTALT"))
    say(["start", 100.0, 60.0])
    time.sleep(0.5)
    check("the map can be turned off", lambda: not visible())
    sock.close()
    server.settimeout(5)
    sock, _ = server.accept()
    check("it comes back when the input service restarts", lambda: told(b"KEY_RIGHTALT"))
    second = subprocess.run([sys.argv[1], "agent"], env=env, capture_output=True, text=True)
    check("a second one stops at once", lambda: second.returncode == 1 and "already running" in second.stderr)
    check("still running", lambda: app.poll() is None)
    app.terminate()
    app.wait()
    sock.close()

    settings.unlink()
    app = subprocess.Popen([sys.argv[1], "agent"], env=env | {"DISPLAY": ":57"})
    sock, _ = server.accept()
    say(["start", 100.0, 60.0], ["end"])
    time.sleep(0.3)
    screen = subprocess.Popen(["Xvfb", ":57", "-ac", "-noreset", "-screen", "0", "1280x1024x24"], stderr=subprocess.DEVNULL)
    time.sleep(1)
    say(["start", 100.0, 60.0])
    check("a display that starts later is used", lambda: visible(":57"))
    say(["end"])
    xrandr = ["xrandr", "--display", ":57"]
    subprocess.run([*xrandr, "--output", "screen", "--off"], stderr=subprocess.DEVNULL)  # it works, and then minds a screen of 0 by 0
    check("the only screen is off", lambda: "Monitors: 0" in subprocess.check_output([*xrandr, "--listmonitors"], text=True))
    say(["start", 100.0, 60.0])
    check("a hold while the screen is off doesn't end the app", lambda: visible(":57") and app.poll() is None)
    app.terminate()
    screen.terminate()
    if not failed:
        (folder / "passed").touch()


inside() if sys.argv[2:] == ["inside"] else outside()

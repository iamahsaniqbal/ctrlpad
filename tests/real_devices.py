"""The installed app from end to end, with a virtual keyboard and touchpad and a real login session.

For throwaway test machines only, see tests/distro.sh: it types on whatever computer it runs on.
"""
import errno
import json
import os
import pwd
import re
import shutil
import struct
import subprocess
import sys
import time
import zlib

from evdev import AbsInfo, InputDevice, UInput
from evdev import ecodes as e

USER = pwd.getpwnam("tester")
PRESSED = f"{USER.pw_dir}/pressed"
# 1280x1024: Xvfb 26.1 says its monitor has this size whatever the screen has
XVFB = "Xvfb :7 -ac -screen 0 1280x1024x24 & sleep 2; export DISPLAY=:7; "
# always-process: Debian 13 ignores the volume of a virtual speaker that is asleep
SOUND = """context.objects = [{ factory = adapter args = { factory.name = support.null-audio-sink
    node.name = Speaker media.class = Audio/Sink object.linger = true audio.position = [ FL FR ]
    node.always-process = true } }]"""
DESKTOPS = {
    "x11": XVFB + "exec dbus-run-session ctrlpad agent",
    "xfce": XVFB + "exec dbus-run-session sh -c 'xfwm4 & exec ctrlpad agent'",
    "gnome": "exec dbus-run-session mutter --headless --virtual-monitor 1280x800 -- ctrlpad agent",
    "kde": "exec dbus-run-session kwin_wayland --virtual --xwayland --no-lockscreen --width 1280 --height 800 "
           "--exit-with-session 'ctrlpad agent'",
    "sway": "echo 'exec ctrlpad agent' > ~/sway; export WLR_BACKENDS=headless WLR_RENDERER=pixman "
            "WLR_LIBINPUT_NO_DEVICES=1; exec dbus-run-session sway -c ~/sway",
}

# As wide as the text needs, or the whole screen on a tiling desktop. The map is 460 wide.
SETTINGS = r"(?!460x)\d{3,4}"


def run(*args, **more):
    return subprocess.run(args, capture_output=True, text=True, **more).stdout


def wait(what, check, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            print("ok:", what, flush=True)
            return
        time.sleep(0.1)
    for unit in ("ctrlpad-input", "ctrlpad-test"):
        print(run("journalctl", "-u", unit, "-n", "40", "--no-pager"))
    print(run("loginctl", "seat-status", "seat0"))
    sys.exit(f"FAILED: {what}")


def send(device, *events):
    for event in events:
        device.write(*event)
    device.syn()
    time.sleep(0.05)


def session():
    """How to run something as the test user, on the same screen as the app. None if the app isn't running yet."""
    pids = [p for p in run("pgrep", "-u", USER.pw_name, "-f", "ctrlpad agent$").split()
            if os.readlink(f"/proc/{p}/exe").endswith("/ctrlpad")]
    if not pids:
        return None
    with open(f"/proc/{pids[0]}/environ") as f:
        env = dict(line.split("=", 1) for line in f.read().split("\0") if "=" in line)
    return {"env": env, "user": USER.pw_uid, "group": USER.pw_gid, "cwd": "/"}


def in_session(*args):
    where = session()
    return run(*args, **where) if where else ""


def window(width):
    """The id of our window of this width if it's on screen."""
    found = re.search(rf'(0x\w+) "CtrlPad".* {width}x', in_session("xwininfo", "-root", "-tree"))
    return found and "IsViewable" in in_session("xwininfo", "-id", found[1]) and found[1]


def the_map():
    return window(460)


def picture(window, name):
    """Saves the window as a PNG. Returns its rows, each a list of (blue, green, red, alpha)."""
    data = subprocess.run(["xwd", "-silent", "-id", window], stdout=subprocess.PIPE, **session()).stdout
    head = struct.unpack(">25I", data[:100])
    (start, width, height, stride), colours = (head[0], head[4], head[5], head[12]), head[19]
    start += 12 * colours
    rows = [[data[i:i + 4] for i in range(y, y + 4 * width, 4)] for y in range(start, start + stride * height, stride)]
    lines = b"".join(b"\0" + b"".join(pixel[2::-1] for pixel in row) for row in rows)
    chunks = (b"IHDR", struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0)), (b"IDAT", zlib.compress(lines)), (b"IEND", b"")
    with open(f"/tmp/{name}.png", "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        for kind, body in chunks:
            f.write(struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body)))
    return rows


def buttons_drawn():
    """Whether each of the four buttons has a picture above and a name below, in white."""
    rows = picture(the_map(), "map")
    height, width = len(rows) * 0.2, len(rows[0]) / 4
    parts = [(y, i) for i in range(4) for y in (0, 1)]
    white = [sum(min(pixel[:3]) > 170 for row in rows[int(height * (0.1 + 0.45 * y)):int(height * (0.55 + 0.45 * y))]
                 for pixel in row[int(width * i) + 10:int(width * (i + 1)) - 10]) for y, i in parts]
    print("white pixels in the pictures and names:", white)
    return min(white) > 15


def settings_open():
    """Whether the settings window opens on this desktop, and what it looks like on X11."""
    where = session()
    own = subprocess.Popen(["ctrlpad", "settings"], **where)
    time.sleep(3)
    fine = own.poll() is None
    own.terminate()
    where["env"].pop("WAYLAND_DISPLAY", None)
    x11 = subprocess.Popen(["ctrlpad", "settings"], **where)
    wait("the settings window opens on X11", lambda: window(SETTINGS))
    time.sleep(1)
    colours = {pixel[:3] for row in picture(window(SETTINGS), "settings") for pixel in row}
    x11.terminate()
    print("colours in the settings window:", len(colours))
    return fine and len(colours) > 50


def volume(new=None):
    if new:
        in_session("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", new)
    words = in_session("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@").split()
    return float(words[1]) if words else None


def hold():
    """Hold the key. If the app isn't connected yet, let go so it can be tried again."""
    send(keyboard, (e.EV_KEY, e.KEY_RIGHTCTRL, 1))
    time.sleep(1)
    if the_map():
        return True
    send(keyboard, (e.EV_KEY, e.KEY_RIGHTCTRL, 0))


def grabbed():
    pad = InputDevice(touchpad.device.path)
    try:
        pad.grab()
        return False
    except OSError as error:
        return error.errno == errno.EBUSY
    finally:
        pad.close()


desktop = sys.argv[1] if len(sys.argv) > 1 else "x11"
keyboard = UInput({e.EV_KEY: [e.KEY_A, e.KEY_RIGHTCTRL]}, name="Test keyboard")
touchpad = UInput(
    {e.EV_KEY: [e.BTN_LEFT, e.BTN_TOUCH, e.BTN_TOOL_FINGER],
     e.EV_ABS: [(e.ABS_X, AbsInfo(0, 0, 1000, 0, 0, 10)), (e.ABS_Y, AbsInfo(0, 0, 560, 0, 0, 10))]},
    name="Test touchpad", input_props=[e.INPUT_PROP_POINTER])
time.sleep(1)
for device in (keyboard, touchpad):  # what udev does on a real system
    shutil.chown(device.device.path, "root", "input")
    os.chmod(device.device.path, 0o660)
wait("the service finds the touchpad", lambda: "touchpad: Test touchpad" in run("journalctl", "-u", "ctrlpad-input"))

settings = {"buttons": [{"name": "Test", "do": "command", "command": f"touch {PRESSED}"},
                        *({"name": do, "do": do} for do in ("play_pause", "screenshot", "mute"))]}
folder = f"{USER.pw_dir}/.config/ctrlpad"
os.makedirs(folder, exist_ok=True)
with open(folder + "/config.json", "w") as f:
    json.dump(settings, f)
os.makedirs(f"{USER.pw_dir}/.config/pipewire/pipewire.conf.d")
with open(f"{USER.pw_dir}/.config/pipewire/pipewire.conf.d/speaker.conf", "w") as f:
    f.write(SOUND)
run("chown", "-R", f"{USER.pw_uid}:{USER.pw_gid}", f"{USER.pw_dir}/.config")

try:
    with open("/sys/class/tty/tty0/active") as f:
        vt = f.read().strip().removeprefix("tty")
except OSError:
    vt = ""
subprocess.run(["systemd-run", "--unit=ctrlpad-test", "-p", "PAMName=login", "-p", f"User={USER.pw_name}",
                "--setenv=XDG_SEAT=seat0", f"--setenv=XDG_VTNR={vt}", "--setenv=XDG_SESSION_CLASS=user",
                f"--setenv=XDG_SESSION_TYPE={'x11' if DESKTOPS[desktop].startswith(XVFB) else 'wayland'}",
                "--setenv=PATH=/usr/local/bin:/usr/bin:/bin",
                "sh", "-c", "systemctl --user start pipewire wireplumber; " + DESKTOPS[desktop]], check=True)

wait("there is a speaker", lambda: volume("0.2") == 0.2)
wait("holding the key shows the map", hold, 40)
wait("the touchpad is taken from the desktop", grabbed)
wait("the map shows the buttons", buttons_drawn)
send(touchpad, (e.EV_ABS, e.ABS_X, 100), (e.EV_ABS, e.ABS_Y, 50), (e.EV_KEY, e.BTN_TOUCH, 1), (e.EV_KEY, e.BTN_TOOL_FINGER, 1))
send(touchpad, (e.EV_KEY, e.BTN_TOUCH, 0), (e.EV_KEY, e.BTN_TOOL_FINGER, 0))
wait("tapping a button runs its command", lambda: os.path.exists(PRESSED))
send(touchpad, (e.EV_ABS, e.ABS_X, 970), (e.EV_ABS, e.ABS_Y, 450), (e.EV_KEY, e.BTN_TOUCH, 1), (e.EV_KEY, e.BTN_TOOL_FINGER, 1))
for y in range(440, 250, -10):
    send(touchpad, (e.EV_ABS, e.ABS_Y, y))
send(touchpad, (e.EV_KEY, e.BTN_TOUCH, 0), (e.EV_KEY, e.BTN_TOOL_FINGER, 0))
wait("sliding up the right edge turns the volume up", lambda: 0.3 < volume() < 1)
send(keyboard, (e.EV_KEY, e.KEY_RIGHTCTRL, 0))
wait("letting go hides the map", lambda: not the_map())
wait("the touchpad goes back to the desktop", lambda: not grabbed())
wait("the settings open", settings_open, 0.1)
print(run("ps", "-C", "ctrlpad", "-o", "rss,args"))

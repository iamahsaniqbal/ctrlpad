"""The installed app from end to end, with a virtual keyboard and touchpad and a real login session.

For throwaway test machines only, see tests/distro.sh: it types on whatever computer it runs on.
"""
import errno
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import time

from evdev import AbsInfo, InputDevice, UInput
from evdev import ecodes as e

from ctrlpad import config

USER = pwd.getpwnam("tester")
PRESSED = f"{USER.pw_dir}/pressed"
XVFB = "Xvfb :7 -ac -screen 0 1280x800x24 & sleep 2; export DISPLAY=:7; "
# always-process: Debian 13 ignores the volume of a virtual speaker that is asleep
SOUND = """context.objects = [{ factory = adapter args = { factory.name = support.null-audio-sink
    node.name = Speaker media.class = Audio/Sink object.linger = true audio.position = [ FL FR ]
    node.always-process = true } }]"""
LOOK = """
import sys
sys.path.insert(0, "/usr/local/lib/ctrlpad")
from PyQt6.QtWidgets import QApplication
from ctrlpad import config, mapview, settings

app = QApplication(sys.argv + ["-platform", "xcb"])
app.primaryScreen().grabWindow(MAP).save("/tmp/map.png")
mapview.use_fallback_icons()
names = {icon for _, icon in [*config.ACTIONS.values(), *config.EDGE_ACTIONS.values()] if icon}
for name in sorted(names | {"media-seek-backward", "list-add", "list-remove"}):
    picture = mapview.icon(name, 20, 1.0).toImage()
    if not any(picture.pixelColor(x, y).alpha() for x in range(20) for y in range(20)):
        print("blank icon:", name)
window = settings.Settings(config.load())
window.show()
window.grab().save("/tmp/settings.png")
print("looked")
"""
DESKTOPS = {
    "x11": XVFB + "exec dbus-run-session ctrlpad agent",
    "xfce": XVFB + "exec dbus-run-session sh -c 'xfwm4 & exec ctrlpad agent'",
    "gnome": "exec dbus-run-session mutter --headless --virtual-monitor 1280x800 -- ctrlpad agent",
    "kde": "exec dbus-run-session kwin_wayland --virtual --xwayland --no-lockscreen --width 1280 --height 800 "
           "--exit-with-session 'ctrlpad agent'",
    "sway": "echo 'exec ctrlpad agent' > ~/sway; export WLR_BACKENDS=headless WLR_RENDERER=pixman "
            "WLR_LIBINPUT_NO_DEVICES=1; exec dbus-run-session sway -c ~/sway",
}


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


def in_session(*args):
    """Run something as the test user, on the same screen as the app. Nothing happens if the app isn't running yet."""
    pids = [p for p in run("pgrep", "-u", USER.pw_name, "-f", "ctrlpad agent$").split()
            if os.readlink(f"/proc/{p}/exe").split("/")[-1].startswith("python")]
    if not pids:
        return ""
    with open(f"/proc/{pids[0]}/environ") as f:
        env = dict(line.split("=", 1) for line in f.read().split("\0") if "=" in line)
    return run(*args, env=env, user=USER.pw_uid, group=USER.pw_gid, cwd="/")


def the_map():
    """The id of the map's window if it's on screen."""
    found = re.search(r'(0x\w+) "CtrlPad".* 460x', in_session("xwininfo", "-root", "-tree"))
    return found and "IsViewable" in in_session("xwininfo", "-id", found[1]) and found[1]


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

settings = config.defaults()
settings["buttons"][0] = {"name": "Test", "do": "command", "command": f"touch {PRESSED}"}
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
looked = in_session("/usr/bin/python3", "-c", LOOK.replace("MAP", str(int(the_map(), 16))))
wait("every icon is drawn and the settings open", lambda: looked == "looked\n" or print(looked), 0.1)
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

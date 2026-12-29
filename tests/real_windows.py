# SPDX-License-Identifier: GPL-3.0-or-later
"""Uses CtrlPad on a Windows machine with a real keyboard queue, mouse hook and screen.

    python tests/real_windows.py app                      this code
    python tests/real_windows.py media                    pausing and skipping in another program
    python tests/real_windows.py installed ctrlpad.exe    the installed program

Run by .github/workflows/ci.yml. Not for your own computer: it presses keys, clicks and changes your settings.
That machine has no touchpad, so finger positions are handed to the rules in winput.py directly.
"""
import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes

if not os.environ.get("CI"):
    sys.exit("only for throwaway test machines")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QWidget

from ctrlpad import agent, config, settings, winsystem
from ctrlpad.winput import Contact

user32 = ctypes.WinDLL("user32")
MOVE, DOWN, UP = 1, 2, 4
PRESSED = os.path.join(os.environ["TEMP"], "ctrlpad-pressed")


broken = []


def complain(*error):
    """Errors in slots and in calls from Windows are only printed, so remember them."""
    broken.append(error)
    print("BROKEN:", *error, flush=True)


sys.excepthook = sys.unraisablehook = complain


def wait(what, check, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        if check():
            print("ok:", what, flush=True)
            return
        time.sleep(0.01)
    sys.exit(f"FAILED: {what}")


def pause(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def right_ctrl(up):
    user32.keybd_event(0xA3, 0x1D, 1 | (2 if up else 0), 0)


def pointer():
    at = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(at))
    return at.x, at.y


def picture(name):
    pause(0.3)
    QApplication.primaryScreen().grabWindow(0).save(name)


class Target(QWidget):
    """Counts the clicks that get through."""

    clicks = 0

    def mousePressEvent(self, _):
        self.clicks += 1


def app():
    qt = QApplication([])
    qt.setQuitOnLastWindowClosed(False)
    cfg = config.defaults()
    cfg["buttons"][0] = {"name": "Test", "do": "command", "command": f'echo 1 > "{PRESSED}"'}
    config.save(cfg)

    slowest = [0.0, time.perf_counter()]

    def beat():
        now = time.perf_counter()
        slowest[:] = max(slowest[0], now - slowest[1]), now

    running = agent.Agent()
    hold = running.input.hold
    if not hold.size:
        hold.size = 105.0, 60.0
    target = Target()
    target.setGeometry(100, 100, 300, 300)
    target.show()
    target.raise_()
    pause(1)
    user32.SetCursorPos(200, 200)

    right_ctrl(False)
    pause(0.05)
    right_ctrl(True)
    pause(0.3)
    wait("a short press does nothing", lambda: not running.map.isVisible())

    right_ctrl(False)
    wait("holding Right Ctrl shows the map", lambda: running.map.isVisible() and hold.state == "active")
    timer = QTimer(interval=5, timeout=beat)
    slowest[:] = 0.0, time.perf_counter()
    timer.start()
    began = pointer()
    for _ in range(20):
        user32.mouse_event(MOVE, 5, 5, 0, 0)
    user32.mouse_event(DOWN, 0, 0, 0, 0)
    user32.mouse_event(UP, 0, 0, 0, 0)
    pause(0.3)
    wait("the pointer stays still", lambda: pointer() == began)
    wait("clicks do nothing", lambda: target.clicks == 0)
    hold.on_frame([Contact(1, 0.5, 0.5, True, True)])
    for i in range(40):
        hold.on_frame([Contact(1, 0.5 + 0.1 * (i / 40), 0.5 - 0.1 * (i / 40), True, True)])
        pause(0.005)
    hold.on_frame([])
    hold.on_frame([Contact(2, 0.1, 0.1, True, True)])
    hold.on_frame([Contact(2, 0.1, 0.1, False, True)])
    wait("tapping a button runs its command", lambda: os.path.exists(PRESSED))
    timer.stop()
    print(f"slowest gap on the thread with the hook: {slowest[0] * 1000:.0f} ms")
    wait("Windows would never drop the hook", lambda: slowest[0] < 0.2)  # it does after 0.3 s
    hold.on_frame([Contact(3, 0.95, 0.5, True, True)])
    picture("map.png")
    hold.on_frame([])

    right_ctrl(True)
    wait("letting go hides the map", lambda: not running.map.isVisible())
    user32.mouse_event(MOVE, 5, 5, 0, 0)
    wait("the pointer moves again", lambda: pointer() != began)
    wait("the mouse hook is gone soon after", lambda: running.input.hook is None and not running.input.timer.isActive(), 1)
    user32.SetCursorPos(200, 200)
    user32.mouse_event(DOWN, 0, 0, 0, 0)
    user32.mouse_event(UP, 0, 0, 0, 0)
    wait("clicks work again", lambda: target.clicks == 1)
    target.close()

    window = settings.Settings(cfg)
    window.show()
    window.move(400, 20)
    picture("settings.png")
    window.close()
    devices()


def devices():
    """What this machine has. Only the calls themselves are checked: it may have no speaker, screen or player."""
    system = winsystem.System()

    def ask(what, job):
        try:
            print(f"{what}: {system._thread.submit(job).result(30)!r}", flush=True)
        except winsystem.MISSING as error:
            print(f"{what}: not here, {error!r}", flush=True)

    def call():
        me = next(p for p in winsystem.wmi("Win32_Process", "cimv2") if p.Properties_("ProcessId").Value == os.getpid())
        return winsystem.wmi_call(me, "SetPriority", Priority=32).Properties_("ReturnValue").Value

    ask("volume", system._get_volume)
    ask("brightness", system._get_brightness)
    ask("player", lambda: (system._session(), system._players)[1] is not None)
    answer = system._thread.submit(call).result(60)
    wait("Windows does what its management service is asked", lambda: answer == 0)


# A player as Windows sees it, without the sound: that machine has nothing to play sound on.
PLAYER = """
using System;
using Windows.Media;
static class Player {
    public static void Main() {
        var player = new Windows.Media.Playback.MediaPlayer();
        player.CommandManager.IsEnabled = false;
        var keys = player.SystemMediaTransportControls;
        var line = new SystemMediaTransportControlsTimelineProperties();
        line.EndTime = line.MaxSeekTime = TimeSpan.FromMinutes(10);
        line.Position = TimeSpan.FromMinutes(1);
        keys.IsEnabled = keys.IsPlayEnabled = keys.IsPauseEnabled = true;
        keys.ButtonPressed += (sender, press) => {
            Console.WriteLine("the player is asked: " + press.Button);
            keys.PlaybackStatus = press.Button == SystemMediaTransportControlsButton.Pause
                ? MediaPlaybackStatus.Paused : MediaPlaybackStatus.Playing;
        };
        keys.PlaybackPositionChangeRequested += (sender, request) => {
            Console.WriteLine("the player is asked: go to " + request.RequestedPlaybackPosition);
            line.Position = request.RequestedPlaybackPosition;
            keys.UpdateTimelineProperties(line);
        };
        keys.DisplayUpdater.Type = MediaPlaybackType.Music;
        keys.DisplayUpdater.Update();
        keys.PlaybackStatus = MediaPlaybackStatus.Playing;
        keys.UpdateTimelineProperties(line);
        System.Threading.Thread.Sleep(60000);
        GC.KeepAlive(player);
    }
}
"""


def media():
    """Pauses and skips in another program's player, through Windows."""
    source, program = (os.path.join(os.environ["TEMP"], "player" + end) for end in (".cs", ".exe"))
    with open(source, "w") as f:
        f.write(PLAYER)
    windows = os.environ["SystemRoot"]
    subprocess.run([windows + r"\Microsoft.NET\Framework64\v4.0.30319\csc.exe", "/nologo", "/out:" + program,
                    rf"/r:{windows}\System32\WinMetadata\Windows.Media.winmd",
                    rf"/r:{windows}\System32\WinMetadata\Windows.Foundation.winmd",
                    "/r:System.Runtime.dll", "/r:System.Runtime.WindowsRuntime.dll",
                    "/r:System.Runtime.InteropServices.WindowsRuntime.dll", source], check=True)
    player = subprocess.Popen([program])
    system = winsystem.System()

    def now():
        def look():
            session = system._session()
            return session and (int(session.get_playback_info().playback_status),
                                session.get_timeline_properties().position.total_seconds())
        return system._thread.submit(look).result(30) or (None, 0.0)

    def tell(when):
        def look():
            session = system._session()
            line, controls = session.get_timeline_properties(), session.get_playback_info().controls
            print(when, "can seek:", controls.is_playback_position_enabled, "at:", line.position, "from:", line.min_seek_time,
                  "to:", line.max_seek_time, line.end_time, "told:", line.last_updated_time, "ours:", system._position, flush=True)
        system._thread.submit(look).result(30)

    wait("a player is playing", lambda: now() == (4, 60.0), 40)
    system.refresh()
    pause(1)
    assert system.run({"do": "play_pause"})
    wait("play/pause pauses it", lambda: now()[0] == 5)
    tell("before")
    system.skip(True)
    pause(1)
    tell("after one skip")
    system.skip(True)
    pause(1)
    tell("after two skips")
    print("asked directly:", system._thread.submit(
        lambda: system._session().try_change_playback_position_async(900_000_000).get()).result(30), flush=True)
    pause(1)
    tell("after that")
    wait("two skips go 20 seconds ahead", lambda: now()[1] == 80.0)
    system.skip(False)
    wait("a skip back goes 10 seconds back", lambda: now()[1] == 70.0)
    assert system.run({"do": "play_pause"})
    wait("play/pause plays it again", lambda: now()[0] == 4)
    player.kill()


def installed(program):
    log = os.path.join(os.environ["LOCALAPPDATA"], "ctrlpad", "log.txt")

    def said(text):
        return os.path.exists(log) and text in open(log, encoding="utf-8").read()

    def window():
        return user32.FindWindowW(None, "CtrlPad")

    qt = QApplication([])  # noqa: F841 - for the picture
    first = subprocess.Popen([program, "agent"])
    wait("the background app starts", lambda: said("touchpad: "), 30)
    subprocess.run([program, "agent"], timeout=30)
    wait("a second one leaves quietly", lambda: said("already running") and first.poll() is None)
    # The last of the three it looks for. There is no screen to dim here, so it always says something about it.
    wait("everything it needs is in the package", lambda: said("brightness: ") and not said("_look: "), 30)
    opened = subprocess.Popen([program])
    wait("the settings window opens", window, 30)
    picture("installed.png")
    wait("both are still running", lambda: first.poll() is None and opened.poll() is None)
    opened.kill()
    right_ctrl(False)
    pause(1)
    right_ctrl(True)
    wait("nothing went wrong", lambda: first.poll() is None and not said("Traceback"))
    first.kill()
    crashed = subprocess.Popen([program, "input"])  # the Linux part, which isn't in the package
    wait("a crash is in the log", lambda: said("Traceback") and said("ModuleNotFoundError"), 30)
    crashed.kill()
    print(open(log, encoding="utf-8").read())


if sys.argv[1] == "app":
    app()
elif sys.argv[1] == "media":
    media()
else:
    installed(sys.argv[2])
if broken:
    sys.exit("FAILED: see BROKEN above")

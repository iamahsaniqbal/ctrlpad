"""The background app and its actions, with nothing on the real computer touched."""
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PyQt6.QtWidgets import QApplication

from padlayer import agent, config, system


@pytest.fixture(scope="session")
def app():
    return QApplication([])


@pytest.fixture
def calls(app, monkeypatch, tmp_path):
    """Everything System would have done, as a list."""
    done = []
    light = tmp_path / "light" / "panel"
    light.mkdir(parents=True)
    for name, value in (("type", "raw"), ("brightness", "500"), ("max_brightness", "1000")):
        (light / name).write_text(value)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(system, "find_backlight", lambda: light)
    monkeypatch.setattr(system.System, "locked", lambda self: False)
    monkeypatch.setattr(system.System, "_start", lambda self, *a: done.append(a) or True)
    monkeypatch.setattr(system.System, "_player", lambda self, *a: done.append(a[:1]) or True)
    monkeypatch.setattr(system, "call", lambda bus, *a, **k: done.append(a[3:]) or [])
    return done


@pytest.fixture
def a(calls):
    made = agent.Agent(path="/nonexistent")
    made.system.wpctl.start = lambda *args: calls.append(args)
    made.on_start(100, 60)
    made.system.level["volume"] = 0.5
    calls.clear()
    yield made
    made.retry.stop()


def test_screenshot_waits_until_the_map_is_gone(a, calls, app):
    a.on_down(0.1, 0.1)
    a.on_up()
    assert calls == [] and "Let go" in a.caption()
    a.on_end()
    assert not a.map.isVisible() and calls == []
    agent.QTimer.singleShot(300, app.quit)
    app.exec()
    assert len(calls) == 1


def test_brightness_never_goes_black(a, calls):
    a.system.slide("brightness", -5)
    a.system._flush()
    assert a.system.level["brightness"] == 0.01
    assert ("SetBrightness", "backlight", "panel") in [c[:3] for c in calls]


def test_volume_stops_at_100_but_keeps_an_existing_boost(a):
    a.system.slide("volume", 5)
    assert a.system.level["volume"] == 1
    a.system.level["volume"] = 1.3
    a.system.slide("volume", 0.1)
    assert a.system.level["volume"] == 1.3


def test_locked_screen_runs_nothing(a, calls, monkeypatch):
    monkeypatch.setattr(system.System, "locked", lambda self: True)
    a.on_down(0.6, 0.1)
    a.on_up()
    assert calls == [] and "not available" in a.caption()


def test_cancel_presses_nothing(a, calls):
    a.on_down(0.6, 0.1)
    a.on_cancel()
    a.on_end()
    assert calls == []


def test_broken_settings_file_keeps_the_old_settings(a):
    a.cfg["key"] = "KEY_LEFTALT"
    config.path().write_text("{oops")
    a.load()
    assert a.cfg["key"] == "KEY_LEFTALT"

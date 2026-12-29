# SPDX-License-Identifier: GPL-3.0-or-later
"""What only Windows does: the settings folder, icons, actions, and the app around them."""
import ctypes
import sys
import threading
import time

import pytest

if sys.platform != "win32":
    pytest.skip("only for Windows", allow_module_level=True)

from PyQt6.QtGui import QFont, QFontMetrics
from PyQt6.QtWidgets import QApplication

from ctrlpad import config, mapview, settings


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

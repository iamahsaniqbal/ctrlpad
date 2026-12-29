# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings: ~/.config/ctrlpad/config.json (%APPDATA% on Windows), plus the names and icons of every action."""
import json
import math
import os
import sys
import time
from pathlib import Path

from .pad import POINTS, normalise

WINDOWS = sys.platform == "win32"
RUN_DIR = "/run/ctrlpad"  # made by the input service
SOCKET = RUN_DIR + "/input.sock"
HOLD = 0.15  # seconds the key must be held alone, so normal shortcuts don't trigger the pad

KEYS = {
    "KEY_RIGHTCTRL": "Right Ctrl",
    "KEY_RIGHTALT": "Right Alt",
    "KEY_COMPOSE": "Menu",
    "KEY_LEFTCTRL": "Left Ctrl",
    "KEY_LEFTALT": "Left Alt",
}
if WINDOWS:
    del KEYS["KEY_COMPOSE"]  # letting go of it opens a context menu
EDGE_ACTIONS = {
    "volume": ("Volume", "audio-volume-high"),
    "brightness": ("Brightness", "brightness-high"),
    "seek": ("Skip through media", "media-seek-forward"),
    "off": ("Off", ""),
}
ACTIONS = {
    "play_pause": ("Play / pause", "media-playback-start"),
    "next": ("Next track", "media-skip-forward"),
    "previous": ("Previous track", "media-skip-backward"),
    "mute": ("Mute", "audio-volume-muted"),
    "screenshot": ("Screenshot", "camera-photo"),
    "show_desktop": ("Show desktop", "user-desktop"),
    "overview": ("Window overview", "view-grid"),
    "command": ("Run a command", "utilities-terminal"),
}
KDE_ONLY = {"show_desktop", "overview"}
MAX_BUTTONS = 6

_CIRCLE = [(math.cos(i * math.tau / 40), math.sin(i * math.tau / 40)) for i in range(41)]
_TICK = [(0, 0.55), (0.35, 0.9), (1, 0)]


def on_kde():
    return "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":")


def works_here(do):
    return WINDOWS or on_kde() or do not in KDE_ONLY


def defaults():
    buttons = ("screenshot", "show_desktop", "play_pause", "mute")
    return {
        "key": "KEY_RIGHTCTRL",
        "map": True,
        "edges": {"left": "brightness", "right": "volume", "bottom": "seek"},
        "buttons": [_item(do) for do in buttons if works_here(do)],
        "shapes": [
            _item("overview" if works_here("overview") else "play_pause", "Circle") | {"points": normalise(_CIRCLE)},
            _item("screenshot", "Tick") | {"points": normalise(_TICK)},
        ],
    }


def _item(do, name=None, command=""):
    return {"name": name or ACTIONS[do][0], "do": do, "command": command}


def path():
    base = os.environ.get("XDG_CONFIG_HOME") or (os.environ["APPDATA"] if WINDOWS else Path.home() / ".config")
    return Path(base) / "ctrlpad" / "config.json"


def clean(raw):
    """A complete, valid config from whatever was in the file. Bad parts fall back or drop out."""
    cfg = defaults()
    if raw.get("key") in KEYS:
        cfg["key"] = raw["key"]
    if isinstance(raw.get("map"), bool):
        cfg["map"] = raw["map"]
    edges = raw.get("edges")
    if isinstance(edges, dict):
        cfg["edges"].update(
            {k: v for k, v in edges.items() if k in cfg["edges"] and v in list(EDGE_ACTIONS)}
        )
    for kind in ("buttons", "shapes"):
        if isinstance(raw.get(kind), list):
            cfg[kind] = [i for i in map(_clean_item, raw[kind]) if i and (kind == "buttons" or "points" in i)]
    cfg["buttons"] = cfg["buttons"][:MAX_BUTTONS]
    return cfg


def _clean_item(raw):
    if not isinstance(raw, dict) or raw.get("do") not in list(ACTIONS):
        return None
    item = _item(raw["do"], str(raw.get("name") or ""), str(raw.get("command") or ""))
    try:
        points = [(float(x), float(y)) for x, y in raw["points"]]
        if len(points) == POINTS and all(math.isfinite(v) for p in points for v in p):
            item["points"] = points
    except (KeyError, TypeError, ValueError):
        pass
    return item


def _patiently(action, *args, **kwargs):
    """Windows refuses while the other half of CtrlPad has the file open, which is never for long."""
    for _ in range(10 if WINDOWS else 0):
        try:
            return action(*args, **kwargs)
        except PermissionError:
            time.sleep(0.02)
    return action(*args, **kwargs)


def load():
    """Raises ValueError if the file exists but isn't readable JSON."""
    try:
        raw = json.loads(_patiently(path().read_text, encoding="utf-8-sig"))  # Notepad may add a byte order mark
    except FileNotFoundError:
        return defaults()
    if not isinstance(raw, dict):
        raise ValueError("config is not a JSON object")
    return clean(raw)


def save(cfg):
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.touch(0o600)  # it holds commands we run, so nobody else gets to edit it
    tmp.write_text(json.dumps(cfg, indent=1))
    _patiently(os.replace, tmp, target)

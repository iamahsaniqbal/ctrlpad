import json
import math

import pytest

from ctrlpad import config, pad


@pytest.fixture
def p(monkeypatch):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")  # for four buttons
    return pad.Pad(config.defaults(), 100, 60)


def drag(p, *points):
    p.down(*points[0])
    return [r for r in (p.move(*q) for q in points[1:]) if r]


def test_right_edge_slides_up_to_raise(p):
    moves = drag(p, (0.95, 0.9), (0.95, 0.8), (0.95, 0.7), (0.95, 0.6))
    assert all(m[:2] == ("slide", "right") and m[2] > 0 for m in moves)
    assert p.up() is None


def test_full_slide_covers_the_whole_range(p):
    steps = [(0.05, 1 - i * (1 - pad.TOP) / 100) for i in range(101)]
    assert sum(m[2] for m in drag(p, *steps)) == pytest.approx(1, abs=0.08)


def test_small_wobble_is_a_tap_not_a_slide(p):
    assert drag(p, (0.8, 0.95), (0.81, 0.95)) == []
    assert p.up() == ("tap", "bottom", True)


def test_button_is_the_one_under_the_finger_when_lifted(p):
    drag(p, (0.1, 0.1), (0.6, 0.1))
    assert p.up() == ("button", 2)


def test_sliding_off_the_top_row_cancels(p):
    drag(p, (0.1, 0.1), (0.1, 0.6))
    assert p.up() is None


def test_edge_turned_off_is_part_of_the_middle(p):
    p.cfg["edges"]["left"] = "off"
    assert p.zone_at(0.05, 0.5) == "middle"


def test_tiny_stroke_is_not_a_shape(p):
    drag(p, (0.5, 0.5), (0.52, 0.5))
    assert p.up() is None


def test_up_and_cancel_without_a_touch(p):
    assert p.move(0.5, 0.5) is None
    assert p.up() is None


@pytest.mark.parametrize("start,way", [(0, 1), (2, -1), (4, 1)])
def test_circle_matches_from_any_start_in_any_direction(start, way):
    path = [(50 + 12 * math.cos(start + way * i / 5), 30 + 14 * math.sin(start + way * i / 5)) for i in range(32)]
    assert pad.match(path, config.defaults()["shapes"])["name"] == "Circle"


def test_unrelated_and_degenerate_strokes_do_not_match():
    shapes = config.defaults()["shapes"]
    assert pad.match([(0, 0), (30, 0)], shapes) is None
    assert pad.match([(5, 5), (5, 5)], shapes) is None
    assert pad.match([(0, 0), (30, 0)], []) is None


def test_config_survives_bad_values(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    bad = {"key": "KEY_A", "edges": {"left": ["x"], "right": "seek", "zzz": "volume"}, "map": "yes",
           "buttons": [{"do": "mute"}, {"do": "rm"}, 7, {"do": {}}] + [{"do": "next"}] * 9,
           "shapes": [{"do": "mute", "points": [[0, 0]]}, {"do": "mute", "points": [[float("nan"), 0]] * 32}]}
    config.path().parent.mkdir()
    config.path().write_text(json.dumps(bad))
    cfg = config.load()
    assert cfg["key"] == "KEY_RIGHTCTRL" and cfg["map"] is True
    assert cfg["edges"] == {"left": "brightness", "right": "seek", "bottom": "seek"}
    assert len(cfg["buttons"]) == config.MAX_BUTTONS and cfg["buttons"][0]["do"] == "mute"
    assert cfg["shapes"] == []


@pytest.mark.skipif(config.WINDOWS, reason="everything works there")
@pytest.mark.parametrize("desktop,works", [("ubuntu:GNOME", set()), ("", set()), ("KDE", config.KDE_ONLY)])
def test_defaults_only_use_what_works_on_the_desktop(monkeypatch, desktop, works):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
    cfg = config.defaults()
    assert {item["do"] for item in cfg["buttons"] + cfg["shapes"]} & config.KDE_ONLY == works


def test_config_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config.save(config.defaults())
    if not config.WINDOWS:  # there, the folder itself is private
        assert config.path().stat().st_mode & 0o077 == 0
    saved = config.load()
    assert saved["buttons"] == config.defaults()["buttons"]
    assert [s["name"] for s in saved["shapes"]] == ["Circle", "Tick"]

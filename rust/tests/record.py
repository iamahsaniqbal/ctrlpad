# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs the Python version on made-up input and writes down what it did, for src/tests.rs to compare.

    QT_QPA_PLATFORM=offscreen XDG_CURRENT_DESKTOP=KDE python3 rust/tests/record.py
"""
import json
import math
import os
import random
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent.parent))
from ctrlpad import agent, config, levels, pad  # noqa: E402

r = random.Random(7)


def write(name, cases):
    with open(HERE / "recorded" / f"{name}.jsonl", "w") as f:
        for case in cases:
            f.write(json.dumps(case, separators=(",", ":")) + "\n")
    print(name, len(cases))


def stroke():
    kind, n, s = r.randrange(7), r.randint(2, 60), r.uniform(1, 90)
    x, y = r.uniform(0, 100), r.uniform(0, 60)
    if kind == 0:
        pts = [(math.cos(i / n * math.tau), math.sin(i / n * math.tau)) for i in range(n + 1)]
    elif kind == 1:
        pts = [(0, .55), (.35, .9), (1, 0)]
    elif kind == 2:
        pts = [(i, i % 2) for i in range(n)]
    elif kind == 3:
        pts = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]
    elif kind == 4:
        pts = [(0, 0)]
        for _ in range(n):
            pts.append((pts[-1][0] + r.gauss(0, .1), pts[-1][1] + r.gauss(0, .1)))
    elif kind == 5:
        pts = [(0, 0), (1, 1)]
    else:
        pts = [(0, 0), (0, 0), (1, 0), (1, 0), (0, 0)]
    if r.random() < .3:
        pts = pts[::-1]
    return [(round(x + s * (a + r.gauss(0, .02)), 3), round(y + s * (b + r.gauss(0, .02)), 3)) for a, b in pts]


AWKWARD = [[], [(3, 4)], [(1, 1), (1, 1)], [(0, 0), (5, 0)], [(0, 0), (5, 0), (0, 0)], [(0, 0), (0, 7)]]


def shapes():
    """[stroke, its normalised points, shapes to choose from, index of the match or null]"""
    known = [n for n in (pad.normalise(stroke()) for _ in range(12)) if n]
    known += [s["points"] for s in config.defaults()["shapes"]]
    cases = [known]
    for path in AWKWARD + [stroke() for _ in range(300)]:
        options = r.sample(range(len(known)), r.randint(0, 6))
        found = pad.match(path, [{"points": known[i], "i": i} for i in options])
        cases.append([path, pad.normalise(path), options, found and options.index(found["i"])])
    return cases


def some_config():
    return config.clean({
        "edges": {e: r.choice(list(config.EDGE_ACTIONS)) for e in ("left", "right", "bottom")},
        "buttons": [{"do": r.choice(list(config.ACTIONS))} for _ in range(r.randrange(7))],
        "shapes": r.choice([None, []]),
    })


def touches():
    """One pad through many touches: [settings, w, h, steps], a step being [call, x, y, result, zone, button]."""
    cases = []
    for _ in range(60):
        cfg, w, h = some_config(), round(r.uniform(60, 160), 1), round(r.uniform(40, 100), 1)
        p, steps = pad.Pad(cfg, w, h), []
        for _ in range(12):
            x, y = r.random(), r.random()
            speed = r.choice([.002, .01, .05])
            for i in range(r.randint(1, 25)):
                call = "down" if i == 0 and r.random() < .97 else "move"
                steps.append([call, x, y, getattr(p, call)(x, y), p.zone, p.button])
                x, y = (round(min(max(v + r.gauss(0, speed), 0), 1), 4) for v in (x, y))
            if r.random() < .9:
                steps.append(["up", 0, 0, p.up(), p.zone, p.button])
            elif r.random() < .5:
                p.clear()
                steps.append(["clear", 0, 0, None, p.zone, p.button])
        cases.append([{k: cfg[k] for k in ("edges", "buttons")}, w, h, steps])
    return cases


ODD = [None, True, False, 0, 1, -3, 2.5, "", "KEY_LEFTALT", "KEY_A", "volume", "off", "mute", [], {}, [1],
       {"left": "off"}, "é🎵 نام", [[]]]


def item():
    i = {"name": r.choice(["Mute", "", "آواز 🎵", 5, None, 2.5]), "do": r.choice([*config.ACTIONS, "nope", None, 3, ["mute"]]),
         "command": r.choice(["", "echo hi", None, 7, 'ls "x"'])}
    k = r.random()
    if k < .5:
        i["points"] = [[round(r.uniform(-1, 1), 2), round(r.uniform(-1, 1), 2)] for _ in range(32)]
    if k < .1:
        i["points"][r.randrange(32)] = r.choice([[1], [1, 2, 3], None, 5, ["x", 1], [None, 1]])
    elif k < .15:
        i["points"].pop()
    elif k < .2:
        i["points"] = r.choice(ODD)
    return {key: v for key, v in i.items() if r.random() > .08}


def files():
    """[what a settings file says, what it means]"""
    raws = [{}, config.defaults()]
    for v in ODD:
        # The Python version crashes on a list or an object as the key.
        raws += [{name: v} for name in ("key", "map", "edges", "buttons", "shapes") if name != "key" or not isinstance(v, (list, dict))]
        raws += [{"edges": {"left": v, "right": "off", "top": "volume"}}, {"buttons": [v]}, {"shapes": [v, item()]}]
    for _ in range(200):
        raw = {"key": r.choice([*config.KEYS, "KEY_A"]), "map": r.random() < .5, "extra": 1,
               "edges": {e: r.choice([*config.EDGE_ACTIONS, "x", 1]) for e in ("left", "right", "bottom", "top")},
               "buttons": [item() for _ in range(r.randrange(9))], "shapes": [item() for _ in range(r.randrange(4))]}
        raws.append({key: v for key, v in raw.items() if r.random() > .1})
    return [[raw, config.clean(raw)] for raw in raws]


class Sent(levels.Levels):
    """Levels as in ctrlpad/system.py, but what it would send ends up in a list."""

    def __init__(self):
        super().__init__()
        self.out, self.idle = [], True

    def _unmute(self):
        self.out.append(["unmute"])

    def _flush(self):
        self.timer.stop()
        if abs(self._seek) >= 1:
            seconds, self._seek = self._seek, 0.0
            self.out.append(["seek", int(seconds * 1e6)])
        for name, idle in (("brightness", True), ("volume", self.idle)):
            level = self.level[name]
            if idle and level is not None and level != self._sent.get(name):
                self._sent[name] = level
                self.out.append([name, level])


def slides():
    """[known levels, muted, steps], a step being [call, argument, change, sent, volume, brightness, skipped, muted]."""
    cases = []
    for _ in range(80):
        s = Sent()
        for name in ("volume", "brightness"):
            s.level[name] = s._sent[name] = r.choice([None, 0.0, 0.01, 0.5, 1.0, 1.3, round(r.random(), 2)])
        s.muted = r.random() < .5
        start, steps = [dict(s.level), s.muted], []
        for _ in range(40):
            call, arg, change = r.choice(["slide"] * 6 + ["flush"] * 3 + ["skip"]), None, 0.0
            if call == "slide":
                arg, change = r.choice(["volume", "brightness", "seek"]), round(r.gauss(0, .1), 4)
                s.slide(arg, change)
            elif call == "skip":
                arg = r.random() < .5
                s.skip(arg)
            else:
                arg = s.idle = r.random() < .8
                s._flush()
                s.idle = True
            steps.append([call, arg, change, s.out, s.level["volume"], s.level["brightness"], s.skipped, s.muted])
            s.out = []
        cases.append([*start, steps])
    return cases


def captions():
    """[settings, one or two finger positions, note, volume, brightness, skipped, caption]"""
    class Fake:
        skip_text, caption = agent.Agent.skip_text, agent.Agent.caption

    cases = []
    for _ in range(400):
        a = Fake()
        a.cfg, a.note = some_config(), r.choice(["", "", "No matching shape"])
        if r.random() < .5:
            a.cfg["shapes"] = config.defaults()["shapes"]
        a.pad, a.system = pad.Pad(a.cfg, 100, 60), Sent()
        value = lambda: r.choice([None, 0.0, 0.005, 0.015, 0.125, 0.455, 1.0, 1.3, r.random()])  # noqa: E731
        a.system.level = {"volume": value(), "brightness": value()}
        a.system.skipped = r.choice([0.0, 0.4, -0.4, 0.5, 1.5, -2.5, 10, -10, r.uniform(-90, 90)])
        points = [[round(r.random(), 3), round(r.random(), 3)] for _ in range(r.randrange(3))]
        for point, call in zip(points, (a.pad.down, a.pad.move)):
            call(*point)
        cfg = {"edges": a.cfg["edges"], "buttons": a.cfg["buttons"], "shapes": bool(a.cfg["shapes"])}
        cases.append([cfg, points, a.note, *a.system.level.values(), a.system.skipped, a.caption()])
    return cases


if __name__ == "__main__":
    from PyQt6.QtWidgets import QApplication

    assert config.on_kde(), "run it as written at the top"
    app = QApplication([])
    os.makedirs(HERE / "recorded", exist_ok=True)
    for made in (shapes, touches, files, slides, captions):
        write(made.__name__, made())

# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns finger positions into what the user meant. No Qt, no devices, no I/O.

Positions come in as fractions of the pad (0..1, origin top left); distances are in mm.
"""
import math

SIDE, TOP, BOTTOM = 0.15, 0.22, 0.20  # zone sizes, as fractions of the pad
TAP_MM = 3.0  # less travel than this is a tap, more is a slide
SHAPE_MM = 15.0  # shorter strokes are too small to be a drawn shape
POINTS = 32
MATCH = 0.11  # largest average distance (shape size = 1) that still counts as a match


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def length(points):
    return sum(dist(a, b) for a, b in zip(points, points[1:]))


class Pad:
    """One hold of the key: feed it down/move/up, get back what to do."""

    def __init__(self, cfg, w=100.0, h=60.0):
        self.cfg, self.w, self.h = cfg, w, h
        self.clear()

    def clear(self):
        self.zone = self.pos = None
        self.path = []
        self.sliding = False

    def zone_at(self, x, y):
        edges = self.cfg["edges"]
        if y < TOP and self.cfg["buttons"]:
            return "top"
        if x < SIDE and edges["left"] != "off":
            return "left"
        if x > 1 - SIDE and edges["right"] != "off":
            return "right"
        if y > 1 - BOTTOM and edges["bottom"] != "off":
            return "bottom"
        return "middle"

    @property
    def button(self):
        """Index of the top button under the finger, if any. Sliding off the row cancels."""
        if self.zone != "top" or self.pos[1] > TOP * 1.4:
            return None
        n = len(self.cfg["buttons"])
        return min(int(self.pos[0] * n), n - 1)

    def down(self, x, y):
        self.clear()
        self.pos = (x, y)
        self.zone = self.zone_at(x, y)
        self.path = [(x * self.w, y * self.h)]

    def move(self, x, y):
        """Returns ("slide", edge, change), where a full-length slide adds up to 1."""
        if self.zone is None:
            return None
        old, self.pos = self.pos, (x, y)
        point = (x * self.w, y * self.h)
        if self.zone == "middle":
            if dist(point, self.path[-1]) >= 0.5:
                self.path.append(point)
        elif self.zone != "top":
            if self.sliding:
                if self.zone == "bottom":
                    return "slide", self.zone, (x - old[0]) / (1 - 2 * SIDE)
                return "slide", self.zone, (old[1] - y) / (1 - TOP)
            self.sliding = dist(point, self.path[0]) > TAP_MM
        return None

    def up(self):
        """Returns ("tap", edge, forward), ("button", index), ("shape", path) or None."""
        zone, pos, path, button, sliding = self.zone, self.pos, self.path, self.button, self.sliding
        self.clear()
        if zone == "top":
            return None if button is None else ("button", button)
        if zone == "middle":
            return ("shape", path) if length(path) >= SHAPE_MM else None
        if zone and not sliding:
            return "tap", zone, pos[0] > 0.5 if zone == "bottom" else pos[1] < (1 + TOP) / 2
        return None


# Shape matching: the $P point-cloud recogniser (Vatavu, Anthony, Wobbrock 2012).
# It ignores where a stroke starts and which way it goes, so a circle is a circle.


def normalise(points):
    """Resample to POINTS evenly spaced points, scale to size 1, centre on (0, 0)."""
    points = [tuple(p) for p in points]
    step = length(points) / (POINTS - 1)
    if not step:
        return []
    out, gone, prev = [points[0]], 0.0, points[0]
    for p in points[1:]:
        while (d := dist(prev, p)) and gone + d >= step and len(out) < POINTS:
            t = (step - gone) / d
            prev = (prev[0] + t * (p[0] - prev[0]), prev[1] + t * (p[1] - prev[1]))
            out.append(prev)
            gone = 0.0
        gone += dist(prev, p)
        prev = p
    out += [points[-1]] * (POINTS - len(out))
    xs, ys = [p[0] for p in out], [p[1] for p in out]
    size = max(max(xs) - min(xs), max(ys) - min(ys))
    cx, cy = sum(xs) / POINTS, sum(ys) / POINTS
    return [((x - cx) / size, (y - cy) / size) for x, y in out]


def _cloud_distance(a, b, start):
    free, total, weights = list(b), 0.0, 0.0
    for k in range(POINTS):
        p = a[(start + k) % POINTS]
        q = min(free, key=lambda q: (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2)
        free.remove(q)
        weight = 1 - k / POINTS
        total += weight * dist(p, q)
        weights += weight
    return total / weights


def difference(a, b):
    """How far apart two normalised shapes are. 0 is identical."""
    step = int(POINTS**0.5)
    return min(
        min(_cloud_distance(a, b, i), _cloud_distance(b, a, i)) for i in range(0, POINTS, step)
    )


def match(path, shapes):
    """The entry of `shapes` that `path` looks like, or None."""
    drawn = normalise(path)
    if not drawn:
        return None
    scored = [(difference(drawn, s["points"]), i) for i, s in enumerate(shapes)]
    best = min(scored, default=(1, None))
    return shapes[best[1]] if best[0] <= MATCH else None

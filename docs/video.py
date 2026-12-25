#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes docs/ctrlpad-guide.mp4, demo.gif and settings.png. Run it again after changing how CtrlPad looks.

The map, the gestures and the settings window are the real ones: scripted touches go through the
real app code. Only the laptop around them is drawn here.

    python3 docs/video.py              the whole video (needs ffmpeg)
    python3 docs/video.py 10.5 31      single frames, as PNG files in the current folder
"""
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
scratch = tempfile.TemporaryDirectory()  # deleted when the script ends
TMP = scratch.name
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QPA_PLATFORMTHEME="kde", XDG_CONFIG_HOME=TMP,
                  XDG_CURRENT_DESKTOP="KDE")

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt  # noqa: E402
from PyQt6.QtGui import (QColor, QFont, QIcon, QImage, QLinearGradient, QPainter, QPainterPath,  # noqa: E402
                         QPen, QPixmap)
from PyQt6.QtWidgets import QApplication, QComboBox, QDialogButtonBox  # noqa: E402

from ctrlpad import agent, config, mapview, settings  # noqa: E402
from ctrlpad.pad import BOTTOM, SIDE, TOP  # noqa: E402

W, H, FPS = 1920, 1080, 30
FRAMES, PARTS = 56 * FPS, 6  # rendered in parts, side by side
PAPER, INK, SOFT, LINK = (QColor(c) for c in ("#eef0f3", "#16191d", "#59616c", "#1a76a8"))
DECK, KEY, PAD, EDGE = (QColor(c) for c in ("#2a2e34", "#3b4048", "#363b43", "#4b515b"))
ACCENT, WHITE = QColor("#3daee9"), QColor("#ffffff")

SCREEN = QRectF(800, 58, 960, 540)  # what the laptop shows
TOUCHPAD = QRectF(1030, 754, 500, 280)
KEY_DOWN, KEY_UP, OVERVIEW, BACK = 5.2, 36.4, 32.4, 38.6

STEPS = [  # from, to, title, text
    (3.7, 8.0, "Hold Right Ctrl", "A map appears, showing what each part of the touchpad does."),
    (8.0, 12.6, "Right edge: volume", "Slide up for louder, down for quieter."),
    (12.6, 17.2, "Left edge: brightness", "Slide up to brighten the screen, down to dim it."),
    (17.2, 23.2, "Bottom edge: skip", "Tap to jump 10 seconds. Slide to go further."),
    (23.2, 29.2, "Top row: your buttons", "Touch, slide to the one you want, then lift to press it."),
    (29.2, 35.6, "Middle: draw a shape", "A circle opens your window overview. Any shape can run any action."),
    (35.6, 39.4, "Let go", "It's a normal touchpad again."),
    (39.4, 50.0, "Make it yours", "Open CtrlPad to change what the edges do, add buttons, and record your own shapes."),
]


def ease(u):
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)


def ramp(t, start, length=0.35):
    return ease((t - start) / length)


def between(a, b, u):
    return a + (b - a) * u


def path(*stops):
    """A finger that eases from stop to stop, spending the same time on each leg."""
    def at(u):
        leg = min(int(u * (len(stops) - 1)), len(stops) - 2)
        v = ease(u * (len(stops) - 1) - leg)
        return tuple(between(a, b, v) for a, b in zip(stops[leg], stops[leg + 1]))
    return at


def circle(u):
    angle = -math.pi / 2 + ease(u) * math.tau * 0.98
    return 0.5 + 0.15 * math.cos(angle), 0.51 + 0.25 * math.sin(angle)


TOUCHES = [  # from, to, where the finger is
    (9.0, 11.7, path((0.93, 0.85), (0.93, 0.50))),
    (13.5, 16.4, path((0.07, 0.42), (0.07, 0.88), (0.07, 0.40))),
    (18.3, 18.5, path((0.72, 0.91), (0.72, 0.91))),
    (20.0, 22.3, path((0.28, 0.91), (0.66, 0.91))),
    (24.3, 27.3, path((0.10, 0.11), (0.62, 0.11), (0.62, 0.11))),
    (30.0, 32.2, circle),
    (37.2, 38.5, path((0.62, 0.62), (0.45, 0.42))),
]


class Computer:
    """Stands in for ctrlpad.system.System: same interface, but only this film's laptop changes."""

    class changed:
        connect = staticmethod(lambda slot: None)

    def __init__(self):
        self.level, self.skipped = {"volume": 0.35, "brightness": 0.9}, 0.0
        self.playing, self.position = True, 1080.0

    def refresh(self):
        pass

    def slide(self, what, change):
        if what == "seek":
            self.skipped += change * 60
            self.position += change * 60
        else:
            self.level[what] = min(max(self.level[what] + change, 0.01), 1.0)

    def skip(self, forward):
        self.skipped = 10 if forward else -10
        self.position += self.skipped

    def run(self, item):
        if item["do"] == "play_pause":
            self.playing = not self.playing
        return True


class Film:
    def __init__(self):
        self.computer = Computer()
        self.agent = agent.Agent(self.computer, "/nonexistent")
        self.agent.retry.stop()
        self.finger, self.touching, self.held = (0.5, 0.5), False, False
        self.font = "Inter"
        self.touched, self.result, self.result_at = 0.0, "", -9.0
        self.windows = {}

    # What happens: once per frame, through the app's own handlers

    def step(self, t):
        a = self.agent
        self.computer.position += self.computer.playing / FPS
        if self.held != (KEY_DOWN + 0.15 <= t < KEY_UP):
            self.held = not self.held
            a.on_start(100, 56) if self.held else a.on_end()
        now = next(((t - s) / (e - s), where) for s, e, where in TOUCHES if s <= t < e) if any(
            s <= t < e for s, e, _ in TOUCHES) else None
        if now:
            self.finger = now[1](now[0])
            if self.held:
                (a.on_move if self.touching else a.on_down)(*self.finger)
        elif self.touching and self.held:
            a.on_up()
        self.touching = bool(now)
        if self.touching:
            self.touched = t
        if self.held and t - self.touched < 1.2 and a.caption() not in ("", "Tap or slide", "Draw a shape here"):
            self.result, self.result_at = a.caption(), t

    # What it looks like

    def text(self, p, box, words, size, colour, weight=QFont.Weight.Normal, align=Qt.AlignmentFlag.AlignLeft):
        font = QFont(self.font)
        font.setPixelSize(size)
        font.setWeight(weight)
        p.setFont(font)
        p.setPen(colour)
        p.drawText(box, int(align | Qt.TextFlag.TextWordWrap), words)

    def draw(self, p, t):
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(0, 0, W, H, PAPER)
        self.faded(p, 1 - ramp(t, 3.3), self.opening)
        self.faded(p, ramp(t, 3.6) * (1 - ramp(t, 39.05)), lambda q: self.laptop(q, t))
        self.faded(p, ramp(t, 39.4) * (1 - ramp(t, 49.65)), lambda q: self.settings(q, t))
        self.faded(p, ramp(t, 50.0), self.closing)
        for start, end, title, words in STEPS:
            shown = ramp(t, start) * (1 - ramp(t, end - 0.3, 0.3))
            if shown:
                p.save()
                p.setOpacity(shown)
                p.translate(0, 14 * (1 - ramp(t, start)))
                self.text(p, QRectF(100, 400, 620, 160), title, 52, INK, QFont.Weight.Bold,
                          Qt.AlignmentFlag.AlignBottom)
                self.text(p, QRectF(100, 584, 580, 200), words, 31, SOFT)
                p.restore()
        p.setOpacity(1 - ramp(t, self.result_at + 0.4, 0.3))
        self.text(p, QRectF(100, 730, 620, 80), self.result, 50, LINK, QFont.Weight.DemiBold)
        p.setOpacity(1)

    @staticmethod
    def faded(p, opacity, draw):
        if opacity >= 1:
            draw(p)
        elif opacity > 0:  # as one picture, or things behind other things shine through
            layer = QImage(W, H, QImage.Format.Format_ARGB32_Premultiplied)
            layer.fill(Qt.GlobalColor.transparent)
            q = QPainter(layer)
            q.setRenderHints(p.renderHints())
            q.setTransform(p.transform())
            draw(q)
            q.end()
            p.save()
            p.resetTransform()
            p.setOpacity(opacity)
            p.drawImage(0, 0, layer)
            p.restore()

    def logo(self, p, x, y, size):
        picture = QIcon(str(ROOT / "packaging/ctrlpad.svg")).pixmap(256, 256)
        p.drawPixmap(QRectF(x, y, size, size), picture, QRectF(picture.rect()))

    def opening(self, p):
        centre = Qt.AlignmentFlag.AlignHCenter
        self.logo(p, W / 2 - 90, 270, 180)
        self.text(p, QRectF(0, 470, W, 140), "CtrlPad", 112, INK, QFont.Weight.Bold, centre)
        self.text(p, QRectF(0, 640, W, 60), "Hold a key. Your touchpad becomes a control pad.", 40, SOFT, align=centre)

    def closing(self, p):
        centre = Qt.AlignmentFlag.AlignHCenter
        self.logo(p, W / 2 - 65, 170, 130)
        self.text(p, QRectF(0, 320, W, 110), "Get CtrlPad", 84, INK, QFont.Weight.Bold, centre)
        self.text(p, QRectF(0, 452, W, 50), "1.  Download the .deb file from GitHub Releases, then run:", 32, SOFT, align=centre)
        box = QRectF(W / 2 - 520, 520, 1040, 92)
        mapview.rounded(p, box, INK, 14)
        font = QFont("Hack")
        font.setPixelSize(33)
        p.setFont(font)
        p.setPen(WHITE)
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, "sudo apt install ~/Downloads/ctrlpad_*_all.deb")
        self.text(p, QRectF(0, 644, W, 50), "2.  Open CtrlPad from your app menu.", 32, SOFT, align=centre)
        self.text(p, QRectF(0, 790, W, 60), "github.com/iamahsaniqbal/ctrlpad", 42, LINK, QFont.Weight.DemiBold, centre)
        self.text(p, QRectF(0, 856, W, 50), "Free and open source, for Linux", 30, SOFT, align=centre)

    def laptop(self, p, t):
        mapview.rounded(p, SCREEN.adjusted(-14, -14, 14, 18), QColor("#111316"), 20)
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(SCREEN, 8, 8)
        p.setClipPath(clip)
        p.translate(SCREEN.topLeft())
        self.desktop(p, t)
        p.restore()

        mapview.rounded(p, QRectF(730, 626, 1100, 428), DECK, 22)
        down = KEY_DOWN <= t < KEY_UP
        rows = [(642, 44, [("", 118), *[("", 62)] * 10, ("", 118 + 58)]),
                (692, 50, [("Fn", 62), ("Ctrl", 74), ("", 62), ("Alt", 62), ("", 372), ("Alt", 62), ("", 62),
                           ("Ctrl", 88), ("", 58), ("", 58), ("", 58)])]
        for y, h, keys in rows:
            x = 750
            gap = (1060 - sum(w for _, w in keys)) / (len(keys) - 1)
            for i, (label, w) in enumerate(keys):
                lit = down and h == 50 and i == 7
                box = QRectF(x, y + (2 if lit else 0), w, h)
                if h == 50 and i == 7 and 3.7 < t < KEY_DOWN + 1.2:  # look here
                    pulse = QColor(ACCENT)
                    pulse.setAlphaF(0.35 + 0.35 * math.sin(t * 6) if not lit else 0.5)
                    mapview.rounded(p, box.adjusted(-7, -7, 7, 7), pulse, 13)
                mapview.rounded(p, box, ACCENT if lit else KEY, 8)
                self.text(p, box, label, 17, INK if lit else QColor("#c4cad3"),
                          QFont.Weight.DemiBold, Qt.AlignmentFlag.AlignCenter)
                x += w + gap

        mapview.rounded(p, TOUCHPAD, EDGE, 16)
        mapview.rounded(p, TOUCHPAD.adjusted(2, 2, -2, -2), PAD, 14)
        if self.held and self.touching:  # not on a real touchpad: here to show which part is in use
            zone = {"left": (0, TOP, SIDE, 1), "right": (1 - SIDE, TOP, 1, 1), "top": (0, 0, 1, TOP),
                    "bottom": (SIDE, 1 - BOTTOM, 1 - SIDE, 1), "middle": (SIDE, TOP, 1 - SIDE, 1 - BOTTOM)}
            x0, y0, x1, y1 = zone[self.agent.pad.zone]
            tint = QColor(ACCENT)
            tint.setAlpha(56)
            mapview.rounded(p, QRectF(TOUCHPAD.x() + x0 * TOUCHPAD.width(), TOUCHPAD.y() + y0 * TOUCHPAD.height(),
                                      (x1 - x0) * TOUCHPAD.width(), (y1 - y0) * TOUCHPAD.height()).adjusted(4, 4, -4, -4),
                            tint, 12)
        x, y = TOUCHPAD.x() + self.finger[0] * TOUCHPAD.width(), TOUCHPAD.y() + self.finger[1] * TOUCHPAD.height()
        near = max((min(ramp(t, s - 0.5, 0.4), 1 - ramp(t, e + 0.05, 0.35)) for s, e, _ in TOUCHES), default=0)
        if near > 0:
            if not self.touching:  # hovering in, or lifting off
                nxt = next((w(0) for s, e, w in TOUCHES if s - 0.5 <= t < s), self.finger)
                x, y = TOUCHPAD.x() + nxt[0] * TOUCHPAD.width(), TOUCHPAD.y() + nxt[1] * TOUCHPAD.height()
            size = 21 if self.touching else 21 + 9 * (1 - near) + 5
            halo = QColor(ACCENT)
            halo.setAlphaF(0.45 * near if self.touching else 0.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QPointF(x, y), size + 13, size + 13)
            finger = QColor(WHITE)
            finger.setAlphaF(near * (0.96 if self.touching else 0.5))
            p.setBrush(finger)
            p.drawEllipse(QPointF(x, y), size, size)

    def desktop(self, p, t):
        """The laptop's screen, 960 x 540."""
        sky = QLinearGradient(0, 0, 960, 540)
        sky.setColorAt(0, QColor("#27506b"))
        sky.setColorAt(1, QColor("#16283a"))
        p.fillRect(QRectF(0, 0, 960, 540), sky)
        over = ramp(t, OVERVIEW, 0.5) * (1 - ramp(t, BACK, 0.4))
        p.fillRect(QRectF(0, 0, 960, 540), QColor(10, 14, 18, int(130 * over)))
        for draw, home, grid in (
            (self.notes, QRectF(36, 66, 330, 330), QRectF(48, 130, 262, 262)),
            (self.terminal, QRectF(600, 96, 330, 300), QRectF(690, 145, 230, 209)),
            (self.player, QRectF(170, 18, 620, 236), QRectF(334, 192, 332, 126)),
        ):
            now = QRectF(*(between(a, b, over) for a, b in zip(home.getRect(), grid.getRect())))
            p.save()
            p.translate(now.topLeft())
            p.scale(now.width() / home.width(), now.height() / home.height())
            mapview.rounded(p, QRectF(-3, -1, home.width() + 6, home.height() + 8), QColor(0, 0, 0, 60), 11)
            draw(p, home.width(), home.height())
            p.restore()
        shown = ramp(t, KEY_DOWN + 0.15, 0.15) * (1 - ramp(t, KEY_UP, 0.12)) * (1 - ramp(t, OVERVIEW, 0.3))
        self.faded(p, shown, self.map)
        if t >= 36.8:
            u = self.finger if self.touching or t > 38.4 else (0.62, 0.62)
            at = QPointF(480 + (u[0] - 0.45) * 1500, 250 + (u[1] - 0.42) * 900)
            self.pointer(p, at)
        p.fillRect(QRectF(0, 0, 960, 540), QColor(0, 0, 0, int(205 * (1 - self.computer.level["brightness"]))))

    @staticmethod
    def pointer(p, at, size=1.0):
        arrow = QPainterPath(at)
        for dx, dy in ((0, 24), (6, 18), (10, 27), (14, 25), (10, 16.5), (18, 16.5)):
            arrow.lineTo(at + QPointF(dx, dy) * size)
        arrow.closeSubpath()
        p.setPen(QPen(INK, 1.5 * size))
        p.setBrush(WHITE)
        p.drawPath(arrow)

    def map(self, p):
        a, size = self.agent, (460, 258)
        picture = QPixmap(size[0] * 2, size[1] * 2)
        picture.setDevicePixelRatio(2)
        picture.fill(Qt.GlobalColor.transparent)
        q = QPainter(picture)
        q.setFont(QApplication.font())
        mapview.paint(q, QRectF(0, 0, *size), a.cfg, ACCENT, a.pad, a.system.level, a.caption())
        q.end()
        p.drawPixmap(QRectF(250, 268, *size), picture, QRectF(0, 0, size[0] * 2, size[1] * 2))

    def window(self, p, w, h, title, body):
        mapview.rounded(p, QRectF(0, 0, w, h), QColor(body), 8)
        bar = QPainterPath()
        bar.addRoundedRect(QRectF(0, 0, w, 40), 8, 8)
        p.save()
        p.setClipRect(QRectF(0, 0, w, 26))
        p.fillPath(bar, QColor("#30353c"))
        p.restore()
        self.text(p, QRectF(0, 0, w, 26), title, 13, QColor("#d5dae1"), align=Qt.AlignmentFlag.AlignCenter)

    def notes(self, p, w, h):
        self.window(p, w, h, "Notes", "#f7f7f5")
        for i, part in enumerate((0.55, 0.8, 0.72, 0.4, 0.83, 0.66, 0.5)):
            mapview.rounded(p, QRectF(22, 50 + i * 32, (w - 44) * part, 10), QColor("#c9cdd3"), 5)

    def terminal(self, p, w, h):
        self.window(p, w, h, "Terminal", "#15181c")
        for i, part in enumerate((0.45, 0.7, 0.3, 0.6, 0.5, 0.25)):
            mapview.rounded(p, QRectF(20, 50 + i * 30, (w - 40) * part, 9), QColor("#5a9e7c" if i % 2 else "#67707c"), 4)

    def player(self, p, w, h):
        self.window(p, w, h, "Video player", "#0d0f12")
        view, at = QRectF(0, 26, w, h - 64), self.computer.position
        p.save()
        p.setClipRect(view)
        sky = QLinearGradient(0, 26, 0, h)
        sky.setColorAt(0, QColor("#f0b47a"))
        sky.setColorAt(1, QColor("#c8646a"))
        p.fillRect(view, sky)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffe9c4"))
        p.drawEllipse(QPointF(w * 0.62, 104), 30, 30)
        for speed, base, tall, colour in ((9, 150, 26, "#8d4a62"), (22, 172, 20, "#5b3350"), (48, 192, 14, "#2f2038")):
            hill = QPainterPath(QPointF(0, h))
            for x in range(0, int(w) + 8, 8):
                s = (x + at * speed) / 90
                hill.lineTo(x, base - tall * (math.sin(s) + 0.5 * math.sin(s * 2.3)))
            hill.lineTo(w, h)
            p.fillPath(hill, QColor(colour))
        if not self.computer.playing:
            p.fillRect(view, QColor(0, 0, 0, 90))
            mapview.rounded(p, QRectF(w / 2 - 24, 92, 16, 52), WHITE, 4)
            mapview.rounded(p, QRectF(w / 2 + 8, 92, 16, 52), WHITE, 4)
        p.restore()
        mapview.rounded(p, QRectF(78, h - 22, w - 156, 6), QColor("#3a4048"), 3)
        mapview.rounded(p, QRectF(78, h - 22, (w - 156) * at / 1500, 6), ACCENT, 3)
        for x, seconds in ((12, at), (w - 70, 1500)):
            self.text(p, QRectF(x, h - 30, 60, 22), f"{int(seconds) // 60}:{int(seconds) % 60:02}", 14,
                      QColor("#d5dae1"), align=Qt.AlignmentFlag.AlignCenter)

    # The real settings window, with real changes made to it

    ZIGZAG = [(70, 60), (240, 70), (90, 170), (250, 185)]

    ADD, CHOOSE, DRAW, SAVE = 41.4, 42.7, 44.0, 47.8  # clicks
    WINDOW, DIALOG = QRectF(990, 66, 554, 947), QPointF(1370, 480)

    def prepare(self):
        """Use the real window once, keeping a picture after each step and where to click for the next."""
        Path(TMP, "touchpad").write_text("Elan Touchpad")
        config.RUN_DIR = TMP
        window = settings.Settings(config.defaults())
        window.resize(620, 1060)
        window.show()

        def spot(widget, scale, corner, top):
            return corner + QPointF(widget.mapTo(top, widget.rect().center())) * scale

        scale, corner = self.WINDOW.width() / 620, self.WINDOW.topLeft()
        rows, add = window.lists["buttons"]
        self.windows["start"] = self.photo(window)
        self.spots = [QPointF(1250, 900), spot(add, scale, corner, window)]
        window.add_button()
        self.windows["added"] = self.photo(window)
        self.spots.append(spot(rows.itemAt(rows.count() - 1).widget().findChild(QComboBox), scale, corner, window))
        window.cfg["buttons"].pop()
        window.add("buttons", name="Terminal", do="command", command="konsole")
        self.windows["button"] = self.photo(window)
        self.spots.append(spot(window.lists["shapes"][1], scale, corner, window))

        self.dialog = settings.ShapeDialog(window, list(window.cfg["shapes"]))
        self.dialog.show()
        self.draw_zigzag(1)
        self.photo(self.dialog)
        canvas = self.dialog.canvas
        self.on_canvas = lambda x, y: self.DIALOG + QPointF(canvas.mapTo(self.dialog, QPoint(0, 0))) * 1.24 + QPointF(x, y) * 1.24
        self.spots += [self.on_canvas(*self.ZIGZAG[0]), self.on_canvas(*self.ZIGZAG[-1]),
                       spot(self.dialog.buttons.button(QDialogButtonBox.StandardButton.Save), 1.24, self.DIALOG, self.dialog)]
        window.add("shapes", name="Zigzag", points=self.dialog.points)
        self.windows["shape"] = self.photo(window)

    def settings(self, p, t):
        if not self.windows:
            self.prepare()
        for i in range(12):
            mapview.rounded(p, self.WINDOW.adjusted(-i, 4 - i, i, 10 + i), QColor(22, 25, 29, 7), 12)
        name = [n for n, start in (("start", 0), ("added", self.ADD), ("button", self.CHOOSE), ("shape", self.SAVE))
                if t >= start][-1]
        picture = self.windows[name]
        p.drawPixmap(self.WINDOW, picture, QRectF(picture.rect()))
        if self.DRAW <= t < self.SAVE:
            self.draw_zigzag((t - 45.0) / 1.4)
            self.dialog.name.setText("Zigzag"[: max(0, int((t - 46.5) * 14))])
            picture = self.photo(self.dialog)
            place = QRectF(self.DIALOG.x(), self.DIALOG.y(), picture.width() * 0.62, picture.height() * 0.62)
            for i in range(14):
                mapview.rounded(p, place.adjusted(-i, 4 - i, i, 12 + i), QColor(0, 0, 0, 12), 10)
            p.drawPixmap(place, picture, QRectF(picture.rect()))

        # The mouse: arrives at each spot, a moment before the click
        stops = [(40.3, 41.2), (41.6, 42.5), (42.9, 43.8), (44.2, 44.9), (45.0, 46.4), (46.6, 47.6)]
        at = self.spots[0]
        for (start, end), a, b in zip(stops, self.spots, self.spots[1:]):
            if t >= start:
                at = a + (b - a) * ramp(t, start, end - start)
        if 45.0 <= t < 46.4:
            at = self.on_canvas(*path(*self.ZIGZAG)((t - 45.0) / 1.4))
        for click in (self.ADD, self.CHOOSE, self.DRAW, self.SAVE):
            if click - 0.05 <= t < click + 0.4:
                ring = QColor(ACCENT)
                ring.setAlphaF(1 - ramp(t, click, 0.4))
                p.setPen(QPen(ring, 5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(at, 12 + 26 * ramp(t, click, 0.4), 12 + 26 * ramp(t, click, 0.4))
        self.pointer(p, at, 1.5)

    def draw_zigzag(self, u):
        points = path(*self.ZIGZAG)
        self.dialog.canvas.points = [QPointF(*points(i / 90)) for i in range(int(90 * min(max(u, 0), 1)) + 1)]
        self.dialog.canvas.update()
        self.dialog.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
        if u >= 1:  # as in the app: only a finished shape can be saved
            self.dialog.check()

    @staticmethod
    def photo(widget):
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)  # rows that were replaced
        QApplication.processEvents()
        picture = widget.grab()
        picture.setDevicePixelRatio(1)
        return picture


def encode(*args):
    return ["ffmpeg", "-v", "error", "-y", *args]


def render(first, last, out=None, stills=()):
    """Draw frames first to last. The film always runs from the start, so every part shows the same story."""
    app = QApplication(["ctrlpad"])
    app.setStyle("Breeze")
    film, image = Film(), QImage(W, H, QImage.Format.Format_RGB32)
    encoder = out and subprocess.Popen(
        encode("-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
               "-threads", "2", "-crf", "20", "-pix_fmt", "yuv420p", out), stdin=subprocess.PIPE)
    for frame in range(last):
        t = frame / FPS
        film.step(t)
        if frame < first or stills and not any(abs(t - s) < 0.5 / FPS for s in stills):
            continue
        painter = QPainter(image)
        film.draw(painter, t)
        painter.end()
        if encoder:
            encoder.stdin.write(image.constBits().asstring(image.sizeInBytes()))
        else:
            image.save(f"frame-{t:05.1f}.png")
    if encoder:
        encoder.stdin.close()
        if encoder.wait():
            sys.exit("ffmpeg failed")
    if last == FRAMES and not stills:
        film.windows["shape"].save(str(ROOT / "docs/settings.png"))


def main():
    os.environ["QT_SCALE_FACTOR"] = "2"  # sharp pictures of the settings window
    if sys.argv[1:2] == ["--part"]:
        return render(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4])
    if sys.argv[1:]:
        return render(0, FRAMES, stills=[float(a) for a in sys.argv[1:]])

    cuts = [FRAMES * i // PARTS for i in range(PARTS + 1)]
    names = [f"{TMP}/{i}.mp4" for i in range(PARTS)]
    parts = [subprocess.Popen([sys.executable, __file__, "--part", str(a), str(b), name])
             for a, b, name in zip(cuts, cuts[1:], names)]
    if any([part.wait() for part in parts]):
        sys.exit("a part failed")
    Path(TMP, "list").write_text("".join(f"file '{name}'\n" for name in names))
    video = str(ROOT / "docs/ctrlpad-guide.mp4")
    subprocess.run(encode("-f", "concat", "-safe", "0", "-i", f"{TMP}/list", "-c", "copy", "-movflags", "+faststart",
                          video), check=True)
    # The README's animation: the gestures only, a little faster
    subprocess.run(encode("-ss", "4.4", "-t", "31", "-i", video, "-vf",
                          "setpts=PTS/1.5,fps=12,scale=880:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:"
                          "stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle",
                          str(ROOT / "docs/demo.gif")), check=True)


if __name__ == "__main__":
    main()

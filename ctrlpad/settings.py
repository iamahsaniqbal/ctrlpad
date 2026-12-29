# SPDX-License-Identifier: GPL-3.0-or-later
"""The settings window. Every change is saved at once and the background app picks it up."""
import copy
import os
import sys

from PyQt6.QtCore import QFileInfo, QPointF, QProcess, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon, QPainter, QPainterPath, QPalette, QPen
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileIconProvider, QFormLayout, QFrame,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

from . import config, mapview
from .pad import match, normalise

if config.WINDOWS:
    from . import winput

EDGE_NAMES = {"left": "Left edge", "right": "Right edge", "bottom": "Bottom edge"}


def themed(widget, name):
    """The desktop's icon. If it only has a plain one, that in the colour of the text."""
    if not name or (QIcon.hasThemeIcon(name) and not config.WINDOWS):
        return QIcon.fromTheme(name)
    return QIcon(mapview.icon(name, 16, widget.devicePixelRatioF(), widget.palette().text().color().rgba()))


def combo(choices, current, name):
    box = QComboBox()
    box.setAccessibleName(name)
    for key, (label, icon) in choices.items():
        box.addItem(themed(box, icon), label, key)
    box.setCurrentIndex(max(0, box.findData(current)))
    return box


def action_choices(current=None):
    return {k: v for k, v in config.ACTIONS.items() if config.works_here(k) or k == current}


def stroke(points, box):
    """The path of a normalised shape (centred, size 1) inside a rectangle."""
    size, path = min(box.width(), box.height()) * 0.8, QPainterPath()
    for i, (x, y) in enumerate(points):
        point = box.center() + QPointF(x * size, y * size)
        path.lineTo(point) if i else path.moveTo(point)
    return path


def pen(colour, width):
    return QPen(colour, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


class Preview(QWidget):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.setFixedSize(400, 230)
        self.setAccessibleName("Preview of the control pad")

    def paintEvent(self, _):
        mapview.paint(QPainter(self), QRectF(self.rect()), self.cfg, mapview.accent(self),
                      level={"volume": 0.6, "brightness": 0.8},
                      caption="Draw a shape here" if self.cfg["shapes"] else "")


class Thumbnail(QWidget):
    def __init__(self, points):
        super().__init__()
        self.points = points
        self.setFixedSize(34, 34)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(pen(mapview.accent(self), 2.5))
        p.drawPath(stroke(self.points, QRectF(self.rect())))


class Row(QWidget):
    """One button or shape: its name, what it does, and a remove button."""

    changed, removed = pyqtSignal(), pyqtSignal()

    def __init__(self, item):
        super().__init__()
        self.item = item
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        if "points" in item:
            line.addWidget(Thumbnail(item["points"]))
        self.name = QLineEdit(item["name"], placeholderText="Name", maxLength=24)
        self.name.setAccessibleName("Name")
        self.name.setFixedWidth(130)
        self.do = combo(action_choices(item["do"]), item["do"], "Action")
        self.command = QLineEdit(item["command"], placeholderText="Command, e.g. " + ("notepad" if config.WINDOWS else "konsole"))
        self.command.setAccessibleName("Command")
        self.command.setVisible(item["do"] == "command")
        remove = QToolButton(icon=themed(self, "list-remove"), toolTip="Remove", autoRaise=True)
        remove.setAccessibleName("Remove")
        for widget, stretch in ((self.name, 0), (self.do, 1), (self.command, 2), (remove, 0)):
            line.addWidget(widget, stretch)
        self.name.textEdited.connect(self.store)
        self.command.textEdited.connect(self.store)
        self.do.activated.connect(self.pick)
        remove.clicked.connect(self.removed)

    def pick(self):
        do = self.do.currentData()
        if self.name.text() in ("", config.ACTIONS[self.item["do"]][0]):  # not renamed by hand
            self.name.setText(config.ACTIONS[do][0])
        self.command.setVisible(do == "command")
        if do == "command":
            self.command.setFocus()
        self.store()

    def store(self):
        self.item.update(name=self.name.text(), do=self.do.currentData(), command=self.command.text())
        self.changed.emit()


class Canvas(QFrame):
    drawn = pyqtSignal()

    def __init__(self):
        super().__init__(frameShape=QFrame.Shape.StyledPanel)
        self.setFixedSize(320, 240)
        self.setBackgroundRole(QPalette.ColorRole.Base)
        self.setAutoFillBackground(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName("Drawing area")
        self.points = []

    def mousePressEvent(self, event):
        self.points = [event.position()]
        self.update()

    def mouseMoveEvent(self, event):
        self.points.append(event.position())
        self.update()

    def mouseReleaseEvent(self, _):
        self.drawn.emit()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if len(self.points) < 2:
            p.setPen(self.palette().placeholderText().color())
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Draw one stroke here:\npress, draw, let go")
            return
        path = QPainterPath(self.points[0])
        for point in self.points[1:]:
            path.lineTo(point)
        p.setPen(pen(mapview.accent(self), 4))
        p.drawPath(path)


class ShapeDialog(QDialog):
    def __init__(self, parent, shapes):
        super().__init__(parent)
        self.setWindowTitle("New shape")
        self.shapes, self.points = shapes, []
        self.canvas = Canvas()
        self.canvas.drawn.connect(self.check)
        self.name = QLineEdit(placeholderText="e.g. Circle", maxLength=24)
        self.hint = QLabel(" ", wordWrap=True)
        self.hint.setMinimumHeight(self.hint.fontMetrics().lineSpacing() * 2 + 4)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
        form = QFormLayout()
        form.addRow("Name:", self.name)
        layout = QVBoxLayout(self)
        layout.addWidget(self.canvas, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.hint)
        layout.addLayout(form)
        layout.addWidget(self.buttons)

    def check(self):
        path = [(p.x(), p.y()) for p in self.canvas.points]
        xs, ys = zip(*path)
        big_enough = max(max(xs) - min(xs), max(ys) - min(ys)) >= 40
        self.points = normalise(path) if big_enough else []
        same = match(path, self.shapes) if big_enough else None
        self.hint.setText(
            "Too small. Draw it bigger." if not big_enough
            else f"This looks a lot like “{same['name']}”. CtrlPad may mix them up." if same else " "
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(big_enough)


class Settings(QWidget):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.setWindowTitle("CtrlPad")
        self.preview = Preview(cfg)
        body = QWidget()
        page = QVBoxLayout(body)
        page.setSpacing(14)
        status = QLabel(self.status(), wordWrap=True, textInteractionFlags=Qt.TextInteractionFlag.TextSelectableByMouse)
        QTimer(self, interval=2000, timeout=lambda: status.setText(self.status())).start()
        page.addWidget(status)
        page.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignHCenter)
        page.addLayout(self.basics())
        self.lists = {}
        page.addWidget(self.group("buttons", "Top buttons", "Touch the top of the pad, slide to the button, lift to press.",
                                  "Add button", self.add_button))
        page.addWidget(self.group("shapes", "Shapes", "Draw one in the middle of the pad.",
                                  "Draw a new shape…", self.add_shape))
        page.addStretch()
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        for kind in self.lists:
            self.fill(kind)

    def sizeHint(self):
        return QSize(560, 820)

    def status(self):
        if config.WINDOWS:
            if not winput.touchpad_found():
                return "No Precision Touchpad found on this computer."
            return "Ready." if winput.running() else ("CtrlPad isn't running in the background yet. If this doesn't "
                                                      "change, look in %LOCALAPPDATA%\\ctrlpad\\log.txt")
        try:
            with open(config.RUN_DIR + "/touchpad") as f:
                name = f.read()
            return f"Ready. Using {name}." if name else "No touchpad found on this computer."
        except OSError:
            return "The CtrlPad input service isn't running. Start it with: systemctl start ctrlpad-input"

    def basics(self):
        form = QFormLayout()
        key = combo({k: (v, "") for k, v in config.KEYS.items()}, self.cfg["key"], "Hold key")
        key.activated.connect(lambda: self.set(self.cfg, "key", key.currentData()))
        form.addRow("Hold this key:", key)
        for edge, label in EDGE_NAMES.items():
            box = combo(config.EDGE_ACTIONS, self.cfg["edges"][edge], label)
            box.activated.connect(lambda _, e=edge, b=box: self.set(self.cfg["edges"], e, b.currentData()))
            form.addRow(label + ":", box)
        show = QCheckBox("Show the map on screen while the key is held", checked=self.cfg["map"])
        show.toggled.connect(lambda on: self.set(self.cfg, "map", on))
        form.addRow("", show)
        return form

    def group(self, kind, title, hint, add, slot):
        box = QGroupBox(title)
        layout = QVBoxLayout(box)
        layout.addWidget(QLabel(hint, wordWrap=True))
        rows = QVBoxLayout()
        layout.addLayout(rows)
        button = QPushButton(themed(self, "list-add"), add)
        button.clicked.connect(slot)
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.lists[kind] = rows, button
        return box

    def fill(self, kind):
        rows, button = self.lists[kind]
        while rows.count():
            rows.takeAt(0).widget().deleteLater()
        for item in self.cfg[kind]:
            row = Row(item)
            row.changed.connect(self.save)
            row.removed.connect(lambda k=kind, i=item: self.remove(k, i))
            rows.addWidget(row)
        if kind == "buttons":
            button.setEnabled(len(self.cfg[kind]) < config.MAX_BUTTONS)

    def remove(self, kind, item):
        self.cfg[kind][:] = [i for i in self.cfg[kind] if i is not item]
        self.fill(kind)
        self.save()

    def add(self, kind, **item):
        self.cfg[kind].append({"name": config.ACTIONS["play_pause"][0], "do": "play_pause", "command": ""} | item)
        self.fill(kind)
        self.save()

    def add_button(self):
        self.add("buttons")

    def add_shape(self):
        dialog = ShapeDialog(self, self.cfg["shapes"])
        if dialog.exec():
            self.add("shapes", name=dialog.name.text().strip() or "Shape", points=dialog.points)

    def set(self, where, key, value):
        where[key] = value
        self.save()

    def save(self):
        self.preview.update()
        try:
            config.save(self.cfg)
        except OSError as error:
            QMessageBox.warning(self, "CtrlPad", f"Couldn't save your settings: {error}")


def main():
    app = QApplication(sys.argv[:1])
    app.setApplicationDisplayName("CtrlPad")
    app.setDesktopFileName("ctrlpad")
    mapview.use_fallback_icons()
    app.setWindowIcon(QFileIconProvider().icon(QFileInfo(sys.executable)) if config.WINDOWS
                      else QIcon.fromTheme("ctrlpad"))
    try:
        cfg = config.load()
    except (OSError, ValueError) as error:
        broken = config.path()
        kept = broken.with_suffix(".broken.json")
        os.replace(broken, kept)
        QMessageBox.warning(None, "CtrlPad", f"Your settings file couldn't be read, so CtrlPad is starting fresh.\n"
                                             f"The old file is kept at {kept}\n\n{error}")
        cfg = config.defaults()
    program, *rest = ["ctrlpad", "agent"]
    if config.WINDOWS:
        program, rest = sys.executable, ["agent"] if getattr(sys, "frozen", False) else ["-m", "ctrlpad", "agent"]
    QProcess.startDetached(program, rest)  # does nothing if it's already running
    window = Settings(copy.deepcopy(cfg))
    window.show()
    sys.exit(app.exec())

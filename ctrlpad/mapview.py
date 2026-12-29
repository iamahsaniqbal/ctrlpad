# SPDX-License-Identifier: GPL-3.0-or-later
"""Draws the control pad: used by the on-screen map and by the preview in the settings window."""
from functools import lru_cache

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap

from .config import ACTIONS, EDGE_ACTIONS, WINDOWS
from .pad import BOTTOM, SIDE, TOP

PANEL = QColor(18, 20, 24, 235)
ZONE = QColor(255, 255, 255, 22)
TEXT = QColor(255, 255, 255, 235)
DIM = QColor(255, 255, 255, 170)
GAP = 5
GLYPHS = {  # Windows has no icon themes, but every one has these in its icon font
    "audio-volume-high": "\ue767", "audio-volume-muted": "\ue74f", "brightness-high": "\ue706",
    "media-seek-forward": "\ueb9d", "media-seek-backward": "\ueb9e", "media-playback-start": "\ue768",
    "media-skip-forward": "\ue893", "media-skip-backward": "\ue892", "camera-photo": "\ue722",
    "user-desktop": "\ue7f4", "view-grid": "\ue7c4", "utilities-terminal": "\ue756",
    "list-add": "\ue710", "list-remove": "\ue738",
}


def use_fallback_icons():
    """For desktops without an icon theme of their own, or with an incomplete one."""
    QIcon.setFallbackThemeName("Adwaita")


@lru_cache(maxsize=64)
def icon(name, size, ratio, colour=TEXT.rgba()):
    """A theme icon in one colour, whatever colour the theme drew it in."""
    if WINDOWS:
        return glyph(name, size, ratio, colour)
    found = QIcon.fromTheme(name + "-symbolic", QIcon.fromTheme(name))
    if found.isNull() and name == "brightness-high":
        found = QIcon.fromTheme("display-brightness-symbolic")  # what GNOME calls it
    pixmap = found.pixmap(size, size)
    big = QPixmap(round(size * ratio), round(size * ratio))
    big.fill(Qt.GlobalColor.transparent)
    p = QPainter(big)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.drawPixmap(big.rect(), pixmap)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(big.rect(), QColor.fromRgba(colour))
    p.end()
    big.setDevicePixelRatio(ratio)
    return big


def glyph(name, size, ratio, colour):
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.fill(Qt.GlobalColor.transparent)
    font = QFont(["Segoe Fluent Icons", "Segoe MDL2 Assets"])  # Windows 11, Windows 10
    font.setPixelSize(round(size * ratio * 0.9))
    p = QPainter(pixmap)
    p.setFont(font)
    p.setPen(QColor.fromRgba(colour))
    p.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, GLYPHS[name])
    p.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def accent(widget):
    """The full-strength accent colour: the map never has focus, which would dull it."""
    return widget.palette().color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)


def draw_icon(p, name, centre, size=20):
    if name:
        p.drawPixmap(centre - QPointF(size / 2, size / 2), icon(name, size, p.device().devicePixelRatioF()))


def rounded(p, rect, colour, radius=8):
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawRoundedRect(rect, radius, radius)


def paint(p, area, cfg, accent, pad=None, level=None, caption=""):
    """`pad` is the live Pad (or None for a preview), `level` maps volume/brightness to 0..1."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    rounded(p, area, PANEL, 16)
    area = area.adjusted(GAP, GAP, -GAP, -GAP)
    zone = pad.zone if pad else None
    level = level or {}

    def rect(x0, y0, x1, y1):
        r = QRectF(area.x() + x0 * area.width(), area.y() + y0 * area.height(),
                   (x1 - x0) * area.width(), (y1 - y0) * area.height())
        return r.adjusted(GAP / 2, GAP / 2, -GAP / 2, -GAP / 2)

    def outline(r):
        p.setPen(QPen(accent, 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 8, 8)

    fill = QColor(accent)
    fill.setAlpha(150)
    top = TOP if cfg["buttons"] else 0
    small = p.font()
    small.setPointSizeF(max(7.0, small.pointSizeF() * 0.85))

    for i, item in enumerate(cfg["buttons"]):
        n = len(cfg["buttons"])
        r = rect(i / n, 0, (i + 1) / n, TOP)
        active = zone == "top" and pad.button == i
        rounded(p, r, fill if active else ZONE)
        draw_icon(p, ACTIONS[item["do"]][1], r.center() - QPointF(0, 8))
        p.setFont(small)
        p.setPen(TEXT)
        label = QFontMetricsF(small).elidedText(item["name"], Qt.TextElideMode.ElideRight, r.width() - 6)
        p.drawText(r.adjusted(0, r.height() / 2 + 2, 0, 0), Qt.AlignmentFlag.AlignCenter, label)

    for edge in ("left", "right", "bottom"):
        do = cfg["edges"][edge]
        if do == "off":
            continue
        r = {"left": rect(0, top, SIDE, 1), "right": rect(1 - SIDE, top, 1, 1),
             "bottom": rect(SIDE, 1 - BOTTOM, 1 - SIDE, 1)}[edge]
        rounded(p, r, ZONE)
        value = level.get(do)
        if value is not None:
            clip = QPainterPath()
            clip.addRoundedRect(r, 8, 8)
            p.save()
            p.setClipPath(clip)
            part = min(value, 1.0)
            if edge == "bottom":
                p.fillRect(QRectF(r.x(), r.y(), r.width() * part, r.height()), fill)
            else:
                p.fillRect(QRectF(r.x(), r.bottom() - r.height() * part, r.width(), r.height() * part), fill)
            p.restore()
        if do == "seek" and edge == "bottom":
            draw_icon(p, "media-seek-backward", QPointF(r.x() + 22, r.center().y()))
            draw_icon(p, "media-seek-forward", QPointF(r.right() - 22, r.center().y()))
        elif do == "seek":
            draw_icon(p, "media-seek-forward", QPointF(r.center().x(), r.y() + 18))
            draw_icon(p, "media-seek-backward", QPointF(r.center().x(), r.bottom() - 18))
        elif edge == "bottom":
            draw_icon(p, EDGE_ACTIONS[do][1], QPointF(r.x() + 22, r.center().y()))
        else:
            draw_icon(p, EDGE_ACTIONS[do][1], QPointF(r.center().x(), r.bottom() - 18))
        if zone == edge:
            outline(r)

    middle = rect(SIDE, top, 1 - SIDE, 1 - BOTTOM)
    if zone == "middle" and len(pad.path) > 1:
        trail = QPainterPath()
        for i, (x, y) in enumerate(pad.path):
            point = QPointF(area.x() + x / pad.w * area.width(), area.y() + y / pad.h * area.height())
            trail.lineTo(point) if i else trail.moveTo(point)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(accent, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(trail)
    elif caption:
        p.setPen(DIM if zone is None else TEXT)
        p.drawText(middle, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, caption)

    if pad and pad.pos:
        spot = QPointF(area.x() + pad.pos[0] * area.width(), area.y() + pad.pos[1] * area.height())
        p.setPen(QPen(accent, 2))
        p.setBrush(TEXT)
        p.drawEllipse(spot, 6, 6)

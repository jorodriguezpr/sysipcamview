# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Reusable widgets: video view (digital zoom/pan), audio output, theme, icon."""
from __future__ import annotations

import datetime as dt

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
from PySide6.QtWidgets import QApplication, QWidget


# ====================================================================== icon / theme
def make_icon() -> QIcon:
    pm = QPixmap(256, 256)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#1f6feb"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(8, 8, 240, 240), 48, 48)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(QRectF(40, 84, 130, 96), 18, 18)
    path = QPainterPath()
    path.moveTo(176, 118)
    path.lineTo(220, 92)
    path.lineTo(220, 172)
    path.lineTo(176, 146)
    path.closeSubpath()
    p.drawPath(path)
    p.setBrush(QColor("#1f6feb"))
    p.drawEllipse(QPointF(105, 132), 26, 26)
    p.setBrush(QColor("#ff4d4f"))
    p.drawEllipse(QPointF(62, 106), 9, 9)
    p.end()
    return QIcon(pm)


def apply_dark_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    c = {
        QPalette.ColorRole.Window: "#1e2227", QPalette.ColorRole.WindowText: "#e6e6e6",
        QPalette.ColorRole.Base: "#15181c", QPalette.ColorRole.AlternateBase: "#22262c",
        QPalette.ColorRole.Text: "#e6e6e6", QPalette.ColorRole.Button: "#2a2f36",
        QPalette.ColorRole.ButtonText: "#e6e6e6", QPalette.ColorRole.Highlight: "#1f6feb",
        QPalette.ColorRole.HighlightedText: "#ffffff", QPalette.ColorRole.ToolTipBase: "#2a2f36",
        QPalette.ColorRole.ToolTipText: "#e6e6e6", QPalette.ColorRole.PlaceholderText: "#7d8590",
        QPalette.ColorRole.Link: "#58a6ff", QPalette.ColorRole.LinkVisited: "#a371f7",
    }
    for role, col in c.items():
        pal.setColor(role, QColor(col))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#6b717a"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#6b717a"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor("#6b717a"))
    app.setPalette(pal)
    app.setStyleSheet("""
        QToolBar { spacing: 6px; padding: 4px; border: 0; background: #1a1d22; }
        QToolButton { padding: 5px 9px; border-radius: 6px; }
        QToolButton:hover { background: #2f3540; }
        QToolButton:checked { background: #2d4a6e; }
        QToolButton#rec:checked { background: #8b1d1d; }
        QPushButton#alarmbar { background: #d92d20; color: white; font-size: 20px; font-weight: bold;
                               border: 0; border-radius: 0; }
        QPushButton#alarmbar:hover { background: #f04438; }
        QComboBox { padding: 3px 8px; min-height: 22px; }
        QStatusBar { background: #1a1d22; }
        QStatusBar QLabel { padding: 0 8px; }
        QDockWidget::title { background: #1a1d22; padding: 6px; }
        QListWidget { border: 0; }
        QGroupBox { border: 1px solid #343a42; border-radius: 6px; margin-top: 12px; padding-top: 8px; }
        QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #9fb3c8; }
        QTabWidget::pane { border: 1px solid #343a42; border-radius: 6px; }
    """)


# ====================================================================== audio output
class AudioOut:
    """Live PCM player (push mode). Drops data instead of letting latency grow."""

    _AV_FMT = {QAudioFormat.SampleFormat.Int16: "s16", QAudioFormat.SampleFormat.Float: "flt",
               QAudioFormat.SampleFormat.Int32: "s32", QAudioFormat.SampleFormat.UInt8: "u8"}
    BUFFER_MS = 300

    def __init__(self):
        self.sink: QAudioSink | None = None
        self.io = None
        self.volume = 0.8
        self.target: tuple[int, int, str] | None = None
        self.error = ""

    def start(self) -> tuple[int, int, str] | None:
        self.stop()
        dev = QMediaDevices.defaultAudioOutput()
        if dev.isNull():
            self.error = "No audio output device"
            return None
        fmt = QAudioFormat()
        fmt.setSampleRate(48000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not dev.isFormatSupported(fmt):
            fmt = dev.preferredFormat()
        av_fmt = self._AV_FMT.get(fmt.sampleFormat())
        if av_fmt is None:
            self.error = "Unsupported audio output format"
            return None
        self.sink = QAudioSink(dev, fmt)
        self.sink.setBufferSize(fmt.bytesForDuration(self.BUFFER_MS * 1000))
        self.sink.setVolume(self.volume)
        self.io = self.sink.start()
        self.error = ""
        self.target = (fmt.sampleRate(), fmt.channelCount(), av_fmt)
        return self.target

    def write(self, data: bytes) -> None:
        if self.io is None or self.sink is None:
            return
        if self.sink.bytesFree() < len(data):
            return  # buffer full (camera clock faster than sound card) → drop, keep latency low
        self.io.write(data)

    def set_volume(self, v: float) -> None:
        self.volume = v
        if self.sink:
            self.sink.setVolume(v)

    def stop(self) -> None:
        if self.sink:
            self.sink.stop()
        self.sink, self.io, self.target = None, None, None


# ====================================================================== video view
class VideoView(QWidget):
    """Shows frames with aspect fit, digital zoom (wheel) and pan (drag)."""
    double_clicked = Signal()
    clicked = Signal()
    view_changed = Signal()          # size or zoom changed → new decode size wanted
    context_menu = Signal(object)    # global QPoint

    MAX_ZOOM = 8.0

    def __init__(self, parent=None, compact: bool = False):
        super().__init__(parent)
        self.compact = compact
        self.image: QImage | None = None
        self.title = ""
        self.message = "No camera connected"
        self.recording = False
        self.motion = False
        self.selected = False
        self.show_overlay = True
        self.banner = ""                 # big red alarm banner
        self.native_size: tuple[int, int] | None = None
        self.zoom = 1.0
        self.cx, self.cy = 0.5, 0.5
        self._press = None
        self._dragged = False
        self.setMinimumSize(200 if compact else 320, 112 if compact else 180)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMouseTracking(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self.context_menu.emit(self.mapToGlobal(pos)))
        self._blink = True
        t = QTimer(self)
        t.timeout.connect(self._tick)
        t.start(500)

    # ------------------------------------------------------------ state
    def _tick(self):
        self._blink = not self._blink
        if self.recording or self.motion or self.banner or (self.show_overlay and self.image is not None):
            self.update()

    def set_image(self, img: QImage):
        self.image = img
        self.message = ""
        self.update()

    def set_message(self, msg: str, clear_image: bool = False):
        self.message = msg
        if clear_image:
            self.image = None
        self.update()

    def reset_zoom(self):
        self.zoom, self.cx, self.cy = 1.0, 0.5, 0.5
        self.update()
        self.view_changed.emit()

    def zoom_by(self, factor: float, anchor: QPointF | None = None):
        if self.image is None:
            return
        target = self._target_rect()
        src = self.visible_rect_norm()
        if anchor is None or not target.contains(anchor):
            anchor = target.center()
        # normalized image point under the anchor
        px = src.x() + (anchor.x() - target.x()) / target.width() * src.width()
        py = src.y() + (anchor.y() - target.y()) / target.height() * src.height()
        z = max(1.0, min(self.MAX_ZOOM, self.zoom * factor))
        if z == self.zoom:
            return
        self.zoom = z
        nw = 1.0 / z
        self.cx = px - (anchor.x() - target.x()) / target.width() * nw + nw / 2
        self.cy = py - (anchor.y() - target.y()) / target.height() * nw + nw / 2
        self._clamp()
        self.update()
        self.view_changed.emit()

    def _clamp(self):
        half = 0.5 / self.zoom
        self.cx = min(max(self.cx, half), 1 - half)
        self.cy = min(max(self.cy, half), 1 - half)

    def visible_rect_norm(self) -> QRectF:
        w = 1.0 / self.zoom
        return QRectF(self.cx - w / 2, self.cy - w / 2, w, w)

    def _target_rect(self) -> QRectF:
        if self.image is None:
            return QRectF(self.rect())
        iw, ih = self.image.width(), self.image.height()
        scale = min(self.width() / iw, self.height() / ih)
        w, h = iw * scale, ih * scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def desired_size(self) -> tuple[int, int]:
        """Decode size needed for a sharp picture at the current size and zoom."""
        dpr = self.devicePixelRatioF()
        aspect = 16 / 9
        if self.native_size:
            aspect = self.native_size[0] / self.native_size[1]
        w, h = self.width(), self.height()
        if w / h > aspect:
            w = h * aspect
        else:
            h = w / aspect
        w, h = int(w * dpr * self.zoom), int(h * dpr * self.zoom)
        if self.native_size:
            w, h = min(w, self.native_size[0]), min(h, self.native_size[1])
        return max(w, 64), max(h, 36)

    # ------------------------------------------------------------ paint
    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("black"))
        target = self._target_rect()
        if self.image is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            iw, ih = self.image.width(), self.image.height()
            n = self.visible_rect_norm()
            src = QRectF(n.x() * iw, n.y() * ih, n.width() * iw, n.height() * ih)
            p.drawImage(target, self.image, src)
        f = QFont(self.font())
        f.setPointSize(9 if self.compact else 10)
        f.setBold(True)
        p.setFont(f)
        if self.show_overlay and self.title and self.image is not None:
            text = self.title if self.compact else f"{self.title}   {dt.datetime.now():%Y-%m-%d %H:%M:%S}"
            self._label(p, text, 10, 10)
        elif self.compact and self.title:
            self._label(p, self.title, 10, 10)
        x_right = self.width() - 12
        if self.recording and self._blink:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#ff3b30"))
            p.drawEllipse(QPointF(x_right - 40, 24), 7, 7)
            p.setPen(QColor("#ff3b30"))
            p.drawText(int(x_right - 28), 29, "REC")
        if self.motion:
            self._label(p, "MOTION", int(x_right - 150), 10, QColor(200, 30, 30, 220))
        if self.zoom > 1.0 and self.image is not None:
            self._minimap(p)
        if self.message:
            f.setPointSize(10 if self.compact else 12)
            p.setFont(f)
            p.setPen(QColor("#e6e6e6"))
            r = self.rect().adjusted(16, 0, -16, 0)
            if self.image is not None or self.banner:
                r = QRectF(0, self.height() - 50, self.width(), 34).toRect()
                p.fillRect(r, QColor(0, 0, 0, 150))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
        if self.banner:
            bf = QFont(self.font())
            bf.setPointSize(13 if self.compact else 20)
            bf.setBold(True)
            p.setFont(bf)
            h = 44 if self.compact else 70
            r = QRectF(0, self.height() / 2 - h / 2, self.width(), h)
            p.fillRect(r, QColor(200, 20, 20, 235 if self._blink else 170))
            p.setPen(QColor("white"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.banner)
        border = None
        if self.motion:
            border = QColor("#ff3b30")
        elif self.selected:
            border = QColor("#1f6feb")
        if border is not None:
            p.setPen(QPen(border, 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5))
        p.end()

    def _minimap(self, p: QPainter):
        iw, ih = self.image.width(), self.image.height()
        mw = 140 if not self.compact else 90
        mh = mw * ih / iw
        r = QRectF(self.width() - mw - 12, self.height() - mh - 12, mw, mh)
        p.setOpacity(0.85)
        p.drawImage(r, self.image)
        p.setOpacity(1.0)
        p.setPen(QPen(QColor("#ffffff"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r)
        n = self.visible_rect_norm()
        p.setPen(QPen(QColor("#ffcc00"), 2))
        p.drawRect(QRectF(r.x() + n.x() * mw, r.y() + n.y() * mh, n.width() * mw, n.height() * mh))
        self._label(p, f"{self.zoom:.1f}×", int(r.x()), int(r.y() - 30))

    @staticmethod
    def _label(p: QPainter, text: str, x: int, y: int, bg: QColor | None = None):
        fm = p.fontMetrics()
        r = QRectF(x, y, fm.horizontalAdvance(text) + 16, fm.height() + 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg or QColor(0, 0, 0, 140))
        p.drawRoundedRect(r, 5, 5)
        p.setPen(QColor("white"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)

    # ------------------------------------------------------------ input
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.view_changed.emit()

    def wheelEvent(self, e):
        steps = e.angleDelta().y() / 120.0
        if steps:
            self.zoom_by(1.25 ** steps, e.position())

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = (e.position(), self.cx, self.cy)
            self._dragged = False
            if self.zoom > 1.0:
                self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if not self._press or self.image is None:
            return
        start, cx, cy = self._press
        d = e.position() - start
        if abs(d.x()) + abs(d.y()) > 4:
            self._dragged = True
        if self.zoom > 1.0 and self._dragged:
            t = self._target_rect()
            n = 1.0 / self.zoom
            self.cx = cx - d.x() / t.width() * n
            self.cy = cy - d.y() / t.height() * n
            self._clamp()
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            if self._press and not self._dragged:
                self.clicked.emit()
            self._press = None
            self.unsetCursor()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()

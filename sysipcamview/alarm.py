# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Motion alarm sounds: built-in generated sounds or any audio file, looping until stopped."""
from __future__ import annotations

import math
import os
import struct
import sys
import wave
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from . import config as cfg

RATE = 44100

BUILTIN = {
    "alarm": "Alarm clock (loud beeps)",
    "siren": "Siren",
    "beeps": "Triple beep",
    "chime": "Chime (ding-dong)",
}
SOUND_CHOICES = {"none": "No sound", **BUILTIN, "custom": "Custom sound file…"}


# ---------------------------------------------------------------- sound synthesis
def _tone(freq, secs, vol=0.9, square=False, decay=0.0):
    out = []
    n = int(secs * RATE)
    for i in range(n):
        t = i / RATE
        s = math.sin(2 * math.pi * freq * t)
        if square:
            s = 1.0 if s >= 0 else -1.0
            s *= 0.6
        env = math.exp(-decay * t) if decay else 1.0
        # 5 ms fade in/out to avoid clicks
        edge = min(1.0, i / (0.005 * RATE), (n - i) / (0.005 * RATE))
        out.append(s * vol * env * edge)
    return out


def _silence(secs):
    return [0.0] * int(secs * RATE)


def _sweep(f0, f1, secs, vol=0.9):
    out, phase = [], 0.0
    n = int(secs * RATE)
    for i in range(n):
        f = f0 + (f1 - f0) * i / n
        phase += 2 * math.pi * f / RATE
        edge = min(1.0, i / (0.005 * RATE), (n - i) / (0.005 * RATE))
        out.append(math.sin(phase) * vol * edge)
    return out


def _synth(name: str) -> list[float]:
    if name == "alarm":
        beep = _tone(2400, 0.09, square=True) + _silence(0.06)
        return beep * 4 + _silence(0.45)
    if name == "siren":
        return (_sweep(650, 1500, 0.6) + _sweep(1500, 650, 0.6)) * 2
    if name == "beeps":
        return (_tone(1050, 0.16) + _silence(0.1)) * 3 + _silence(0.5)
    if name == "chime":
        ding = _tone(880, 0.7, 0.8, decay=4.0)
        dong = _tone(659, 1.1, 0.8, decay=3.0)
        return ding + dong + _silence(0.3)
    raise KeyError(name)


def sounds_dir() -> Path:
    d = cfg.config_dir() / "sounds"
    d.mkdir(parents=True, exist_ok=True)
    return d


def builtin_path(name: str) -> Path:
    """Path of a built-in sound, generated on first use."""
    p = sounds_dir() / f"{name}.wav"
    if not p.exists() or p.stat().st_size < 1000:
        samples = _synth(name)
        tmp = p.with_suffix(".tmp")
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, s)) * 32000)) for s in samples))
        os.replace(tmp, p)
    return p


def sound_path(cam: cfg.Camera) -> Path | None:
    if cam.alarm_sound in BUILTIN:
        return builtin_path(cam.alarm_sound)
    if cam.alarm_sound == "custom" and cam.alarm_file and os.path.exists(cam.alarm_file):
        return Path(cam.alarm_file)
    return None


def wake_display() -> None:
    """Turn the monitor back on (resets the display idle timer)."""
    if sys.platform == "win32":
        import ctypes
        ES_DISPLAY_REQUIRED, ES_SYSTEM_REQUIRED = 0x00000002, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED)


def keep_system_awake(on: bool, display: bool = False) -> None:
    """Prevent Windows from sleeping while monitoring (the screen may still turn off, unless display=True: kiosk)."""
    if sys.platform == "win32":
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002
        flags = ES_CONTINUOUS | ((ES_SYSTEM_REQUIRED | (ES_DISPLAY_REQUIRED if display else 0)) if on else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)


# ---------------------------------------------------------------- player
class AlarmPlayer(QObject):
    active_changed = Signal(bool, str)   # playing, camera id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.out = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.out)
        self.player.errorOccurred.connect(self._error)
        self.player.mediaStatusChanged.connect(self._status)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.stop)
        self.cam_id = ""
        self.error = ""
        self._active = False  # own flag: QMediaPlayer's state changes asynchronously

    @property
    def playing(self) -> bool:
        return self._active

    def _set_active(self, on: bool, emit: bool = True):
        changed = on != self._active
        self._active = on
        if changed and emit:
            self.active_changed.emit(on, self.cam_id)

    def play(self, path: Path, volume: int, repeat: bool, max_seconds: int, cam_id: str = "") -> bool:
        self.stop(emit=False)
        self.error = ""
        self.cam_id = cam_id
        self.out.setVolume(max(0.0, min(1.0, volume / 100.0)))
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.setLoops(QMediaPlayer.Loops.Infinite if repeat else 1)
        self.player.play()
        if repeat and max_seconds > 0:
            self._timer.start(max_seconds * 1000)
        self._set_active(True)
        return True

    def stop(self, emit: bool = True):
        self._timer.stop()
        self.player.stop()
        self._set_active(False, emit)

    def _status(self, st):
        if st == QMediaPlayer.MediaStatus.EndOfMedia and self.player.loops() == 1:
            self._timer.stop()
            self._set_active(False)

    def _error(self, _err, msg):
        self.error = msg or "cannot play this file"
        self._timer.stop()
        self._set_active(False)

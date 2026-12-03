# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""One live session per camera: stream worker + motion detection + recording rules.

Recording is wanted when ANY of these is true:
  * manual    — user pressed Record
  * schedule  — a schedule window is active
  * motion    — motion seen within the last `post_seconds` (and camera.motion_record)
Motion recordings include `pre_seconds` of video from before the motion started.
"""
from __future__ import annotations

import datetime as dt
import os
import threading
import time

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtGui import QImage

from . import config as cfg
from .onvif import OnvifClient, OnvifError, PullPoint, motion_state, with_credentials
from .video import StreamWorker

# graveyard keeps stopping QThreads referenced until they finish
_DYING: list[QThread] = []


def _bury(t: QThread) -> None:
    _DYING.append(t)
    t.finished.connect(lambda: _DYING.remove(t) if t in _DYING else None)


def wait_all_threads(ms: int = 3000) -> None:
    deadline = time.monotonic() + ms / 1000
    for t in list(_DYING):
        t.wait(max(1, int((deadline - time.monotonic()) * 1000)))


def sensitivity_threshold(s: int) -> float:
    """% of changed pixels needed to trigger: 1 → 8%, 5 → 2.2%, 10 → 0.42%."""
    s = max(1, min(10, int(s)))
    return 8.0 * (0.72 ** (s - 1))


class OnvifMotion(QThread):
    """Listens to the camera's own motion detector via ONVIF PullPoint."""
    motion = Signal(bool)
    status = Signal(str)

    def __init__(self, cam: cfg.Camera, parent=None):
        super().__init__(parent)
        self.cam = cam
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        while not self._stop.is_set():
            client = OnvifClient(self.cam.host, self.cam.onvif_port, self.cam.user, self.cam.password)
            pp = PullPoint(client)
            try:
                client.sync_time()
                pp.create()
                self.status.emit("ONVIF motion events: listening")
                renew_at = time.monotonic() + 60
                while not self._stop.is_set():
                    for topic, items in pp.pull(2):
                        st = motion_state(topic, items)
                        if st is not None:
                            self.motion.emit(st)
                    if time.monotonic() >= renew_at:
                        pp.renew()
                        renew_at = time.monotonic() + 60
            except OnvifError as e:
                self.status.emit(f"ONVIF motion events unavailable: {e}")
                if self._stop.wait(15):
                    break
            except Exception as e:  # noqa: BLE001
                self.status.emit(f"ONVIF motion events error: {e}")
                if self._stop.wait(15):
                    break
            finally:
                pp.unsubscribe()


class CameraSession(QObject):
    frame_ready = Signal()
    state = Signal(str, str)
    stats = Signal(dict)
    audio_ready = Signal(bytes)
    motion = Signal(bool, str)              # active, source text
    recording = Signal(bool, str, str)      # active, path, reason
    event = Signal(str, str, str)           # kind, text, path

    SW_OFF_DELAY = 3.0
    ONVIF_PULSE = 10.0   # cameras that only send 'true' pulses

    def __init__(self, cam: cfg.Camera, settings: cfg.Settings, parent=None):
        super().__init__(parent)
        self.cam = cam
        self.settings = settings
        self.worker: StreamWorker | None = None
        self.onvif: OnvifMotion | None = None
        self.stream_index: int | None = None
        # SysAiBrain (sab.py): set by the main window before apply_settings()
        self.sab_only = False      # connected only for SysAiBrain: no recording, no alarm / notification on this PC
        self.sab_watch = False     # home monitoring: motion detection on even if this camera's detection is off
        self.keep_frames = False   # decode pictures although nothing is shown (snapshots / live view)
        self.display_size: tuple[int, int] | None = None
        self.audio_target = None
        # recording wants
        self.manual = False
        self.schedule_active = False
        self.motion_until = 0.0
        self.rec_path = ""
        self.rec_reason = ""
        self._rec_requested = False
        # motion state
        self.motion_active = False
        self._sw_hits = 0
        self._sw_last = 0.0
        self._onvif_on = False
        self._onvif_until = 0.0
        self._motion_started = 0.0
        self.last_state = ("idle", "")
        self.last_stats: dict = {}
        self.last_level = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(500)

    # ------------------------------------------------------------ lifecycle
    @property
    def running(self) -> bool:
        return self.worker is not None

    def start(self, stream_index: int) -> None:
        stream_index = max(0, min(stream_index, len(self.cam.streams) - 1))
        if self.worker and self.stream_index == stream_index:
            return
        self._stop_worker()
        if not self.cam.streams:
            return
        self.stream_index = stream_index
        url = with_credentials(self.cam.streams[stream_index].uri, self.cam.user, self.cam.password)
        w = StreamWorker(url)
        w.display_size = self.display_size
        w.set_audio_target(self.audio_target)
        w.frame_ready.connect(self.frame_ready)
        w.state.connect(self._on_state)
        w.stats.connect(self._on_stats)
        w.audio_ready.connect(self.audio_ready)
        w.motion_level.connect(self._on_level)
        w.rec_started.connect(self._on_rec_started)
        w.rec_stopped.connect(self._on_rec_stopped)
        w.rec_error.connect(lambda e: self.event.emit("error", e, ""))
        self.worker = w
        self._rec_requested = False
        self.apply_settings()
        w.start()

    def stop(self) -> None:
        self._stop_worker()
        self._stop_onvif()
        self.stream_index = None
        self._set_motion(False, "")

    def _stop_worker(self) -> None:
        w, self.worker = self.worker, None
        if w is None:
            return
        for sig in (w.frame_ready, w.state, w.stats, w.audio_ready, w.motion_level,
                    w.rec_started, w.rec_stopped, w.rec_error):
            try:
                sig.disconnect()
            except (RuntimeError, TypeError):
                pass
        # stopped files are still reported to the UI
        w.rec_stopped.connect(self._on_rec_stopped)
        w.stop()
        _bury(w)
        self._rec_requested = False
        self.last_state = ("stopped", "Stopped")
        self.last_stats = {}

    def _stop_onvif(self) -> None:
        o, self.onvif = self.onvif, None
        if o:
            try:
                o.motion.disconnect()
                o.status.disconnect()
            except (RuntimeError, TypeError):
                pass
            o.stop()
            _bury(o)
        self._onvif_on = False

    def apply_settings(self) -> None:
        """Re-read camera/global settings (motion source, pre-buffer...)."""
        src = self.cam.motion_source
        if self.sab_watch and src == "off":
            src = "software"
        w = self.worker
        if w:
            w.motion_enabled = src in ("software", "both")
            w.keep_frames = self.keep_frames
            w.prebuffer_seconds = self.settings.pre_seconds if (self.cam.motion_record and src != "off" and not self.sab_only) else 0
        want_onvif = self.worker is not None and src in ("onvif", "both")
        if want_onvif and self.onvif is None:
            self.onvif = OnvifMotion(self.cam)
            self.onvif.motion.connect(self._on_onvif)
            self.onvif.status.connect(lambda m: self.event.emit("info", m, ""))
            self.onvif.start()
        elif not want_onvif and self.onvif is not None:
            self._stop_onvif()

    # ------------------------------------------------------------ UI hooks
    def set_display(self, size: tuple[int, int] | None) -> None:
        self.display_size = size
        if self.worker:
            self.worker.display_size = size

    def set_audio(self, target) -> None:
        self.audio_target = target
        if self.worker:
            self.worker.set_audio_target(target)

    def latest(self) -> QImage | None:
        return self.worker.latest() if self.worker else None

    def snapshot(self) -> QImage | None:
        return self.worker.snapshot() if self.worker else None

    def set_manual(self, on: bool) -> None:
        self.manual = on
        self._apply_recording()

    def set_schedule(self, on: bool) -> None:
        if on != self.schedule_active:
            self.schedule_active = on
            self.event.emit("schedule", f"Scheduled recording {'started' if on else 'ended'}", "")
            self._apply_recording()

    @property
    def is_recording(self) -> bool:
        return bool(self.rec_path)

    # ------------------------------------------------------------ motion
    def _on_level(self, level: float) -> None:
        self.last_level = level
        if level >= sensitivity_threshold(self.cam.motion_sensitivity):
            self._sw_hits += 1
            if self._sw_hits >= 2:  # two consecutive samples (~0.4 s) → real motion, not noise
                self._sw_last = time.monotonic()
                if not self.motion_active:
                    self._set_motion(True, f"software, {level:.1f}% of image changed")
        else:
            self._sw_hits = 0

    def _on_onvif(self, on: bool) -> None:
        self._onvif_on = on
        self._onvif_until = time.monotonic() + self.ONVIF_PULSE if on else 0.0
        if on and not self.motion_active:
            self._set_motion(True, "camera detector (ONVIF)")

    def _tick(self) -> None:
        now = time.monotonic()
        if self._onvif_on and now > self._onvif_until:
            self._onvif_on = False
        sw = now - self._sw_last < self.SW_OFF_DELAY
        active = sw or self._onvif_on
        if active:
            self.motion_until = now + self.settings.post_seconds
        elif self.motion_active:
            self._set_motion(False, "")
        self._apply_recording()

    def _set_motion(self, on: bool, source: str) -> None:
        if on == self.motion_active:
            return
        self.motion_active = on
        now = time.monotonic()
        if on:
            self._motion_started = now
            self.motion_until = now + self.settings.post_seconds
            self.event.emit("motion", f"Motion detected ({source})", "")
        else:
            secs = now - self._motion_started
            self.event.emit("motion_end", f"Motion ended after {secs:.0f}s", "")
        self.motion.emit(on, source)

    # ------------------------------------------------------------ recording
    def _wanted_reason(self) -> str:
        if self.manual:
            return "manual"
        if self.schedule_active:
            return "schedule"
        if (self.cam.motion_record and self.cam.motion_source != "off" and not self.sab_only
                and time.monotonic() < self.motion_until):
            return "motion"
        return ""

    def _apply_recording(self) -> None:
        w = self.worker
        if not w:
            return
        reason = self._wanted_reason()
        if reason and not self._rec_requested:
            self._rec_requested = True
            self.rec_reason = reason
            seg = max(1, int(self.settings.segment_minutes)) * 60
            w.start_recording(lambda r=reason: self._next_name(r), use_prebuffer=(reason == "motion"),
                              segment_seconds=seg)
        elif not reason and self._rec_requested:
            self._rec_requested = False
            w.stop_recording()
        elif reason and reason != self.rec_reason and self._rec_requested:
            self.rec_reason = reason  # e.g. motion recording continued by manual → keep same file

    def _next_name(self, reason: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in self.cam.name) or "camera"
        d = self.settings.recordings
        return os.path.join(str(d), f"{safe}_{dt.datetime.now():%Y%m%d_%H%M%S}_{reason}")

    def _on_rec_started(self, path: str) -> None:
        self.rec_path = path
        self.recording.emit(True, path, self.rec_reason)
        self.event.emit("rec_start", f"Recording started ({self.rec_reason})", path)

    def _on_rec_stopped(self, path: str) -> None:
        if path == self.rec_path:
            self.rec_path = ""
        self.recording.emit(bool(self.rec_path), path, self.rec_reason)
        self.event.emit("rec_saved", f"Recording saved: {os.path.basename(path)}", path)

    # ------------------------------------------------------------ worker state
    def _on_state(self, state: str, msg: str) -> None:
        self.last_state = (state, msg)
        if state in ("error", "reconnecting"):
            self.event.emit("error" if state == "error" else "info", msg, "")
        self.state.emit(state, msg)

    def _on_stats(self, s: dict) -> None:
        self.last_stats = s
        self.stats.emit(s)

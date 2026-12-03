# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""RTSP reader thread.

* decodes video with PyAV (FFmpeg); converts to RGB only at the size the UI needs
* live audio (resampled PCM)
* software motion detection (frame difference on a tiny grayscale image)
* recording without re-encoding to .mkv / .mov, with a pre-event ring buffer
  (motion recordings start a few seconds BEFORE the motion) and segment splitting
* auto-reconnect with backoff
"""
from __future__ import annotations

import collections
import os
import sys
import threading
import time
from typing import Callable

import av
import numpy as np
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from .onvif import mask_credentials

_LAYOUTS = {1: "mono", 2: "stereo", 3: "2.1", 4: "quad", 6: "5.1", 8: "7.1"}

RTSP_OPTIONS = {
    "rtsp_transport": "tcp",   # reliable over Wi-Fi, no UDP packet loss artifacts
    "fflags": "nobuffer",
    "flags": "low_delay",
    "max_delay": "500000",
    "analyzeduration": "1000000",
    "probesize": "500000",
}

MOTION_W, MOTION_H = 96, 54
MOTION_INTERVAL = 0.2        # seconds between motion samples
MOTION_MASK_TOP = 0.12       # ignore the top strip (camera's on-screen clock)


def frame_to_qimage(frame, size: tuple[int, int] | None = None) -> QImage:
    if size and (size[0] < frame.width or size[1] < frame.height):
        frame = frame.reformat(width=size[0] & ~1, height=size[1] & ~1, format="rgb24")
    arr = np.ascontiguousarray(frame.to_ndarray(format="rgb24"))  # scaled frames can have row padding
    h, w, _ = arr.shape
    return QImage(arr.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


class StreamWorker(QThread):
    frame_ready = Signal()                 # pull the image with latest()
    state = Signal(str, str)               # state, message
    stats = Signal(dict)
    audio_ready = Signal(bytes)            # PCM in the format set by set_audio_target()
    motion_level = Signal(float)           # % of changed pixels (software detector)
    rec_started = Signal(str)              # file path (emitted for every segment)
    rec_stopped = Signal(str)              # file path
    rec_error = Signal(str)

    def __init__(self, url: str, parent=None):
        super().__init__(parent)
        self.url = url
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._latest: QImage | None = None
        self._last_frame = None           # av.VideoFrame, for full-resolution snapshots
        self.last_frame_at = 0.0          # time.monotonic() of _last_frame
        # what the UI wants
        self.display_size: tuple[int, int] | None = (1920, 1080)  # None = not shown
        self.motion_enabled = False
        self.keep_frames = False          # decode even when not shown (SysAiBrain snapshots / live view)
        self.prebuffer_seconds = 0
        self.audio_target: tuple[int, int, str] | None = None
        # audio
        self._resampler = None
        self._resampler_key = None
        self._audio_error_logged = False
        # recording
        self._rec_request: tuple[Callable[[], str], bool, int] | None = None
        self._rec_stop = False
        self._out = None
        self._out_path = ""
        self._out_map: dict = {}
        self._rec_t0 = 0.0
        self._seg_started = 0.0
        self._seg_seconds = 0
        self._name_fn: Callable[[], str] | None = None
        self._gops: collections.deque[list] = collections.deque()
        self._aus = None
        # motion
        self._motion_prev = None
        self._motion_next = 0.0

    # ---------------------------------------------------------- UI side
    def latest(self) -> QImage | None:
        with self._lock:
            img, self._latest = self._latest, None
        return img

    def snapshot(self) -> QImage | None:
        """Full-resolution copy of the last decoded frame."""
        f = self._last_frame
        return frame_to_qimage(f) if f is not None else None

    def stop(self) -> None:
        self._stop.set()

    def set_audio_target(self, target: tuple[int, int, str] | None) -> None:
        """Enable live audio decoding (rate, channels, 's16'|'flt'|...), or None to disable."""
        self.audio_target = target

    def start_recording(self, name_fn: Callable[[], str], use_prebuffer: bool = False, segment_seconds: int = 0) -> None:
        """name_fn() returns a path WITHOUT extension for each new file/segment."""
        self._rec_stop = False
        self._rec_request = (name_fn, use_prebuffer, segment_seconds)

    def stop_recording(self) -> None:
        self._rec_request = None
        self._rec_stop = True

    @property
    def is_recording(self) -> bool:
        return self._out is not None or self._rec_request is not None

    # ---------------------------------------------------------- thread
    def run(self) -> None:
        backoff = 1
        while not self._stop.is_set():
            self.state.emit("connecting", f"Connecting to {mask_credentials(self.url)} …")
            started = time.monotonic()
            try:
                self._session()
            except Exception as e:  # noqa: BLE001 - any FFmpeg/network error → reconnect
                if self._stop.is_set():
                    break
                self.state.emit("error", mask_credentials(str(e))[:240])
            finally:
                self._gops.clear()
                self._motion_prev = None
                keep = self._name_fn if self._out is not None else None
                seg = self._seg_seconds
                self._close_recording()
                if keep and not self._rec_stop and not self._stop.is_set():
                    # resume the recording in a new file after reconnecting
                    self._rec_request = (keep, False, seg)
            if self._stop.is_set():
                break
            if time.monotonic() - started > 30:
                backoff = 1
            self.state.emit("reconnecting", f"Connection lost — retrying in {backoff}s")
            if self._stop.wait(backoff):
                break
            backoff = min(backoff * 2, 15)
        self._close_recording()
        self.state.emit("stopped", "Stopped")

    def _session(self) -> None:
        ct = av.open(self.url, options=RTSP_OPTIONS, timeout=(10.0, 10.0))
        try:
            vs = ct.streams.video[0]
            vs.thread_type = "SLICE"  # frame threading adds several frames of latency
            aus = ct.streams.audio[0] if ct.streams.audio else None
            self._aus = aus
            streams = [vs] + ([aus] if aus else [])
            cc = vs.codec_context
            self.state.emit("playing", f"{cc.name.upper()} {cc.width}x{cc.height}")

            frames = 0
            nbytes = 0
            t_stat = time.monotonic()
            for pkt in ct.demux(*streams):
                if self._stop.is_set():
                    return
                if pkt.size:
                    nbytes += pkt.size
                if pkt.stream is vs:
                    if self.display_size or self.motion_enabled or self.keep_frames:
                        for frame in pkt.decode():
                            frames += 1
                            self._last_frame = frame
                            self.last_frame_at = time.monotonic()
                            if self.display_size:
                                img = frame_to_qimage(frame, self.display_size)
                                with self._lock:
                                    self._latest = img
                                self.frame_ready.emit()
                            if self.motion_enabled:
                                self._motion(frame)
                    elif pkt.is_keyframe:
                        frames += 1
                elif aus is not None and pkt.stream is aus and self.audio_target:
                    self._play_audio(pkt)
                self._record(pkt, vs)

                now = time.monotonic()
                if now - t_stat >= 1.0:
                    dt = now - t_stat
                    self.stats.emit({
                        "fps": frames / dt,
                        "kbps": nbytes * 8 / dt / 1000,
                        "width": cc.width,
                        "height": cc.height,
                        "codec": cc.name,
                        "audio": aus.codec_context.name if aus else "",
                        "decoding": bool(self.display_size or self.motion_enabled or self.keep_frames),
                    })
                    frames, nbytes, t_stat = 0, 0, now
            raise ConnectionError("Stream ended")
        finally:
            ct.close()

    # ---------------------------------------------------------- motion
    def _motion(self, frame) -> None:
        now = time.monotonic()
        if now < self._motion_next:
            return
        self._motion_next = now + MOTION_INTERVAL
        try:
            g = frame.reformat(width=MOTION_W, height=MOTION_H, format="gray").to_ndarray()
        except Exception:  # noqa: BLE001
            return
        g = g[int(MOTION_H * MOTION_MASK_TOP):].astype(np.int16)
        prev, self._motion_prev = self._motion_prev, g
        if prev is None or prev.shape != g.shape:
            return
        diff = np.abs(g - prev)
        # ignore global brightness jumps (IR switch, auto exposure)
        diff = np.abs(diff - int(np.median(diff)))
        changed = float((diff > 22).mean() * 100.0)
        self.motion_level.emit(changed)

    # ---------------------------------------------------------- live audio
    def _play_audio(self, pkt) -> None:
        target = self.audio_target
        if target is None:
            return
        try:
            for frame in pkt.decode():
                if self._resampler_key != target:
                    rate, ch, fmt = target
                    self._resampler = av.AudioResampler(format=fmt, layout=_LAYOUTS.get(ch, "stereo"), rate=rate)
                    self._resampler_key = target
                for out in self._resampler.resample(frame):
                    self.audio_ready.emit(out.to_ndarray().tobytes())
        except Exception as e:  # noqa: BLE001 - a bad audio packet must never stop the video
            if not self._audio_error_logged:
                self._audio_error_logged = True
                print(f"[SysIPCamView] audio decode error: {e!r}", file=sys.stderr)

    # ---------------------------------------------------------- recording
    def _buffer(self, pkt, vs) -> None:
        """Keep the last GOPs covering >= prebuffer_seconds (only while not recording)."""
        if self.prebuffer_seconds <= 0 or pkt.dts is None:
            self._gops.clear()
            return
        if pkt.stream is vs and pkt.is_keyframe:
            self._gops.append([])
        if not self._gops:
            return
        self._gops[-1].append(pkt)
        # drop the oldest GOP while the rest still covers the wanted window
        while len(self._gops) > 2:
            second_start = self._gops[1][0]
            span = float((pkt.dts * pkt.time_base) - (second_start.dts * second_start.time_base))
            if span >= self.prebuffer_seconds:
                self._gops.popleft()
            else:
                break

    def _record(self, pkt, vs) -> None:
        if self._rec_stop:
            self._rec_stop = False
            self._close_recording()
        if self._out is None:
            self._buffer(pkt, vs)

        req = self._rec_request
        if req and self._out is None and pkt.stream is vs and pkt.is_keyframe and pkt.dts is not None:
            name_fn, use_pre, seg = req
            self._rec_request = None
            backlog = [p for g in self._gops for p in g] if use_pre and self._gops else [pkt]
            self._gops.clear()
            if not self._open(name_fn, seg, vs, backlog[0]):
                return
            for p in backlog:
                self._mux(p)
            return
        if self._out is None or pkt.dts is None:
            return
        # segment split on a keyframe
        if (self._seg_seconds and pkt.stream is vs and pkt.is_keyframe
                and time.monotonic() - self._seg_started >= self._seg_seconds):
            name_fn, seg = self._name_fn, self._seg_seconds
            self._close_recording()
            if not self._open(name_fn, seg, vs, pkt):
                return
        self._mux(pkt)

    def _open(self, name_fn, seg, vs, first_pkt) -> bool:
        try:
            out, path = self._open_output(name_fn(), vs, self._aus)
        except Exception as e:  # noqa: BLE001
            self.rec_error.emit(f"Cannot record: {e}")
            return False
        self._out, self._out_path = out, path
        self._name_fn, self._seg_seconds = name_fn, seg
        self._seg_started = time.monotonic()
        self._rec_t0 = float(first_pkt.dts * first_pkt.time_base)
        self.rec_started.emit(path)
        return True

    def _mux(self, pkt) -> None:
        ostream = self._out_map.get(pkt.stream.index)
        if ostream is None or pkt.dts is None:
            return
        tb = pkt.time_base
        shift = int(round(self._rec_t0 / tb))
        dts = pkt.dts - shift
        if dts < 0:
            return
        pts = (pkt.pts if pkt.pts is not None else pkt.dts) - shift
        cp = av.Packet(bytes(pkt))  # copy: never mutate packets still in the ring buffer
        cp.dts, cp.pts = dts, max(pts, dts)
        cp.time_base = tb
        cp.is_keyframe = pkt.is_keyframe
        cp.stream = ostream
        try:
            self._out.mux(cp)
        except Exception:  # noqa: BLE001 - skip a bad packet, keep recording
            pass

    def _open_output(self, base: str, vs, aus):
        """Open a container that can hold the camera's codecs unchanged.

        Matroska first; cameras with G.711 audio (pcm_alaw/mulaw) need QuickTime
        .mov (fragmented, so the file stays playable if the app is killed).
        Falls back to video-only if no container accepts the audio.
        """
        attempts = [("matroska", ".mkv", {}), ("mov", ".mov", {"movflags": "frag_keyframe+empty_moov"})]
        os.makedirs(os.path.dirname(base) or ".", exist_ok=True)
        for with_audio in ((True, False) if aus is not None else (False,)):
            for fmt, ext, opts in attempts:
                path = base + ext
                out = av.open(path, "w", format=fmt, options=opts)
                try:
                    omap = {vs.index: out.add_stream_from_template(vs)}
                    if with_audio:
                        omap[aus.index] = out.add_stream_from_template(aus)
                except ValueError:
                    out.close()
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                    continue
                self._out_map = omap
                return out, path
        raise RuntimeError("no container supports this video codec")

    def _close_recording(self) -> None:
        out, self._out = self._out, None
        if out is not None:
            try:
                out.close()
            except Exception:  # noqa: BLE001
                pass
            self.rec_stopped.emit(self._out_path)

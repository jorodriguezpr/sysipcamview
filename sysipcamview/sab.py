# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""SysAiBrain link: this PC is the family's camera agent.

SysIPCamView talks to the cameras on the home network; SysAiBrain (the family's AI companion, on the internet) never
does. This module only makes OUTGOING HTTPS requests to the SysAiBrain server, so the router needs no changes, and it
sends camera names and pictures only — never camera addresses, users or passwords.

What SysAiBrain can ask for (one long-poll, GET /api/cam-agent/poll):
  * home  — cameras to watch for motion while the family's avatar is in HOME MONITORING mode. On motion this PC sends
            one photo; SysAiBrain checks it for a person and alerts the family's phones.
  * live  — cameras somebody is watching in the SysAiBrain Care app: a small JPEG about every 0.7 s, only while asked.
  * snaps — one snapshot of some cameras, asked from the Care app (in the modes the family owner allowed).
Outside of that this link does nothing with the cameras. Cameras started only for SysAiBrain do not record and do not
sound the alarm on this PC (see CameraSession.sab_only).

Pairing: SysAiBrain → Settings → 📹 IP cameras → "Link a camera PC" shows a one-time code; type it in
Settings → SysAiBrain here. The server gives back a token, kept encrypted with Windows DPAPI like the camera passwords.
"""
from __future__ import annotations

import json
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Signal
from PySide6.QtGui import QImage

from . import APP_NAME, __version__
from . import config as cfg
from .roots import ROOTS_PEM

POLL_TIMEOUT = 40          # the server answers a poll within ~25 s
LIVE_PERIOD = 0.7          # seconds between live frames
LIVE_WIDTH = 640           # live frames are small: phone screen, little data
SNAP_WIDTH = 1280          # snapshots and alert photos
SNAP_WAIT = 12.0           # seconds to wait for a first picture from a camera that was not connected
EVENT_GAP = 15.0           # at most one motion photo per camera every 15 s (the server has its own limits too)
EVENT_REPEAT = 45.0        # while motion goes on, another photo every 45 s


def frame_jpeg(frame, max_w: int, quality: int = 75) -> bytes | None:
    """A decoded av.VideoFrame → JPEG bytes, scaled down to max_w (any thread)."""
    try:
        w, h = frame.width, frame.height
        if w > max_w:
            h = max(2, int(h * max_w / w)) & ~1
            w = max_w & ~1
        import numpy as np
        arr = np.ascontiguousarray(frame.reformat(width=w, height=h, format="rgb24").to_ndarray())
        img = QImage(arr.data, arr.shape[1], arr.shape[0], 3 * arr.shape[1], QImage.Format.Format_RGB888)
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        ok = img.save(buf, "JPG", quality)
        buf.close()
        return bytes(data) if ok and data.size() > 100 else None
    except Exception:  # noqa: BLE001 - a bad frame: no picture this time
        return None


def _tls() -> ssl.SSLContext:
    """2.2.1: the Windows certificate store PLUS the roots this app carries (roots.py): a PC whose store does not
    have the Let's Encrypt root yet failed with CERTIFICATE_VERIFY_FAILED. The certificate is always checked."""
    ctx = ssl.create_default_context()
    try:
        ctx.load_verify_locations(cadata=ROOTS_PEM)
    except (ssl.SSLError, ValueError):
        pass
    return ctx


_TLS = _tls()


class SabError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _http(server: str, method: str, path: str, token: str = "", body=None, ctype: str = "application/json",
          timeout: float = 20.0):
    url = server.rstrip("/") + path
    data = None
    headers = {"User-Agent": f"{APP_NAME}/{__version__}", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode() if ctype == "application/json" else body
        headers["Content-Type"] = ctype
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_TLS) as r:
            raw = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        raise SabError(0, f"Cannot reach {server}: {getattr(e, 'reason', e)}") from e
    try:
        j = json.loads(raw.decode() or "{}") if raw else {}
    except ValueError:
        j = {}
    if status >= 400:
        raise SabError(status, (j.get("error") if isinstance(j, dict) else "") or f"HTTP {status}")
    return j


def pair(server: str, code: str, name: str) -> dict:
    """One-time code → {token, agentId, family}. Blocking: call it off the UI thread."""
    server = server.strip().rstrip("/")
    if not server.startswith(("https://", "http://")):
        server = "https://" + server
    return _http(server, "POST", "/api/cam-agent/pair", body={"code": code, "name": name, "version": __version__}) | {"server": server}


def default_name() -> str:
    try:
        return socket.gethostname()[:60] or "Camera PC"
    except OSError:
        return "Camera PC"


class SabLink(QObject):
    """Runs in background threads; tells the main window which cameras SysAiBrain needs (need_changed)."""
    need_changed = Signal()
    status_changed = Signal(str)
    event = Signal(str, str, str)          # camera id, kind, text → the Events panel

    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self._lock = threading.Lock()
        self.home: set[str] = set()
        self.live: set[str] = set()
        self.holds: dict[str, float] = {}     # camera id → until (a snapshot is being taken)
        self.status = "Not linked"
        self.family = ""
        self._v = 0
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._last_event: dict[str, float] = {}

    # ------------------------------------------------------------ main thread
    @property
    def s(self) -> cfg.Settings:
        return self.w.settings

    @property
    def active(self) -> bool:
        return bool(self.s.sab_enabled and self.s.sab_token and self.s.sab_server)

    def wanted(self) -> dict[str, str]:
        """camera id → why SysAiBrain needs it now: 'live' | 'home' | 'snap'."""
        now = time.monotonic()
        with self._lock:
            out = {cid: "snap" for cid, until in self.holds.items() if until > now}
            out.update({cid: "home" for cid in self.home})
            out.update({cid: "live" for cid in self.live})
        return out

    def watching(self, cid: str) -> bool:
        with self._lock:
            return cid in self.home

    def start(self) -> None:
        self.stop()
        if not self.active:
            self._set_status("Off" if self.s.sab_token else "Not linked")
            return
        self._stop = threading.Event()
        self._v = 0
        stop = self._stop
        self._threads = [threading.Thread(target=self._poll_loop, args=(stop,), name="sab-poll", daemon=True),
                         threading.Thread(target=self._tick_loop, args=(stop,), name="sab-tick", daemon=True)]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            changed = bool(self.home or self.live or self.holds)
            self.home.clear()
            self.live.clear()
            self.holds.clear()
        if changed:
            self.need_changed.emit()

    def restart(self) -> None:
        self.start()

    def cameras_changed(self) -> None:
        """the camera list changed in SysIPCamView: tell SysAiBrain (names only)"""
        if self.active:
            threading.Thread(target=self._hello, args=(self._stop,), daemon=True).start()

    def on_motion(self, cid: str, on: bool, source: str) -> None:
        if on and self.active and self.watching(cid):
            self._send_event(cid, source)

    def unlink(self) -> None:
        token, server = self.s.sab_token, self.s.sab_server
        self.stop()
        self.s.sab_token = ""
        self.s.sab_enabled = False
        cfg.save(self.s)
        self._set_status("Not linked")
        if token and server:
            threading.Thread(target=lambda: self._quiet(server, "POST", "/api/cam-agent/unlink", token), daemon=True).start()

    # ------------------------------------------------------------ helpers
    def _set_status(self, text: str) -> None:
        if text != self.status:
            self.status = text
            self.status_changed.emit(text)

    def _call(self, method: str, path: str, body=None, ctype="application/json", timeout=20.0):
        return _http(self.s.sab_server, method, path, self.s.sab_token, body, ctype, timeout)

    @staticmethod
    def _quiet(server, method, path, token):
        try:
            _http(server, method, path, token, timeout=10)
        except SabError:
            pass

    def _cam(self, cid: str) -> cfg.Camera | None:
        return next((c for c in self.s.cameras if c.id == cid), None)

    def _frame(self, cid: str, newer_than: float = 0.0):
        sess = self.w.sessions.get(cid)
        wk = sess.worker if sess else None
        if wk is None or wk._last_frame is None or wk.last_frame_at <= newer_than:
            return None
        return wk._last_frame

    def _hello(self, stop: threading.Event) -> bool:
        cams = [{"id": c.id, "name": c.name, "info": c.info[:80]} for c in self.s.cameras]
        try:
            st = self._call("POST", "/api/cam-agent/hello", {"version": __version__, "name": self.s.sab_name or default_name(), "cameras": cams})
            if not stop.is_set():
                self._apply(st)
            return True
        except SabError as e:
            self._error(e)
            return False

    def _error(self, e: SabError) -> None:
        if e.status == 401:
            self._set_status("Not linked any more — link again with a new code from SysAiBrain")
            self._stop.set()
            with self._lock:
                self.home.clear()
                self.live.clear()
            self.need_changed.emit()
        else:
            self._set_status(f"⚠ {e}")

    # ------------------------------------------------------------ what SysAiBrain wants
    def _apply(self, st: dict) -> None:
        self._v = int(st.get("v") or 0)
        on = bool(st.get("enabled"))
        known = {c.id for c in self.s.cameras}
        home = {c for c in st.get("home") or [] if c in known} if on else set()
        live = {c for c in st.get("live") or [] if c in known} if on else set()
        with self._lock:
            changed = home != self.home or live != self.live
            started = home - self.home
            self.home, self.live = home, live
        mode = {"home": "home monitoring", "elder": "elderly care", "baby": "babysitter", "normal": "normal"}.get(st.get("mode"), "")
        self._set_status(("Linked" + (f" · {mode} mode" if mode else "")) if on else "Linked · cameras switched off in SysAiBrain")
        if changed:
            self.need_changed.emit()
        for cid in started:
            self.event.emit(cid, "info", "SysAiBrain home monitoring: watching for motion")
        for s in st.get("snaps") or [] if on else []:
            for cid in s.get("cams") or []:
                if cid in known:
                    threading.Thread(target=self._snap, args=(str(s.get("id")), cid), daemon=True).start()

    def _poll_loop(self, stop: threading.Event) -> None:
        backoff = 5
        if not self._hello(stop):
            stop.wait(backoff)
        while not stop.is_set():
            try:
                st = self._call("GET", f"/api/cam-agent/poll?v={self._v}", timeout=POLL_TIMEOUT)
                if stop.is_set():
                    break
                self._apply(st)
                backoff = 5
            except SabError as e:
                if stop.is_set():
                    break
                self._error(e)
                if e.status == 401:
                    break
                with self._lock:          # offline: stop what SysAiBrain asked for until it answers again
                    had = bool(self.live)
                    self.live.clear()
                if had:
                    self.need_changed.emit()
                stop.wait(backoff)
                backoff = min(backoff * 2, 60)

    # ------------------------------------------------------------ live frames + motion that goes on
    def _tick_loop(self, stop: threading.Event) -> None:
        while not stop.wait(LIVE_PERIOD):
            with self._lock:
                live, home = list(self.live), list(self.home)
            for cid in live:
                f = self._frame(cid, time.monotonic() - 3)
                if f is None:
                    continue
                jpg = frame_jpeg(f, LIVE_WIDTH, 70)
                if not jpg:
                    continue
                try:
                    r = self._call("POST", f"/api/cam-agent/live/{urllib.parse.quote(cid)}", jpg, "image/jpeg", 10)
                    if not r.get("more"):
                        with self._lock:
                            self.live.discard(cid)
                        self.need_changed.emit()
                except SabError as e:
                    self._error(e)
            now = time.monotonic()
            for cid in home:
                sess = self.w.sessions.get(cid)
                if sess and sess.motion_active and now - self._last_event.get(cid, 0) >= EVENT_REPEAT:
                    self._send_event(cid, "motion goes on")

    # ------------------------------------------------------------ one photo on motion
    def _send_event(self, cid: str, source: str) -> None:
        now = time.monotonic()
        if now - self._last_event.get(cid, -1e9) < EVENT_GAP:
            return
        self._last_event[cid] = now
        threading.Thread(target=self._event_photo, args=(cid, source), daemon=True).start()

    def _event_photo(self, cid: str, source: str) -> None:
        time.sleep(0.6)                      # the person a bit more into the picture
        f = self._frame(cid, time.monotonic() - 2)
        jpg = frame_jpeg(f, SNAP_WIDTH, 80) if f is not None else None
        if not jpg:
            return
        try:
            r = self._call("POST", f"/api/cam-agent/event/{urllib.parse.quote(cid)}?source={urllib.parse.quote(source[:40])}",
                           jpg, "image/jpeg", 60)
            if r.get("sent"):
                self.event.emit(cid, "info", "SysAiBrain: " + ("person seen — alert sent to the family"
                                                               if r.get("person") else "motion — alert sent to the family"))
        except SabError as e:
            self._error(e)

    # ------------------------------------------------------------ a snapshot for the Care app
    def _snap(self, req: str, cid: str) -> None:
        t0 = time.monotonic()
        sess = self.w.sessions.get(cid)
        running = bool(sess and sess.worker and sess.worker._last_frame is not None)
        with self._lock:
            self.holds[cid] = t0 + SNAP_WAIT + 5
        if not running:
            self.need_changed.emit()          # the main window connects the camera
        jpg, err = None, "The camera did not send a picture"
        try:
            # a camera already showing pictures: a frame of the last 1.5 s will do; else the first new one
            newer = t0 - 1.5 if running else t0
            while time.monotonic() - t0 < SNAP_WAIT:
                f = self._frame(cid, newer)
                if f is not None:
                    jpg = frame_jpeg(f, SNAP_WIDTH, 82)
                    if jpg:
                        break
                time.sleep(0.15)
            path = f"/api/cam-agent/snap/{urllib.parse.quote(req)}/{urllib.parse.quote(cid)}"
            if jpg:
                self._call("POST", path, jpg, "image/jpeg", 30)
                self.event.emit(cid, "snapshot", "Snapshot sent to the SysAiBrain Care app")
            else:
                self._call("POST", path + "?error=" + urllib.parse.quote(err), b"", "application/octet-stream", 15)
        except SabError as e:
            if e.status not in (410,):
                self._error(e)
        finally:
            with self._lock:
                self.holds.pop(cid, None)
            self.need_changed.emit()          # disconnect again if only the snapshot needed it

# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Test helper: the REAL SysAiBrain link (sysipcamview/sab.py) with fake cameras instead of RTSP.

Used by SysAiBrain's tests/cams_test.mjs:
    python tests/sab_fake_agent.py <server> <pair-code> [person.mjpeg]

* two cameras: "Front door" (cam1, always connected, like a camera the user monitors) and "Back yard" (cam2, connected
  only while SysAiBrain needs it — like the main window's ensure_sessions() does)
* frames are generated (a moving bar), or a photo from person.mjpeg after the command "person"
* stdin commands: "motion cam1" (the main window's motion signal) · "still cam1" · "person" · "empty" · "quit"
* stdout: JSON lines — {"t":"paired"} {"t":"wanted","w":{…}} {"t":"status","s":…} {"t":"event",…} {"t":"stream","cam":…,"on":…}
The settings file goes to a temporary APPDATA (never the user's real SysIPCamView settings).
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import time

os.environ["APPDATA"] = tempfile.mkdtemp(prefix="sipcv-test-")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import av  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtCore import QObject, Qt  # noqa: E402

from sysipcamview import config as cfg  # noqa: E402
from sysipcamview.sab import SabLink, pair  # noqa: E402

out_lock = threading.Lock()


def say(**kw):
    with out_lock:
        print(json.dumps(kw), flush=True)


class FakeWorker:
    def __init__(self):
        self._last_frame = None
        self.last_frame_at = 0.0


class FakeSession:
    def __init__(self):
        self.worker = None
        self.motion_active = False


class FakeWindow(QObject):
    def __init__(self, server: str):
        super().__init__()
        self.settings = cfg.Settings(cameras=[
            cfg.Camera(name="Front door", host="192.168.77.10", user="admin", password="cam-secret-1", id="cam1", info="Demo camera"),
            cfg.Camera(name="Back yard", host="192.168.77.11", user="admin", password="cam-secret-2", id="cam2"),
        ])
        self.settings.sab_server = server
        self.sessions = {"cam1": FakeSession(), "cam2": FakeSession()}
        self.sessions["cam1"].worker = FakeWorker()       # cam1: always connected
        self.person = None
        self._stop = threading.Event()
        threading.Thread(target=self._frames, daemon=True).start()

    def _frames(self):
        n = 0
        while not self._stop.wait(0.2):
            n += 1
            for cid, sess in self.sessions.items():
                w = sess.worker
                if w is None:
                    continue
                if self.person is not None and cid == "cam1":
                    f = self.person
                else:
                    a = np.full((360, 640, 3), 40, np.uint8)
                    x = (n * 12) % 600
                    a[100:260, x:x + 40] = (220, 200, 60) if cid == "cam1" else (60, 160, 220)
                    f = av.VideoFrame.from_ndarray(a, format="rgb24")
                w._last_frame = f
                w.last_frame_at = time.monotonic()

    def need(self):
        """like MainWindow.ensure_sessions(): cam2 is connected only while SysAiBrain wants it"""
        wanted = link.wanted()
        say(t="wanted", w=wanted)
        s2 = self.sessions["cam2"]
        if "cam2" in wanted and s2.worker is None:
            def connect():
                time.sleep(1.2)                         # an RTSP camera takes a moment to send its first picture
                if "cam2" in link.wanted():
                    s2.worker = FakeWorker()
                    say(t="stream", cam="cam2", on=True)
            threading.Thread(target=connect, daemon=True).start()
        elif "cam2" not in wanted and s2.worker is not None:
            s2.worker = None
            say(t="stream", cam="cam2", on=False)


def load_person(path: str):
    data = open(path, "rb").read()
    a = data.find(b"\xff\xd8")
    b = data.find(b"\xff\xd9", a)
    with av.open(io.BytesIO(data[a:b + 2])) as c:
        return next(c.decode(video=0))


if __name__ == "__main__":
    server, code = sys.argv[1], sys.argv[2]
    person_file = sys.argv[3] if len(sys.argv) > 3 else ""
    win = FakeWindow(server)
    link = SabLink(win)
    link.need_changed.connect(win.need, Qt.ConnectionType.DirectConnection)
    link.status_changed.connect(lambda s: say(t="status", s=s), Qt.ConnectionType.DirectConnection)
    link.event.connect(lambda c, k, x: say(t="event", cam=c, kind=k, text=x), Qt.ConnectionType.DirectConnection)
    try:
        res = pair(server, code, "Test camera PC")
    except Exception as e:  # noqa: BLE001
        say(t="pair_error", error=str(e))
        sys.exit(2)
    win.settings.sab_token, win.settings.sab_enabled, win.settings.sab_server = res["token"], True, res["server"]
    win.settings.sab_name = "Test camera PC"         # as typed in Settings → SysAiBrain
    cfg.save(win.settings)
    saved = open(os.path.join(os.environ["APPDATA"], "SysIPCamView", "config.json"), encoding="utf-8").read()
    say(t="paired", family=res.get("family"), token_in_file_clear=res["token"] in saved,
        dpapi=json.loads(saved).get("sab_token", "").startswith("dpapi:"))
    link.start()
    for line in sys.stdin:
        cmd = line.split()
        if not cmd:
            continue
        if cmd[0] == "quit":
            break
        if cmd[0] == "motion":
            win.sessions[cmd[1]].motion_active = True
            link.on_motion(cmd[1], True, "test motion")
        elif cmd[0] == "still":
            win.sessions[cmd[1]].motion_active = False
        elif cmd[0] == "person":
            win.person = load_person(person_file)
            say(t="person_on")
        elif cmd[0] == "empty":
            win.person = None
        elif cmd[0] == "reset_gap":
            link._last_event.clear()
    link.stop()
    win._stop.set()

# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Smoke test: the main window and Settings (with the SysAiBrain tab) start, apply and close without errors.

Runs offscreen with a temporary APPDATA (never the user's real settings):
    .venv\\Scripts\\python.exe tests\\smoke_gui.py
"""
import os
import sys
import tempfile

os.environ["APPDATA"] = tempfile.mkdtemp(prefix="sipcv-smoke-")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from sysipcamview import config as cfg  # noqa: E402
from sysipcamview.app import MainWindow  # noqa: E402
from sysipcamview.dialogs import SettingsDialog  # noqa: E402

fails = []


def check(name, cond):
    print(("PASS  " if cond else "FAIL  ") + name)
    if not cond:
        fails.append(name)


s = cfg.Settings(cameras=[cfg.Camera(name="Test", host="127.0.0.1", id="t1", monitor=False,
                                     streams=[cfg.Stream("main", "rtsp://127.0.0.1:1/main"), cfg.Stream("sub", "rtsp://127.0.0.1:1/sub")])])
cfg.save(s)
app = QApplication(sys.argv)
w = MainWindow(start_minimized=True)
check("main window starts with the SysAiBrain link", w.sab is not None and w.sab.status == "Not linked")
check("not linked: SysAiBrain needs no camera", w.sab.wanted() == {})
d = SettingsDialog(w.settings, set(), w, sab=w.sab)
check("Settings has the SysAiBrain tab", any(t.tabText(i) == "SysAiBrain" for t in d.findChildren(__import__("PySide6.QtWidgets", fromlist=["QTabWidget"]).QTabWidget) for i in range(t.count())))
d.sab_on.setChecked(True)
d.apply()
check("switching it on without a link keeps it off", w.settings.sab_enabled is False)
d.sab_code.setText("abc")
d._sab_pair()
check("a short code is refused before any network call", "8 letters" in d.sab_status.text())
d.reject()
# a camera needed only by SysAiBrain: sab_only (no recording / alarm), watched, decoding
w.hide()                         # in the tray (offscreen has no tray, so the window opened visible)
app.processEvents()
w.ensure_sessions()
check("hidden, not monitored: the camera is not connected", not w.sessions["t1"].running)
with w.sab._lock:
    w.sab.home.add("t1")
w.ensure_sessions()
sess = w.sessions["t1"]
check("home monitoring starts the camera only for SysAiBrain (no recording, no alarm)", sess.running and sess.sab_only and sess.sab_watch and sess.keep_frames)
check("…on the low-resolution sub-stream", sess.stream_index == 1)
check("…no motion recording for it", sess._wanted_reason() == "")
with w.sab._lock:
    w.sab.home.clear()
w.ensure_sessions()
check("…and stops it when SysAiBrain no longer needs it", not sess.running)
QTimer.singleShot(300, w.quit_app)
app.exec()
print("\nall checks passed" if not fails else f"\n{len(fails)} check(s) failed")
sys.exit(1 if fails else 0)

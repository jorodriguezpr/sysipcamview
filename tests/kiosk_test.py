# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Kiosk mode test (offscreen, temporary APPDATA - never the user's real settings):
    .venv\\Scripts\\python.exe tests\\kiosk_test.py
"""
import os
import sys
import tempfile

os.environ["APPDATA"] = tempfile.mkdtemp(prefix="sipcv-kiosk-")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton  # noqa: E402

from sysipcamview import config as cfg  # noqa: E402
from sysipcamview import dialogs, kiosk  # noqa: E402
from sysipcamview import app as appmod  # noqa: E402

fails = []


def check(name, cond):
    print(("PASS  " if cond else "FAIL  ") + name)
    if not cond:
        fails.append(name)


# ---- PIN hash
h = cfg.hash_pin("2468")
check("PIN is stored as a salted hash, not as text", h.startswith("pbkdf2$") and "2468" not in h)
check("right PIN accepted, wrong refused", cfg.check_pin(h, "2468") and not cfg.check_pin(h, "2469"))
check("two hashes of one PIN differ (salt)", cfg.hash_pin("2468") != h)
check("broken stored value refuses", not cfg.check_pin("junk", "2468") and not cfg.check_pin("", ""))

# ---- watchdog
naps = []
check("watchdog stops when the app signs out (exit 77)",
      kiosk.watchdog([sys.executable, "-c", "import sys; sys.exit(77)"], sleep=naps.append) == 0 and naps == [])
kiosk.watchdog([sys.executable, "-c", "pass"], sleep=naps.append, runs=3)
check("watchdog restarts a closed app, backing off on quick failures", naps == [7, 12, 17])

# ---- the kiosk window
cams = [cfg.Camera(name=n, host="127.0.0.1", id=i, monitor=False,
                   streams=[cfg.Stream("main", "rtsp://127.0.0.1:1/m"), cfg.Stream("sub", "rtsp://127.0.0.1:1/s")])
        for n, i in (("Front", "c1"), ("Back", "c2"))]
cfg.save(cfg.Settings(cameras=cams, autoconnect=False, view_mode="single"))
app = QApplication(sys.argv)
opened = []
appmod.SettingsDialog = type("NoDialog", (), {"__init__": lambda self, *a, **k: opened.append("settings"),
                                              "exec": lambda self: 0})
w = appmod.MainWindow(kiosk=True)
app.processEvents()
check("kiosk starts fullscreen without menu, toolbar or status bar",
      w.isFullScreen() and not w.menuBar().isVisible() and not w.toolbar.isVisible() and not w.statusBar().isVisible())
check("kiosk shows the grid by default", w.settings.view_mode == "grid" and w.stack.currentWidget() is w.grid)
check("kiosk connects every camera even with autoconnect off", not w.paused)
check("kiosk is locked", w.locked)
w.open_settings()
check("locked: Settings does not open", opened == [])
n = len(w.settings.cameras)
w.remove_camera()
check("locked: cameras cannot be removed", len(w.settings.cameras) == n)
w.toggle_play()
check("locked: a camera cannot be disconnected", not w.paused)
w.exit_fullscreen()
check("locked: Esc does not leave fullscreen", w.isFullScreen())
w.close()
app.processEvents()
check("locked: the window cannot be closed", w.isVisible() and not w._really_quit)
w.select_camera("c2")
w.set_view_mode("single", save=False)
w.toggle_fullscreen()                        # = double-click on the enlarged camera
check("double-click on an enlarged camera goes back to the grid", w.settings.view_mode == "grid" and w.isFullScreen())
w.settings.kiosk_view = "c1"
w.enter_kiosk()
check("kiosk can show one chosen camera", w.settings.view_mode == "single" and w.current_id == "c1")
check("the kiosk view is never saved as the normal view", cfg.load().view_mode == "single")

# ---- owner's menu
kiosk.unlock_dialog, real_unlock = (lambda *a: "normal"), kiosk.unlock_dialog
w.kiosk_menu()
check("'Normal window' unlocks until restart", not w.locked and not w.isFullScreen() and w.menuBar().isVisible())
w.open_settings()
check("unlocked: Settings opens", opened == ["settings"])
w.enter_kiosk()
check("'Back to kiosk screen' locks it again", w.locked and w.isFullScreen())
kiosk.unlock_dialog = lambda *a: "settings"
w.kiosk_menu()
check("'Settings' opens Settings, then returns to the locked kiosk", opened == ["settings", "settings"] and w.locked)
kiosk.unlock_dialog = real_unlock

# ---- the real PIN dialog
w.settings.kiosk_pin = cfg.hash_pin("2468")


def type_pin(pin, then=None):
    def go():
        d = QApplication.activeModalWidget()
        if d is None:
            return QTimer.singleShot(50, go)
        e = d.findChild(QLineEdit)
        e.setText(pin)
        e.returnPressed.emit()
        if then:
            then(d)
    QTimer.singleShot(50, go)


seen = {}
type_pin("1111", lambda d: (seen.__setitem__("menu_after_wrong",
                                             any(b.isVisible() for b in d.findChildren(QPushButton) if "Settings" in b.text())),
                            d.reject()))
check("wrong PIN: no menu", kiosk.unlock_dialog(w, w.settings) is None and seen["menu_after_wrong"] is False)


def pick_restart(d):
    b = next(b for b in d.findChildren(QPushButton) if "Restart" in b.text())
    seen["menu_after_right"] = b.isVisible()
    b.click()


type_pin("2468", pick_restart)
check("right PIN: the owner's menu appears and returns the choice",
      kiosk.unlock_dialog(w, w.settings) == "restart" and seen["menu_after_right"])
st = w._kiosk_pin_state
for _ in range(kiosk.MAX_TRIES):
    type_pin("0000", lambda d: d.reject())
    kiosk.unlock_dialog(w, w.settings)
type_pin("2468", lambda d: (seen.__setitem__("locked_out", not any(b.isVisible() for b in d.findChildren(QPushButton)
                                                                   if "Settings" in b.text())), d.reject()))
kiosk.unlock_dialog(w, w.settings)
check(f"{kiosk.MAX_TRIES} wrong PINs lock even the right one for a while", st["until"] > 0 and seen["locked_out"])

# ---- Settings > Kiosk tab
d = dialogs.SettingsDialog(w.settings, set(), w)
check("Settings has a Kiosk tab", any(d.tabs.tabText(i) == "Kiosk" for i in range(d.tabs.count())))
warned = []
dialogs.QMessageBox = None
import PySide6.QtWidgets as qw  # noqa: E402
qw.QMessageBox.warning = staticmethod(lambda *a: warned.append(a[-1]))
d.pin_new.setText("1234")
d.pin_new2.setText("1235")
d.accept()
check("different PINs are refused", warned and "different" in warned[-1] and d.result() == 0)
d.pin_new.setText("12")
d.pin_new2.setText("12")
d.accept()
check("a too-short PIN is refused", "4 characters" in warned[-1])
d.pin_new.setText("9753")
d.pin_new2.setText("9753")
d.kiosk_view.setCurrentIndex(d.kiosk_view.findData("c2"))
d.apply()
check("a new PIN and the kiosk camera are saved", cfg.check_pin(w.settings.kiosk_pin, "9753") and w.settings.kiosk_view == "c2")
d.reject()

# ---- export / import (another Windows user, e.g. the kiosk user)
from sysipcamview import transfer  # noqa: E402
import json  # noqa: E402

src = cfg.Settings(cameras=[cfg.Camera(name="Gate", host="10.0.0.5", user="admin", password="S3cret-gate!", id="g1",
                                       motion_sensitivity=8, alarm_sound="siren",
                                       streams=[cfg.Stream("main", "rtsp://10.0.0.5/main")]),
                            cfg.Camera(name="Yard", host="10.0.0.6", user="", password="", id="y1")],
                   schedules=[cfg.Schedule(camera_id="g1", start="21:00", end="06:00")], kiosk_view="g1")
fx = os.path.join(os.environ["APPDATA"], "cams" + transfer.EXT)
transfer.export_cameras(src, fx, "correct horse")
text = open(fx, encoding="utf-8").read()
check("export file never has a camera password in clear text", "S3cret-gate!" not in text and "dpapi:" not in text)
raw = transfer.read_file(fx)
try:
    transfer.load_cameras(raw, "wrong")
    check("wrong passphrase is refused", False)
except ValueError as e:
    check("wrong passphrase is refused", "wrong passphrase" in str(e))
cams_in, scheds_in, kv_in = transfer.load_cameras(raw, "correct horse")
g = next(c for c in cams_in if c.id == "g1")
check("right passphrase brings back passwords and all camera settings",
      g.password == "S3cret-gate!" and g.motion_sensitivity == 8 and g.alarm_sound == "siren" and g.streams[0].uri.endswith("/main"))
check("schedules and the kiosk screen come along", len(scheds_in) == 1 and scheds_in[0].start == "21:00" and kv_in == "g1")
bad = json.loads(text)
bad["passwords"]["data"] = bad["passwords"]["data"][:-4] + ("AAAA" if not bad["passwords"]["data"].endswith("AAAA") else "BBBB")
try:
    transfer.load_cameras(bad, "correct horse")
    check("a changed file is detected", False)
except ValueError:
    check("a changed file is detected", True)
fx2 = os.path.join(os.environ["APPDATA"], "nopw" + transfer.EXT)
transfer.export_cameras(src, fx2, "")
raw2 = transfer.read_file(fx2)
c2, _, _ = transfer.load_cameras(raw2)
check("export without a passphrase carries no passwords", not transfer.has_passwords(raw2) and all(not c.password for c in c2))
try:
    open(os.path.join(os.environ["APPDATA"], "x.sipcv"), "w").write('{"format":"other"}')
    transfer.read_file(os.path.join(os.environ["APPDATA"], "x.sipcv"))
    check("a foreign file is refused", False)
except ValueError:
    check("a foreign file is refused", True)
w._kiosk_open = True                         # as after Ctrl+Shift+K -> Import cameras
n = w.import_from(fx, passphrase="correct horse", replace=True)
w.enter_kiosk()
saved = cfg.load()
check("import into the kiosk replaces the cameras and saves them (password DPAPI for this user)",
      n == 2 and [c.id for c in w.settings.cameras] == ["g1", "y1"]
      and next(c for c in saved.cameras if c.id == "g1").password == "S3cret-gate!"
      and "S3cret-gate!" not in open(cfg._path(), encoding="utf-8").read())
check("after the import the kiosk shows the exported kiosk screen", w.settings.kiosk_view == "g1" and w.current_id == "g1"
      and w.locked)
n = w.import_from(fx2, passphrase="", replace=False)
check("'Add / update' keeps existing cameras and updates the same ones", n == 2 and len(w.settings.cameras) == 2)
w.locked and w.export_cameras()
check("locked kiosk: export/import do nothing", w.import_cameras() is None and w.locked)

w._really_quit = True
w._shutdown()
print("\nKIOSK TEST:", "ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)

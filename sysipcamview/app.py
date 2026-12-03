# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""SysIPCamView main window."""
from __future__ import annotations

import datetime as dt
import math
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QImage, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDockWidget, QGridLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton, QSlider,
                               QStackedWidget, QSystemTrayIcon, QToolBar, QVBoxLayout, QWidget)

from . import APP_NAME, DEVELOPER, LICENSE, __version__
from . import config as cfg
from . import kiosk as kiosk_mod
from . import storage
from .alarm import AlarmPlayer, keep_system_awake, sound_path, wake_display
from .dialogs import CameraDialog, SettingsDialog
from .sab import SabLink
from .session import CameraSession, wait_all_threads
from .views import AudioOut, VideoView, apply_dark_theme, make_icon

EVENT_ICONS = {"alarm": "🚨", "motion": "🟥", "motion_end": "⬜", "rec_start": "⏺", "rec_saved": "💾", "snapshot": "📷",
               "schedule": "🕒", "error": "⚠", "info": "ℹ", "cleanup": "🧹"}


class MainWindow(QMainWindow):
    def __init__(self, start_minimized: bool = False, kiosk: bool = False):
        super().__init__()
        self._ready = False
        self.kiosk = kiosk                 # --kiosk: fullscreen, viewers cannot close or change anything
        self._kiosk_open = False           # owner unlocked it with the PIN ("normal window" until restart)
        self.settings = cfg.load()
        self._normal_view = self.settings.view_mode
        self.sessions: dict[str, CameraSession] = {}
        self.paused: set[str] = set()          # cameras the user disconnected
        self.tiles: dict[str, VideoView] = {}
        self.current_id: str | None = None
        self.audio = AudioOut()
        self.audio.volume = self._vol(self.settings.volume)
        self._really_quit = False
        self._last_notify: dict[str, float] = {}
        self._notify_cam: str | None = None
        self._rec_since: dict[str, float] = {}
        self._last_alarm: dict[str, float] = {}
        self._awake = False
        self.alarm = AlarmPlayer(self)
        self.alarm.active_changed.connect(self._on_alarm_state)
        # SysAiBrain link: which cameras the family's SysAiBrain needs (home monitoring, live view, snapshots)
        self.sab = SabLink(self)
        self.sab.need_changed.connect(self.ensure_sessions)
        self.sab.event.connect(lambda cid, kind, text: self.log_event(cid or None, kind, text))
        self.sab.status_changed.connect(lambda t: self.tray.setToolTip(f"{APP_NAME} · SysAiBrain: {t}") if self.sab.active else None)
        if not self.settings.autoconnect and not kiosk:     # a kiosk always connects every camera
            self.paused = {c.id for c in self.settings.cameras}

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(make_icon())
        self.resize(1280, 800)

        # central: single view + grid
        self.single = VideoView()
        self.single.double_clicked.connect(self.toggle_fullscreen)
        self.single.clicked.connect(self._video_clicked)
        self.single.view_changed.connect(self._update_display_sizes)
        self.single.context_menu.connect(self._context_menu)
        self.grid = QWidget()
        self.grid_layout = QGridLayout(self.grid)
        self.grid_layout.setContentsMargins(2, 2, 2, 2)
        self.grid_layout.setSpacing(3)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.single)
        self.stack.addWidget(self.grid)
        # full-width STOP ALARM bar, only visible while an alarm sounds
        self.alarm_bar = QPushButton()
        self.alarm_bar.setObjectName("alarmbar")
        self.alarm_bar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.alarm_bar.setMinimumHeight(64)
        self.alarm_bar.clicked.connect(self.stop_alarm)
        self.alarm_bar.hide()
        central = QWidget()
        cv = QVBoxLayout(central)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)
        cv.addWidget(self.alarm_bar)
        cv.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self._build_actions()
        self._build_toolbar()
        self._build_events_dock()
        self._build_menu()
        self._build_tray()

        self.state_lbl = QLabel("Idle")
        self.stats_lbl = QLabel("")
        self.rec_lbl = QLabel("")
        self.motion_lbl = QLabel("")
        self.statusBar().addWidget(self.state_lbl, 1)
        self.statusBar().addPermanentWidget(self.motion_lbl)
        self.statusBar().addPermanentWidget(self.rec_lbl)
        self.statusBar().addPermanentWidget(self.stats_lbl)

        self._ui_timer = QTimer(self)
        self._ui_timer.timeout.connect(self._ui_tick)
        self._ui_timer.start(1000)
        self._sched_timer = QTimer(self)
        self._sched_timer.timeout.connect(self.ensure_sessions)
        self._sched_timer.start(15000)
        self._clean_timer = QTimer(self)
        self._clean_timer.timeout.connect(self.run_cleanup)
        self._clean_timer.start(30 * 60 * 1000)

        if self.settings.cameras:
            i = min(self.settings.last_camera, len(self.settings.cameras) - 1)
            self.current_id = self.settings.cameras[i].id
        self._ready = True
        self._reload_cameras()
        self.set_view_mode(self.settings.view_mode, save=False)
        QTimer.singleShot(3000, self.run_cleanup)
        self.sab.start()
        if kiosk:
            self._act("Kiosk menu", self.kiosk_menu, kiosk_mod.UNLOCK_KEYS)
            self.a_back_kiosk = QAction("Back to kiosk screen", self)
            self.a_back_kiosk.triggered.connect(self.enter_kiosk)
            self.menuBar().actions()[0].menu().insertAction(self.menuBar().actions()[0].menu().actions()[0],
                                                             self.a_back_kiosk)
            self.enter_kiosk()
        elif start_minimized and self.tray_ok:
            QTimer.singleShot(0, self.ensure_sessions)
        else:
            self.show()
            if not self.settings.cameras:
                QTimer.singleShot(300, self.add_camera)

    # ================================================================ kiosk
    def _save(self):
        """save settings; the kiosk's own screen layout never replaces the normal view"""
        if not self.kiosk:
            return cfg.save(self.settings)
        real = self.settings.view_mode
        self.settings.view_mode = self._normal_view
        try:
            cfg.save(self.settings)
        finally:
            self.settings.view_mode = real

    @property
    def locked(self) -> bool:
        """kiosk screen: viewers may watch, enlarge a camera, mute, stop an alarm, snapshot and zoom - nothing else"""
        return self.kiosk and not self._kiosk_open

    def enter_kiosk(self):
        self._kiosk_open = False
        self.paused.clear()
        kv = self.settings.kiosk_view
        if kv != "grid" and self.cam(kv):
            self.select_camera(kv)
            self.set_view_mode("single", save=False)
        else:
            self.set_view_mode("grid", save=False)
        self.menuBar().hide()
        self.toolbar.hide()
        self.statusBar().hide()
        self.events_dock.hide()
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        if not self.settings.cameras:
            self.single.set_message(f"No cameras yet - press {kiosk_mod.UNLOCK_KEYS} to add one", clear_image=True)
            self.set_view_mode("single", save=False)
        self.ensure_sessions()

    def kiosk_menu(self):
        if not self.kiosk:
            return
        what = kiosk_mod.unlock_dialog(self, self.settings)
        if what in ("settings", "add", "import"):
            self._kiosk_open = True
            try:
                {"settings": self.open_settings, "add": self.add_camera, "import": self.import_cameras}[what]()
            finally:
                self.enter_kiosk()
        elif what == "normal":
            self._kiosk_open = True
            self.exit_fullscreen()
            self.log_event(None, "info", "Kiosk unlocked: normal window until SysIPCamView restarts "
                                         "(File → Back to kiosk screen)")
        elif what == "restart":
            self._quit_with(0)                     # the kiosk shell starts it again
        elif what == "signout":
            self._shutdown()
            kiosk_mod.sign_out_windows()
            self._quit_with(kiosk_mod.EXIT_SIGN_OUT)

    # ---------------------------------------------------------------- export / import (transfer.py)
    def _passphrase(self, title: str, text: str, twice: bool) -> str | None:
        """None = cancelled; '' = no passphrase"""
        from PySide6.QtWidgets import QDialogButtonBox, QFormLayout, QLineEdit
        d = QDialog(self)
        d.setWindowTitle(title)
        d.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.kiosk)
        f = QFormLayout(d)
        note = QLabel(text)
        note.setWordWrap(True)
        f.addRow(note)
        p1, p2 = QLineEdit(), QLineEdit()
        for e in (p1, p2):
            e.setEchoMode(QLineEdit.EchoMode.Password)
        f.addRow("Passphrase", p1)
        if twice:
            f.addRow("Repeat", p2)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        while True:
            if d.exec() != QDialog.DialogCode.Accepted:
                return None
            if twice and p1.text() != p2.text():
                QMessageBox.warning(self, title, "The two passphrases are different.")
                continue
            return p1.text()

    def export_cameras(self):
        if self.locked:
            return
        from PySide6.QtWidgets import QFileDialog
        from . import transfer
        if not self.settings.cameras:
            QMessageBox.information(self, APP_NAME, "There are no cameras to export.")
            return
        start = str(Path.home() / "Documents" / f"SysIPCamView-cameras{transfer.EXT}")
        path, _ = QFileDialog.getSaveFileName(self, "Export cameras", start, f"SysIPCamView cameras (*{transfer.EXT})")
        if not path:
            return
        if not path.lower().endswith(transfer.EXT):
            path += transfer.EXT
        pw = self._passphrase("Export cameras",
                              "Choose a passphrase to carry the camera passwords in the file (you type it again when "
                              "importing). Leave it empty to export without passwords.", twice=True)
        if pw is None:
            return
        if not pw and QMessageBox.question(self, "Export cameras", "Export WITHOUT the camera passwords? "
                                           "They then have to be typed again after the import.") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            n = transfer.export_cameras(self.settings, path, pw)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Could not write {path}: {e}")
            return
        self.log_event(None, "info", f"Exported {n} camera(s) to {path}" + ("" if pw else " (without passwords)"))
        QMessageBox.information(self, "Export cameras", f"{n} camera(s) saved in\n{path}\n\n"
                                "Copy this file to the other PC (or user) and use File → Import cameras there "
                                "(in a kiosk: Ctrl+Shift+K → Import cameras).")

    def import_cameras(self):
        if self.locked:
            return
        from PySide6.QtWidgets import QFileDialog
        from . import transfer
        path, _ = QFileDialog.getOpenFileName(self, "Import cameras", str(Path.home()),
                                              f"SysIPCamView cameras (*{transfer.EXT});;All files (*.*)")
        if not path:
            return
        self.import_from(path)

    def import_from(self, path: str, passphrase: str | None = None, replace: bool | None = None) -> int:
        """import a .sipcv file; asks for what it is not given. Returns the number of cameras imported (0 = none)."""
        from . import transfer
        try:
            raw = transfer.read_file(path)
        except ValueError as e:
            QMessageBox.warning(self, "Import cameras", str(e))
            return 0
        while True:
            pw = passphrase or ""
            if transfer.has_passwords(raw) and passphrase is None:
                pw = self._passphrase("Import cameras", "Passphrase of this export (it unlocks the camera passwords).",
                                      twice=False)
                if pw is None:
                    return 0
            try:
                cams, scheds, kv = transfer.load_cameras(raw, pw)
                break
            except ValueError as e:
                QMessageBox.warning(self, "Import cameras", str(e))
                if not transfer.has_passwords(raw) or passphrase is not None:
                    return 0
        if not cams:
            QMessageBox.information(self, "Import cameras", "The file has no cameras.")
            return 0
        if replace is None:
            replace = True
            if self.settings.cameras:
                box = QMessageBox(self)
                box.setWindowTitle("Import cameras")
                box.setText(f"The file has {len(cams)} camera(s). This PC has {len(self.settings.cameras)}.")
                b_rep = box.addButton("Replace all cameras", QMessageBox.ButtonRole.AcceptRole)
                box.addButton("Add / update", QMessageBox.ButtonRole.ActionRole)
                b_cancel = box.addButton(QMessageBox.StandardButton.Cancel)
                box.exec()
                if box.clickedButton() is b_cancel:
                    return 0
                replace = box.clickedButton() is b_rep
        for sess in list(self.sessions.values()):
            sess.stop()
        self.sessions.clear()
        transfer.apply(self.settings, cams, scheds, kv, replace)
        self.paused.clear()
        self.current_id = None
        self._save()
        self._reload_cameras()
        missing = [c.name for c in cams if c.user and not c.password]
        self.log_event(None, "info", f"Imported {len(cams)} camera(s) from {path}")
        if passphrase is None:
            QMessageBox.information(self, "Import cameras", f"{len(cams)} camera(s) imported."
                                    + (f"\n\nType the password again for: {', '.join(missing)} (Edit camera)."
                                       if missing else ""))
        return len(cams)

    def _quit_with(self, code: int):
        self._really_quit = True
        self._shutdown()
        QApplication.exit(code)

    def _kiosk_home(self) -> bool:
        """double-click on the enlarged camera in a grid kiosk: back to the grid"""
        if self.locked and self.settings.kiosk_view == "grid" and self.settings.view_mode == "single":
            self.set_view_mode("grid", save=False)
            return True
        return self.locked

    # ================================================================ build UI
    def _act(self, text, slot, shortcut=None, tip=None, checkable=False, icon_text=None):
        a = QAction(text, self)
        a.triggered.connect(slot)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        a.setToolTip(f"{tip or text}" + (f"  ({shortcut})" if shortcut else ""))
        a.setCheckable(checkable)
        if icon_text:
            a.setIconText(icon_text)
        self.addAction(a)
        return a

    def _build_actions(self):
        self.a_play = self._act("▶  Connect", self.toggle_play, "Space", "Connect / disconnect this camera")
        self.a_snap = self._act("📷  Snapshot", self.snapshot, "S", "Save a snapshot (what you see, full resolution)")
        self.a_rec = self._act("⏺  Record", self.toggle_record, "R", "Record video + audio (original quality)",
                               checkable=True)
        self.a_full = self._act("⛶  Fullscreen", self.toggle_fullscreen, "F11", "Fullscreen (double-click video)")
        self.a_grid = self._act("Grid view", lambda: self.set_view_mode(
            "grid" if self.settings.view_mode == "single" else "single"), "G", "Single / grid view",
            checkable=True, icon_text="▦  Grid")
        self.a_audio = self._act("Sound", self.toggle_audio, "M", "Sound on / mute", checkable=True, icon_text="🔊")
        self.a_audio.setChecked(self.settings.audio_enabled)
        self._audio_icon()
        self.a_zoom_in = self._act("Zoom in", lambda: self._view().zoom_by(1.25), "+")
        self.a_zoom_out = self._act("Zoom out", lambda: self._view().zoom_by(0.8), "-")
        self.a_zoom_reset = self._act("Reset zoom", lambda: self._view().reset_zoom(), "0")
        self.a_add = self._act("Add camera…", self.add_camera, None, "Add camera", icon_text="➕")
        self.a_edit = self._act("Edit camera…", self.edit_camera, None, "Edit camera (streams, motion…)",
                                icon_text="✎")
        self.a_del = self._act("Remove camera", self.remove_camera)
        self.a_info = self._act("Camera info", self.camera_info, None, "Camera information", icon_text="ℹ")
        self.a_settings = self._act("Settings…", self.open_settings, "Ctrl+,", "Settings", icon_text="⚙")
        self.a_events = self._act("Events panel", self._toggle_events, "E", "Show / hide events",
                                  checkable=True, icon_text="🔔")
        self.a_stop_alarm = self._act("Stop alarm", self.stop_alarm, "A", "Stop the alarm sound",
                                      icon_text="🔕  STOP ALARM")
        self.a_stop_alarm.setVisible(False)
        self._act("Exit fullscreen", self.exit_fullscreen, "Esc")

    def _build_toolbar(self):
        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setIconSize(QSize(18, 18))
        self.addToolBar(tb)
        self.toolbar = tb
        compact = QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        tb.addWidget(QLabel(" Camera "))
        self.cam_combo = QComboBox()
        self.cam_combo.setSizeAdjustPolicy(compact)
        self.cam_combo.setMinimumContentsLength(14)
        self.cam_combo.activated.connect(self._camera_changed)
        tb.addWidget(self.cam_combo)
        tb.addWidget(QLabel("  Stream "))
        self.stream_combo = QComboBox()
        self.stream_combo.setSizeAdjustPolicy(compact)
        self.stream_combo.setMinimumContentsLength(18)
        self.stream_combo.view().setMinimumWidth(320)
        self.stream_combo.activated.connect(self._stream_changed)
        tb.addWidget(self.stream_combo)
        tb.addSeparator()
        for a in (self.a_play, self.a_snap, self.a_rec):
            tb.addAction(a)
        tb.widgetForAction(self.a_rec).setObjectName("rec")
        tb.addAction(self.a_grid)
        tb.addAction(self.a_full)
        tb.addSeparator()
        tb.addAction(self.a_audio)
        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setFixedWidth(90)
        self.vol_slider.setValue(self.settings.volume)
        self.vol_slider.setToolTip(f"Volume {self.settings.volume}%")
        self.vol_slider.valueChanged.connect(self._volume_changed)
        self.vol_slider.sliderReleased.connect(lambda: self._save())
        tb.addWidget(self.vol_slider)
        tb.addSeparator()
        # add / edit / info live in the Camera menu and the right-click menu (toolbar space is limited)
        for a in (self.a_events, self.a_settings):
            tb.addAction(a)

    def _build_menu(self):
        m = self.menuBar()
        f = m.addMenu("&File")
        f.addAction("Open snapshots folder", lambda: self._open_dir(self.settings.snapshots))
        f.addAction("Open recordings folder", lambda: self._open_dir(self.settings.recordings))
        f.addSeparator()
        f.addAction("Export cameras…", self.export_cameras)
        f.addAction("Import cameras…", self.import_cameras)
        f.addSeparator()
        f.addAction(self.a_settings)
        f.addSeparator()
        f.addAction("Exit", self.quit_app)
        c = m.addMenu("&Camera")
        for a in (self.a_play, self.a_snap, self.a_rec, self.a_audio):
            c.addAction(a)
        c.addSeparator()
        for a in (self.a_add, self.a_edit, self.a_del, self.a_info):
            c.addAction(a)
        v = m.addMenu("&View")
        grp = QActionGroup(self)
        self.a_single_mode = v.addAction("Single camera", lambda: self.set_view_mode("single"))
        self.a_grid_mode = v.addAction("Grid (all cameras)", lambda: self.set_view_mode("grid"))
        for a in (self.a_single_mode, self.a_grid_mode):
            a.setCheckable(True)
            grp.addAction(a)
        v.addSeparator()
        v.addAction(self.a_full)
        v.addAction(self.a_events)
        v.addSeparator()
        for a in (self.a_zoom_in, self.a_zoom_out, self.a_zoom_reset):
            v.addAction(a)
        v.addSeparator()
        ov = v.addAction("Show name/time overlay")
        ov.setCheckable(True)
        ov.setChecked(self.settings.show_overlay)
        ov.toggled.connect(self._toggle_overlay)
        self.a_overlay = ov
        h = m.addMenu("&Help")
        h.addAction("About", self.about)

    def _build_events_dock(self):
        self.events = QListWidget()
        self.events.setWordWrap(True)
        self.events.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.events.itemDoubleClicked.connect(self._open_event)
        self.events.setToolTip("Double-click a recording or snapshot to open it")
        d = QDockWidget("Events", self)
        d.setObjectName("events")
        d.setWidget(self.events)
        d.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea | Qt.DockWidgetArea.BottomDockWidgetArea)
        d.setMinimumWidth(300)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, d)
        d.hide()
        d.visibilityChanged.connect(lambda vis: self.a_events.setChecked(vis))
        self.events_dock = d

    def _build_tray(self):
        self.tray_ok = QSystemTrayIcon.isSystemTrayAvailable()
        self.tray = QSystemTrayIcon(make_icon(), self)
        menu = QMenu()
        menu.addAction("Show SysIPCamView", self.show_window)
        menu.addAction(self.a_stop_alarm)
        self.a_dnd = menu.addAction("Pause alerts (notifications and alarm sounds)")
        self.a_dnd.setCheckable(True)
        self.a_dnd.toggled.connect(lambda on: on and self.stop_alarm())
        menu.addSeparator()
        menu.addAction("Exit", self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(lambda r: self.show_window()
                                    if r in (QSystemTrayIcon.ActivationReason.Trigger,
                                             QSystemTrayIcon.ActivationReason.DoubleClick) else None)
        self.tray.messageClicked.connect(self._notification_clicked)
        if self.tray_ok:
            self.tray.show()

    # ================================================================ cameras
    def cam(self, cam_id: str | None) -> cfg.Camera | None:
        return next((c for c in self.settings.cameras if c.id == cam_id), None)

    @property
    def camera(self) -> cfg.Camera | None:
        return self.cam(self.current_id)

    @property
    def session(self) -> CameraSession | None:
        return self.sessions.get(self.current_id) if self.current_id else None

    def _view(self) -> VideoView:
        if self.settings.view_mode == "grid" and self.current_id in self.tiles:
            return self.tiles[self.current_id]
        return self.single

    def _reload_cameras(self):
        self.cam_combo.clear()
        for c in self.settings.cameras:
            self.cam_combo.addItem(f"{c.name}  ({c.host})", c.id)
        if self.settings.cameras and not self.camera:
            self.current_id = self.settings.cameras[0].id
        if self.current_id:
            self.cam_combo.setCurrentIndex(max(0, self.cam_combo.findData(self.current_id)))
        self._reload_streams()
        has = bool(self.settings.cameras)
        for a in (self.a_play, self.a_edit, self.a_del, self.a_info, self.a_snap, self.a_rec):
            a.setEnabled(has)
        # sessions for removed cameras
        for cid in list(self.sessions):
            if not self.cam(cid):
                self.sessions.pop(cid).stop()
        self._rebuild_grid()
        self.ensure_sessions()
        if hasattr(self, "sab"):
            self.sab.cameras_changed()     # SysAiBrain lists the cameras by name (never addresses or passwords)

    def _reload_streams(self):
        self.stream_combo.clear()
        cam = self.camera
        if not cam:
            return
        for s in cam.streams:
            self.stream_combo.addItem(s.label)
        if cam.streams:
            self.stream_combo.setCurrentIndex(min(cam.stream_index, len(cam.streams) - 1))
        self.stream_combo.setEnabled(self.settings.view_mode == "single")

    def select_camera(self, cam_id: str):
        if cam_id == self.current_id or not self.cam(cam_id):
            return
        self.current_id = cam_id
        self.settings.last_camera = [c.id for c in self.settings.cameras].index(cam_id)
        self._save()
        self.cam_combo.setCurrentIndex(max(0, self.cam_combo.findData(cam_id)))
        self._reload_streams()
        self.stats_lbl.setText("")
        for cid, t in self.tiles.items():
            t.selected = cid == cam_id and len(self.tiles) > 1
            t.update()
        if self.settings.view_mode == "single":
            self.single.reset_zoom()
            self.single.set_message("Connecting…", clear_image=True)
        self.ensure_sessions()
        self._refresh_status()

    def _camera_changed(self, idx):
        cid = self.cam_combo.itemData(idx)
        if cid:
            self.select_camera(cid)

    def _stream_changed(self, idx):
        if self.camera:
            self.camera.stream_index = idx
            self._save()
            self.single.reset_zoom()
            self.ensure_sessions()

    def add_camera(self):
        if self.locked:
            return
        d = CameraDialog(self)
        if d.exec() == QDialog.DialogCode.Accepted:
            c = d.camera()
            self.settings.cameras.append(c)
            self._save()
            self.paused.discard(c.id)
            self._reload_cameras()
            self.select_camera(c.id)

    def edit_camera(self):
        if self.locked:
            return
        cam = self.camera
        if not cam:
            return
        d = CameraDialog(self, cam)
        if d.exec() == QDialog.DialogCode.Accepted:
            new = d.camera()
            i = self.settings.cameras.index(cam)
            self.settings.cameras[i] = new
            self._save()
            old = self.sessions.pop(cam.id, None)
            if old:
                old.stop()  # reconnect with new settings
            self._reload_cameras()

    def remove_camera(self):
        if self.locked:
            return
        cam = self.camera
        if not cam:
            return
        if QMessageBox.question(self, APP_NAME, f"Remove camera “{cam.name}”?") != QMessageBox.StandardButton.Yes:
            return
        self.settings.cameras.remove(cam)
        self.settings.schedules = [s for s in self.settings.schedules if s.camera_id != cam.id]
        self.settings.last_camera = 0
        self.current_id = None
        self._save()
        self._reload_cameras()
        if not self.settings.cameras:
            self.single.set_message("No camera — click ➕ to add one", clear_image=True)

    def camera_info(self):
        cam = self.camera
        if not cam:
            return
        sess = self.session
        lines = [f"<b>{cam.name}</b>", f"Host: {cam.host} (ONVIF port {cam.onvif_port})"]
        if cam.info:
            lines.append(f"Device: {cam.info}")
        lines.append("<br>Streams:")
        lines += [f"• {s.label}<br>&nbsp;&nbsp;<code>{s.uri}</code>" for s in cam.streams]
        lines.append(f"<br>Motion detection: {cam.motion_source}"
                     + (f", sensitivity {cam.motion_sensitivity}/10" if cam.motion_source in ("software", "both") else "")
                     + (", auto-record" if cam.motion_record else ""))
        lines.append(f"Background monitoring: {'on' if cam.monitor else 'off'}")
        if sess and sess.running and sess.last_stats:
            s = sess.last_stats
            lines.append(f"<br>Live: {s['width']}x{s['height']} {s['codec']} · {s['fps']:.1f} fps · {s['kbps']:.0f} kb/s")
        QMessageBox.information(self, "Camera information", "<br>".join(lines))

    # ================================================================ sessions
    def displayed_ids(self) -> set[str]:
        if not self.isVisible() or self.isMinimized():
            return set()
        if self.settings.view_mode == "grid":
            return {c.id for c in self.settings.cameras}
        return {self.current_id} if self.current_id else set()

    def ensure_sessions(self):
        if not self._ready or getattr(self, "_down", False):
            return
        now = dt.datetime.now()
        shown = self.displayed_ids()
        sab = self.sab.wanted()                # camera id → 'live' | 'home' | 'snap' (SysAiBrain)
        for cam in self.settings.cameras:
            sess = self.sessions.get(cam.id)
            if sess is None:
                sess = self._new_session(cam)
            sched = any(s.active(now) for s in self.settings.schedules if s.camera_id == cam.id)
            own = cam.id not in self.paused and (cam.id in shown or cam.monitor or sched or sess.manual)
            why = sab.get(cam.id)
            # a camera needed only by SysAiBrain: no recording, no alarm or notification here
            sess.sab_only = bool(why) and not own
            sess.sab_watch = why == "home" or self.sab.watching(cam.id)
            sess.keep_frames = bool(why)
            if own or why:
                if cam.id in shown or not sess.running:
                    sess.start(self._stream_for(cam, cam.id in shown) if own else self._sab_stream(cam, why))
                sess.apply_settings()
            else:
                sess.stop()
            sess.set_schedule(sched and own)
        awake = (self.settings.keep_awake or self.kiosk) and any(s.running for s in self.sessions.values())
        if awake != self._awake:
            self._awake = awake
            keep_system_awake(awake, display=self.kiosk)
        self._update_display_sizes()
        self._update_audio()
        self._refresh_views()
        self._refresh_status()

    def _stream_for(self, cam: cfg.Camera, shown: bool) -> int:
        if shown and self.settings.view_mode == "grid" and self.settings.grid_use_substream and len(self.tiles) > 1:
            return len(cam.streams) - 1
        return cam.stream_index

    @staticmethod
    def _sab_stream(cam: cfg.Camera, why: str | None) -> int:
        """SysAiBrain: watching and live view use the low-resolution sub-stream (little CPU); a snapshot alone the main one."""
        if why == "snap" or len(cam.streams) < 2:
            return cam.stream_index
        return len(cam.streams) - 1

    def _new_session(self, cam: cfg.Camera) -> CameraSession:
        s = CameraSession(cam, self.settings, self)
        cid = cam.id
        s.frame_ready.connect(lambda cid=cid: self._on_frame(cid))
        s.state.connect(lambda st, msg, cid=cid: self._on_state(cid, st, msg))
        s.stats.connect(lambda d, cid=cid: self._on_stats(cid, d))
        s.audio_ready.connect(self._on_audio)
        s.motion.connect(lambda on, src, cid=cid: self._on_motion(cid, on, src))
        s.recording.connect(lambda on, path, reason, cid=cid: self._on_recording(cid, on, path, reason))
        s.event.connect(lambda kind, text, path, cid=cid: self.log_event(cid, kind, text, path))
        self.sessions[cid] = s
        return s

    def view_for(self, cam_id: str) -> VideoView | None:
        if not self.isVisible():
            return None
        if self.settings.view_mode == "grid":
            return self.tiles.get(cam_id)
        return self.single if cam_id == self.current_id else None

    def _update_display_sizes(self):
        if not self._ready:
            return
        for cid, sess in self.sessions.items():
            v = self.view_for(cid)
            sess.set_display(v.desired_size() if v else None)

    def _refresh_views(self):
        for cid, sess in self.sessions.items():
            v = self.view_for(cid)
            if not v:
                continue
            cam = self.cam(cid)
            v.title = cam.name if cam else ""
            v.motion = sess.motion_active
            v.recording = sess.is_recording
            v.show_overlay = self.settings.show_overlay
            if not sess.running:
                v.set_message("Disconnected — press Space or ▶ to connect" if cid in self.paused else "Stopped")
            v.update()

    # ---------------------------------------------------------------- session signals
    def _on_frame(self, cid: str):
        sess = self.sessions.get(cid)
        v = self.view_for(cid)
        if not sess or not v:
            if sess:
                sess.latest()  # drop
            return
        img = sess.latest()
        if img is not None:
            v.set_image(img)

    def _on_state(self, cid, state, msg):
        v = self.view_for(cid)
        if v:
            if state in ("connecting", "reconnecting", "error"):
                short = {"connecting": "Connecting…", "error": "Connection error — retrying"}
                v.set_message(short.get(state, msg) if v.compact else msg)
            elif state == "playing":
                v.message = ""
        if cid == self.current_id:
            self._refresh_status()

    def _on_stats(self, cid, s):
        sess = self.sessions.get(cid)
        v = self.view_for(cid)
        if v and (v.native_size != (s["width"], s["height"])):
            v.native_size = (s["width"], s["height"])
            if sess:
                sess.set_display(v.desired_size())
        if cid == self.current_id:
            audio = f" · audio {s['audio']}" if s.get("audio") else ""
            self.stats_lbl.setText(f"{s['width']}x{s['height']} {s['codec'].upper()} · {s['fps']:.1f} fps · "
                                   f"{s['kbps']:.0f} kb/s{audio}")

    def _on_audio(self, data: bytes):
        self.audio.write(data)

    def _on_motion(self, cid, on, source):
        v = self.view_for(cid)
        if v:
            v.motion = on
            v.update()
        cam = self.cam(cid)
        self.sab.on_motion(cid, on, source)       # home monitoring: one photo to SysAiBrain
        sess = self.sessions.get(cid)
        if sess and sess.sab_only:                # connected only for SysAiBrain: nothing sounds or pops up here
            self._refresh_status()
            return
        if on and cam and not self.a_dnd.isChecked():
            now = time.monotonic()
            cool = self.settings.notify_cooldown
            if cam.motion_notify and now - self._last_notify.get(cid, -1e9) >= cool:
                self._last_notify[cid] = now
                self._notify_cam = cid
                if self.tray_ok:
                    self.tray.showMessage(f"Motion — {cam.name}",
                                          f"{dt.datetime.now():%H:%M:%S}  {source}"
                                          + ("\nRecording…" if cam.motion_record else ""),
                                          QSystemTrayIcon.MessageIcon.Warning, 6000)
            if (self.settings.motion_sound and cam.alarm_armed(dt.datetime.now())
                    and not self.alarm.playing and now - self._last_alarm.get(cid, -1e9) >= cool):
                self.trigger_alarm(cam)
        self._refresh_status()

    # ---------------------------------------------------------------- alarm
    def trigger_alarm(self, cam: cfg.Camera):
        path = sound_path(cam)
        if path is None:
            self.log_event(cam.id, "error", "Alarm sound file not found — check Edit camera → Motion & alarm")
            return
        self._last_alarm[cam.id] = time.monotonic()
        self._notify_cam = cam.id
        if self.settings.alarm_show_camera:  # show the camera first so the banner lands on it
            wake_display()
            self.show_window()
            self.select_camera(cam.id)
        self.alarm.play(path, cam.alarm_volume, cam.alarm_repeat, cam.alarm_max_minutes * 60, cam.id)
        self.log_event(cam.id, "alarm", f"Alarm sound: {path.stem}"
                       + (" (repeating until stopped)" if cam.alarm_repeat else ""))

    def stop_alarm(self):
        if self.alarm.playing:
            self.alarm.stop()
            self.log_event(self.alarm.cam_id or None, "info", "Alarm stopped")

    def _on_alarm_state(self, playing: bool, cid: str):
        self.a_stop_alarm.setVisible(playing)
        cam = self.cam(cid)
        self.alarm_bar.setText(f"🔕   STOP ALARM  —  {cam.name if cam else ''}   (click here, or press A)")
        self.alarm_bar.setVisible(playing)
        text = f"ALARM — {cam.name if cam else ''} — click to stop" if playing else ""
        for v in [self.single, *self.tiles.values()]:
            v.banner = text if (playing and (v is self.single and cid == self.current_id
                                             or self.tiles.get(cid) is v)) else ""
            v.update()
        if not playing and self.alarm.error:
            self.log_event(cid or None, "error", f"Alarm sound could not be played: {self.alarm.error}")
            self.alarm.error = ""

    def _video_clicked(self, cid: str | None = None):
        if self.alarm.playing:
            self.stop_alarm()
        elif cid:
            self.select_camera(cid)

    def _on_recording(self, cid, on, path, reason):
        if on and cid not in self._rec_since:
            self._rec_since[cid] = time.monotonic()
        elif not on:
            self._rec_since.pop(cid, None)
            QTimer.singleShot(2000, self.run_cleanup)
        v = self.view_for(cid)
        if v:
            v.recording = on
            v.update()
        if cid == self.current_id:
            self._refresh_status()

    # ================================================================ actions
    def toggle_play(self):
        if self.locked:
            return
        cam = self.camera
        if not cam:
            return
        sess = self.session
        if sess and sess.running:
            self.paused.add(cam.id)
            sess.set_manual(False)
            sess.stop()
            self.log_event(cam.id, "info", "Disconnected by user", "")
        else:
            self.paused.discard(cam.id)
        self.ensure_sessions()

    def snapshot(self):
        sess, cam, v = self.session, self.camera, self._view()
        if not sess or not cam:
            return
        img = sess.snapshot()
        if img is None:
            self.statusBar().showMessage("No picture yet", 3000)
            return
        if v.zoom > 1.0:  # save what is visible, at full resolution
            n = v.visible_rect_norm()
            img = img.copy(QRectF(n.x() * img.width(), n.y() * img.height(),
                                  n.width() * img.width(), n.height() * img.height()).toRect())
        d = self.settings.snapshots
        d.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in cam.name)
        path = d / f"{safe}_{dt.datetime.now():%Y%m%d_%H%M%S}.png"
        if img.save(str(path)):
            self.statusBar().showMessage(f"Snapshot saved: {path}", 6000)
            self.log_event(cam.id, "snapshot", f"Snapshot {img.width()}x{img.height()}", str(path))
        else:
            QMessageBox.warning(self, APP_NAME, f"Could not save {path}")

    def toggle_record(self):
        if self.locked:
            self.a_rec.setChecked(bool(self.session and self.session.manual))
            return
        sess = self.session
        if not sess or not sess.running:
            self.a_rec.setChecked(False)
            return
        sess.set_manual(not sess.manual)
        self._refresh_status()

    def set_view_mode(self, mode: str, save: bool = True):
        if mode not in ("single", "grid"):
            mode = "single"
        self.settings.view_mode = mode
        if save and not self.locked:
            self._normal_view = mode
        if save:
            self._save()
        self.a_grid.setChecked(mode == "grid")
        self.a_single_mode.setChecked(mode == "single")
        self.a_grid_mode.setChecked(mode == "grid")
        self.stack.setCurrentWidget(self.grid if mode == "grid" else self.single)
        self.stream_combo.setEnabled(mode == "single")
        if mode == "single":
            self.single.set_message("Connecting…", clear_image=True)
        self.ensure_sessions()

    def _rebuild_grid(self):
        for t in self.tiles.values():
            t.setParent(None)
            t.deleteLater()
        self.tiles.clear()
        cams = self.settings.cameras
        cols = max(1, math.ceil(math.sqrt(len(cams))))
        for i, c in enumerate(cams):
            t = VideoView(compact=True)
            t.title = c.name
            t.set_message("Connecting…")
            t.selected = c.id == self.current_id and len(cams) > 1
            t.clicked.connect(lambda cid=c.id: self._video_clicked(cid))
            t.double_clicked.connect(lambda cid=c.id: (self.select_camera(cid), self.set_view_mode("single", save=not self.kiosk)))
            t.view_changed.connect(self._update_display_sizes)
            t.context_menu.connect(lambda pos, cid=c.id: (self.select_camera(cid), self._context_menu(pos)))
            self.grid_layout.addWidget(t, i // cols, i % cols)
            self.tiles[c.id] = t

    def _context_menu(self, pos):
        m = QMenu(self)
        for a in (self.a_snap, self.a_rec, self.a_audio):
            m.addAction(a)
        m.addSeparator()
        for a in (self.a_zoom_in, self.a_zoom_out, self.a_zoom_reset):
            m.addAction(a)
        m.addSeparator()
        m.addAction(self.a_grid)
        m.addAction(self.a_full)
        if not self.locked:
            m.addSeparator()
            for a in (self.a_add, self.a_edit, self.a_info):
                m.addAction(a)
        m.exec(pos)

    # ---------------------------------------------------------------- audio
    @staticmethod
    def _vol(percent: int) -> float:
        return (percent / 100.0) ** 2  # perceptual (roughly logarithmic) curve

    def _audio_icon(self):
        self.a_audio.setIconText("🔊" if self.a_audio.isChecked() else "🔇")

    def toggle_audio(self):
        self.settings.audio_enabled = self.a_audio.isChecked()
        self._save()
        self._audio_icon()
        self._update_audio()

    def _update_audio(self):
        """Sound only for the selected camera, only while the window is visible."""
        want = self.settings.audio_enabled and self.isVisible() and self.session and self.session.running
        target = None
        if want:
            if self.audio.target is None or getattr(self, "_audio_cam", None) != self.current_id:
                target = self.audio.start()  # restart = flush the previous camera's sound
                if target is None:
                    self.statusBar().showMessage(f"Audio unavailable: {self.audio.error}", 6000)
            else:
                target = self.audio.target
        else:
            self.audio.stop()
        self._audio_cam = self.current_id if target else None
        for cid, sess in self.sessions.items():
            sess.set_audio(target if cid == self.current_id else None)

    def _volume_changed(self, v):
        self.settings.volume = v
        self.vol_slider.setToolTip(f"Volume {v}%")
        self.audio.set_volume(self._vol(v))
        if v > 0 and not self.a_audio.isChecked():
            self.a_audio.setChecked(True)
            self.toggle_audio()

    # ================================================================ status / events
    def _refresh_status(self):
        sess, cam = self.session, self.camera
        colors = {"playing": "#5fd37a", "error": "#ff6b6b", "reconnecting": "#f0b429", "connecting": "#9ab"}
        if not cam:
            self.state_lbl.setText("No camera")
        elif not sess or not sess.running:
            self.state_lbl.setText(f"<span style='color:#888'>●</span> {cam.name}: disconnected")
            self.stats_lbl.setText("")
        else:
            st, msg = sess.last_state
            self.state_lbl.setText(f"<span style='color:{colors.get(st, '#ccc')}'>●</span> {cam.name}: {msg}")
        running = bool(sess and sess.running)
        self.a_play.setIconText("■  Disconnect" if running else "▶  Connect")
        self.a_play.setText("Disconnect" if running else "Connect")
        self.a_rec.setChecked(bool(sess and sess.manual))
        self.a_rec.setEnabled(running)
        self.a_snap.setEnabled(running)
        self.motion_lbl.setText("<span style='color:#ff6b6b'>■ MOTION</span>" if sess and sess.motion_active else "")
        self._ui_tick()

    def _ui_tick(self):
        sess = self.session
        cid = self.current_id
        if sess and sess.is_recording and cid in self._rec_since:
            secs = int(time.monotonic() - self._rec_since[cid])
            self.rec_lbl.setText(f"<span style='color:#ff3b30'>⏺ REC ({sess.rec_reason}) "
                                 f"{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}</span>")
        else:
            self.rec_lbl.setText("")
        n_rec = sum(1 for s in self.sessions.values() if s.is_recording)
        n_live = sum(1 for s in self.sessions.values() if s.running)
        tip = f"{APP_NAME} — {n_live} camera(s) connected"
        if n_rec:
            tip += f", {n_rec} recording"
        if self.tray.toolTip() != tip:
            self.tray.setToolTip(tip)

    def log_event(self, cid: str | None, kind: str, text: str, path: str = ""):
        cam = self.cam(cid) if cid else None
        stamp = dt.datetime.now()
        line = f"{stamp:%H:%M:%S}  {EVENT_ICONS.get(kind, '•')} {cam.name + ': ' if cam else ''}{text}"
        if path and kind in ("rec_saved", "snapshot"):
            line += "  (double-click to open)"
        it = QListWidgetItem(line)
        it.setData(Qt.ItemDataRole.UserRole, path)
        if path:
            it.setToolTip(path)
        if kind in ("motion", "alarm"):
            it.setForeground(Qt.GlobalColor.red)
        self.events.insertItem(0, it)
        while self.events.count() > 500:
            self.events.takeItem(self.events.count() - 1)
        try:
            with open(cfg.events_log(), "a", encoding="utf-8") as f:
                f.write(f"{stamp:%Y-%m-%d %H:%M:%S}\t{cam.name if cam else '-'}\t{kind}\t{text}\t{path}\n")
        except OSError:
            pass

    def _open_event(self, it: QListWidgetItem):
        path = it.data(Qt.ItemDataRole.UserRole)
        if path and os.path.exists(path):
            os.startfile(path)  # noqa: S606

    def _toggle_events(self):
        if self.locked:
            self.a_events.setChecked(False)
            return
        self.events_dock.setVisible(self.a_events.isChecked())

    # ================================================================ storage
    def run_cleanup(self):
        busy = {s.rec_path for s in self.sessions.values() if s.rec_path}
        deleted = storage.cleanup(self.settings.recordings, self.settings.retention_days,
                                  self.settings.max_storage_gb, busy)
        if deleted:
            self.log_event(None, "cleanup", f"Deleted {len(deleted)} old recording(s)", "")

    # ================================================================ settings / misc
    def open_settings(self):
        if self.locked:
            return
        busy = {s.rec_path for s in self.sessions.values() if s.rec_path}
        d = SettingsDialog(self.settings, busy, self, sab=self.sab)
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        sab_before = (self.settings.sab_enabled, self.settings.sab_server, self.settings.sab_token, self.settings.sab_name)
        startup_changed = d.apply()
        if (self.settings.sab_enabled, self.settings.sab_server, self.settings.sab_token, self.settings.sab_name) != sab_before:
            self._save()
            self.sab.restart()
        self._save()
        if startup_changed:
            try:
                cfg.set_start_with_windows(self.settings.start_with_windows)
            except OSError as e:
                QMessageBox.warning(self, APP_NAME, f"Could not change the startup setting: {e}")
        self.a_overlay.setChecked(self.settings.show_overlay)
        for sess in self.sessions.values():
            sess.apply_settings()
        # grid stream preference may have changed → restart shown sessions
        self.ensure_sessions()
        self.run_cleanup()

    def about(self):
        d = DEVELOPER
        box = QMessageBox(self)
        box.setWindowTitle(f"About {APP_NAME}")
        box.setIconPixmap(make_icon().pixmap(72, 72))
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(
            f"<h3 style='margin:0'>{APP_NAME} <span style='font-weight:normal'>{__version__}</span></h3>"
            "<p>RTSP / ONVIF IP camera viewer and recorder for Windows.</p>"
            f"<p><b>Developer:</b> {d['name']}<br>"
            f"Email: <a href='mailto:{d['email']}'>{d['email']}</a><br>"
            f"Source: <a href='{d['repo']}'>{d['repo'].removeprefix('https://')}</a><br>"
            f"Web: <a href='{d['web']}'>{d['web'].removeprefix('https://')}</a></p>"
            f"<p><b>License:</b> {LICENSE} "
            "(<a href='https://www.apache.org/licenses/LICENSE-2.0'>apache.org/licenses/LICENSE-2.0</a>)</p>"
            f"<p style='color:#9aa4b2'>Copyright 2026 {d['name']}.<br>"
            "Shortcuts: Space connect · M sound · S snapshot · R record · G grid · E events · "
            "mouse wheel / + − 0 zoom · F11 fullscreen · Esc exit fullscreen</p>")
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        box.exec()

    def toggle_fullscreen(self):
        if self.kiosk and self._kiosk_home():
            return
        if self.isFullScreen():
            self.exit_fullscreen()
        else:
            self.menuBar().hide()
            self.toolbar.hide()
            self.statusBar().hide()
            self._dock_was_visible = self.events_dock.isVisible()
            self.events_dock.hide()
            self.showFullScreen()

    def exit_fullscreen(self):
        if self.locked:
            return
        if self.isFullScreen():
            self.showNormal()
            self.menuBar().show()
            self.toolbar.show()
            self.statusBar().show()
            if getattr(self, "_dock_was_visible", False):
                self.events_dock.show()

    def _toggle_overlay(self, on):
        self.settings.show_overlay = on
        self._save()
        self._refresh_views()

    def _open_dir(self, d: Path):
        d.mkdir(parents=True, exist_ok=True)
        os.startfile(str(d))  # noqa: S606

    # ================================================================ window / tray
    def show_window(self):
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(0, self.ensure_sessions)

    def _notification_clicked(self):
        self.show_window()
        if self._notify_cam:
            self.select_camera(self._notify_cam)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == e.Type.WindowStateChange and self._ready and self.locked and not self.isFullScreen():
            QTimer.singleShot(0, self.enter_kiosk)
        if e.type() == e.Type.WindowStateChange and self._ready:
            QTimer.singleShot(0, self.ensure_sessions)  # minimized → stop rendering

    def showEvent(self, e):
        super().showEvent(e)
        if self._ready:
            QTimer.singleShot(0, self.ensure_sessions)

    def hideEvent(self, e):
        super().hideEvent(e)
        if self._ready and not getattr(self, "_down", False):
            QTimer.singleShot(0, self.ensure_sessions)

    def closeEvent(self, e):
        if self.kiosk and not self._really_quit:
            e.ignore()
            if self.locked:
                QTimer.singleShot(0, self.enter_kiosk)
            return
        if self.settings.close_to_tray and self.tray_ok and not self._really_quit:
            e.ignore()
            self.exit_fullscreen()
            self.hide()
            self.ensure_sessions()
            if not self.settings.tray_hint_shown:
                self.settings.tray_hint_shown = True
                self._save()
                self.tray.showMessage(APP_NAME, "Still running in the tray — monitoring continues.\n"
                                      "Right-click the tray icon → Exit to quit.",
                                      QSystemTrayIcon.MessageIcon.Information, 6000)
            return
        self._shutdown()
        super().closeEvent(e)

    def quit_app(self):
        if self.locked:
            return
        self._really_quit = True
        self._shutdown()
        QApplication.quit()

    def _shutdown(self):
        if getattr(self, "_down", False):
            return
        self._down = True
        self.sab.stop()
        self.alarm.stop(emit=False)
        keep_system_awake(False)
        self.audio.stop()
        for s in self.sessions.values():
            s.set_manual(False)
            s.stop()
        wait_all_threads(4000)
        self.tray.hide()


def main() -> int:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"SysIPCamView.{__version__}")
        except (AttributeError, OSError):
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    apply_dark_theme(app)
    app.setWindowIcon(make_icon())
    w = MainWindow(start_minimized="--minimized" in sys.argv, kiosk="--kiosk" in sys.argv)
    w._app_ref = app
    return app.exec()

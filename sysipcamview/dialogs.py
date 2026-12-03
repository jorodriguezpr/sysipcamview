# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Camera editor and application settings dialogs."""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import unquote

from PySide6.QtCore import Qt, QThread, QTime, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QSlider, QSpinBox, QTableWidget, QTabWidget,
                               QTimeEdit, QVBoxLayout, QWidget)

from . import config as cfg
from . import storage
from .alarm import SOUND_CHOICES
from .onvif import OnvifClient, discover

MOTION_LABELS = {
    "off": "Off",
    "onvif": "Camera's detector (ONVIF events)",
    "software": "Software (image change)",
    "both": "Both (camera + software)",
}
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class Task(QThread):
    """Run a blocking function off the UI thread."""
    done = Signal(object, object)  # result, error

    def __init__(self, fn, *args, parent=None):
        super().__init__(parent)
        self._fn, self._args = fn, args

    def run(self):
        try:
            self.done.emit(self._fn(*self._args), None)
        except Exception as e:  # noqa: BLE001
            self.done.emit(None, e)


# ====================================================================== camera dialog
class CameraDialog(QDialog):
    def __init__(self, parent=None, camera: cfg.Camera | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit camera" if camera else "Add camera")
        self.setMinimumWidth(600)
        self._tasks: list[Task] = []
        self._orig = camera
        self.info_text = camera.info if camera else ""

        self.name = QLineEdit(camera.name if camera else "")
        self.name.setPlaceholderText("e.g. Front door")
        self.host = QComboBox()
        self.host.setEditable(True)
        self.host.setCurrentText(camera.host if camera else "")
        self.host.lineEdit().setPlaceholderText("Camera IP address, e.g. 192.168.1.100")
        self.find_btn = QPushButton("Find cameras")
        self.find_btn.clicked.connect(self._find)
        hrow = QHBoxLayout()
        hrow.addWidget(self.host, 1)
        hrow.addWidget(self.find_btn)

        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(camera.onvif_port if camera else 8899)
        self.user = QLineEdit(camera.user if camera else "")
        self.password = QLineEdit(camera.password if camera else "")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        show = QCheckBox("Show")
        show.toggled.connect(lambda on: self.password.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        prow = QHBoxLayout()
        prow.addWidget(self.password, 1)
        prow.addWidget(show)

        self.detect_btn = QPushButton("Detect streams (ONVIF)")
        self.detect_btn.clicked.connect(self._detect)
        self.status = QLabel("")
        self.status.setWordWrap(True)

        self.streams = QListWidget()
        self.streams.setMinimumHeight(90)
        for s in (camera.streams if camera else []):
            self._add_stream(s.label, s.uri)
        self.manual = QLineEdit()
        self.manual.setPlaceholderText("rtsp://192.168.1.100:554/stream1  (credentials are added automatically)")
        add = QPushButton("Add URL")
        add.clicked.connect(self._add_manual)
        rem = QPushButton("Remove")
        rem.clicked.connect(lambda: [self.streams.takeItem(self.streams.row(i)) for i in self.streams.selectedItems()])
        mrow = QHBoxLayout()
        mrow.addWidget(self.manual, 1)
        mrow.addWidget(add)
        mrow.addWidget(rem)

        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("IP / host", hrow)
        form.addRow("ONVIF port", self.port)
        form.addRow("User", self.user)
        form.addRow("Password", prow)

        # ---- monitoring
        mon = QGroupBox("Monitoring && motion")
        mf = QFormLayout(mon)
        self.monitor = QCheckBox("Keep monitoring in the background (also when not shown or the window is in the tray)")
        self.monitor.setChecked(camera.monitor if camera else True)
        self.motion_src = QComboBox()
        for k, label in MOTION_LABELS.items():
            self.motion_src.addItem(label, k)
        self.motion_src.setCurrentIndex(list(MOTION_LABELS).index(camera.motion_source if camera else "both"))
        self.sens = QSlider(Qt.Orientation.Horizontal)
        self.sens.setRange(1, 10)
        self.sens.setValue(camera.motion_sensitivity if camera else 5)
        self.sens_lbl = QLabel()
        self.sens.valueChanged.connect(lambda v: self.sens_lbl.setText(f"{v}/10"))
        self.sens_lbl.setText(f"{self.sens.value()}/10")
        srow = QHBoxLayout()
        srow.addWidget(QLabel("low"))
        srow.addWidget(self.sens, 1)
        srow.addWidget(QLabel("high"))
        srow.addWidget(self.sens_lbl)
        self.m_record = QCheckBox("Record automatically when motion is detected")
        self.m_record.setChecked(camera.motion_record if camera else True)
        self.m_notify = QCheckBox("Show a Windows notification")
        self.m_notify.setChecked(camera.motion_notify if camera else True)
        mf.addRow(self.monitor)
        mf.addRow("Motion detection", self.motion_src)
        mf.addRow("Software sensitivity", srow)
        mf.addRow(self.m_record)
        mf.addRow(self.m_notify)
        self.motion_src.currentIndexChanged.connect(self._motion_ui)

        # ---- alarm sound
        alarm = QGroupBox("Alarm sound on motion")
        af = QFormLayout(alarm)
        c = camera
        self.a_sound = QComboBox()
        for k, label in SOUND_CHOICES.items():
            self.a_sound.addItem(label, k)
        self.a_sound.setCurrentIndex(max(0, self.a_sound.findData(c.alarm_sound if c else "chime")))
        self.a_file = QLineEdit(c.alarm_file if c else "")
        self.a_file.setPlaceholderText("Choose a .wav or .mp3 file")
        self.a_browse = QPushButton("Browse…")
        self.a_browse.clicked.connect(self._browse_sound)
        frow = QHBoxLayout()
        frow.addWidget(self.a_file, 1)
        frow.addWidget(self.a_browse)
        self.a_vol = QSlider(Qt.Orientation.Horizontal)
        self.a_vol.setRange(5, 100)
        self.a_vol.setValue(c.alarm_volume if c else 100)
        self.a_vol_lbl = QLabel(f"{self.a_vol.value()}%")
        self.a_vol.valueChanged.connect(lambda v: self.a_vol_lbl.setText(f"{v}%"))
        self.a_test = QPushButton("▶ Test")
        self.a_test.setCheckable(True)
        self.a_test.toggled.connect(self._test_sound)
        vrow = QHBoxLayout()
        vrow.addWidget(self.a_vol, 1)
        vrow.addWidget(self.a_vol_lbl)
        vrow.addWidget(self.a_test)
        self.a_repeat = QCheckBox("Repeat until I stop it — stop automatically after")
        self.a_repeat.setChecked(c.alarm_repeat if c else False)
        self.a_max = QSpinBox()
        self.a_max.setRange(1, 120)
        self.a_max.setSuffix(" min")
        self.a_max.setValue(c.alarm_max_minutes if c else 5)
        rrow = QHBoxLayout()
        rrow.addWidget(self.a_repeat)
        rrow.addWidget(self.a_max)
        rrow.addStretch(1)
        self.a_hours = QCheckBox("Only between")
        self.a_hours.setChecked(c.alarm_hours_only if c else False)
        self.a_from = QTimeEdit(QTime.fromString(c.alarm_from if c else "22:00", "HH:mm"))
        self.a_to = QTimeEdit(QTime.fromString(c.alarm_to if c else "07:00", "HH:mm"))
        for te in (self.a_from, self.a_to):
            te.setDisplayFormat("HH:mm")
        hrow2 = QHBoxLayout()
        hrow2.addWidget(self.a_hours)
        hrow2.addWidget(self.a_from)
        hrow2.addWidget(QLabel("and"))
        hrow2.addWidget(self.a_to)
        hrow2.addWidget(QLabel("(e.g. at night; otherwise always)"))
        hrow2.addStretch(1)
        af.addRow("Sound", self.a_sound)
        af.addRow("File", frow)
        af.addRow("Alarm volume", vrow)
        af.addRow(rrow)
        af.addRow(hrow2)
        self.alarm_box = alarm
        self._alarm_player = None
        for sig in (self.a_sound.currentIndexChanged, self.a_repeat.toggled, self.a_hours.toggled):
            sig.connect(self._motion_ui)
        self._motion_ui()

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)

        conn = QWidget()
        cl = QVBoxLayout(conn)
        cl.addLayout(form)
        cl.addWidget(self.detect_btn)
        cl.addWidget(QLabel("Video streams (first one is the default):"))
        cl.addWidget(self.streams)
        cl.addLayout(mrow)
        mot = QWidget()
        ml = QVBoxLayout(mot)
        ml.addWidget(mon)
        ml.addWidget(alarm)
        ml.addStretch(1)
        self.tabs = QTabWidget()
        self.tabs.addTab(conn, "Connection")
        self.tabs.addTab(mot, "Motion && alarm")
        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs)
        lay.addWidget(self.status)
        lay.addWidget(bb)

    def _motion_ui(self):
        src = self.motion_src.currentData()
        self.sens.setEnabled(src in ("software", "both"))
        self.m_record.setEnabled(src != "off")
        self.m_notify.setEnabled(src != "off")
        if not hasattr(self, "alarm_box"):
            return
        self.alarm_box.setEnabled(src != "off")
        snd = self.a_sound.currentData()
        on = snd != "none"
        for w in (self.a_vol, self.a_test, self.a_repeat, self.a_hours):
            w.setEnabled(on)
        self.a_file.setEnabled(snd == "custom")
        self.a_browse.setEnabled(snd == "custom")
        self.a_max.setEnabled(on and self.a_repeat.isChecked())
        self.a_from.setEnabled(on and self.a_hours.isChecked())
        self.a_to.setEnabled(on and self.a_hours.isChecked())

    def _browse_sound(self):
        start = self.a_file.text() or (r"C:\Windows\Media" if os.path.isdir(r"C:\Windows\Media") else "")
        f, _ = QFileDialog.getOpenFileName(self, "Choose alarm sound", start,
                                           "Audio files (*.wav *.mp3 *.ogg *.m4a *.wma *.flac);;All files (*)")
        if f:
            self.a_file.setText(f)

    def _test_sound(self, on: bool):
        from .alarm import AlarmPlayer, sound_path
        if self._alarm_player is None:
            self._alarm_player = AlarmPlayer(self)
            self._alarm_player.active_changed.connect(
                lambda playing, _cid: (not playing) and self.a_test.isChecked() and self.a_test.setChecked(False))
        if not on:
            self._alarm_player.stop(emit=False)
            self.a_test.setText("▶ Test")
            return
        path = sound_path(self.camera())
        if path is None:
            self.status.setText("Choose a sound file first." if self.a_sound.currentData() == "custom" else "")
            self.a_test.setChecked(False)
            return
        self.a_test.setText("■ Stop")
        self._alarm_player.play(path, self.a_vol.value(), self.a_repeat.isChecked(), 8)

    def done(self, r):
        if self._alarm_player:
            self._alarm_player.stop(emit=False)
        super().done(r)

    def _run(self, fn, cb, *args):
        t = Task(fn, *args, parent=self)
        t.done.connect(cb)
        t.finished.connect(lambda: self._tasks.remove(t))
        self._tasks.append(t)
        t.start()

    def _find(self):
        self.find_btn.setEnabled(False)
        self.status.setText("Searching the network for ONVIF cameras…")
        self._run(discover, self._found, 3.0)

    def _found(self, res, err):
        self.find_btn.setEnabled(True)
        if err or not res:
            self.status.setText(f"No cameras found ({err})" if err else "No ONVIF cameras answered.")
            return
        current = self.host.currentText()
        self.host.clear()
        for ip, xaddr in res:
            self.host.addItem(ip, xaddr)
        self.host.setCurrentText(current or res[0][0])
        self.status.setText("Found: " + ", ".join(ip for ip, _ in res))
        for ip, xaddr in res:
            if ip == (current or res[0][0]):
                self._port_from_xaddr(xaddr)

    def _port_from_xaddr(self, xaddr: str):
        try:
            hostport = xaddr.split("/")[2]
            if ":" in hostport:
                self.port.setValue(int(hostport.split(":")[1]))
        except (IndexError, ValueError):
            pass

    def _detect(self):
        host = self.host.currentText().strip()
        if not host:
            self.status.setText("Enter the camera IP first.")
            return
        self.detect_btn.setEnabled(False)
        self.status.setText(f"Contacting ONVIF service on {host}:{self.port.value()}…")
        client = OnvifClient(host, self.port.value(), self.user.text().strip(), self.password.text())
        self._run(client.probe, self._detected)

    def _detected(self, info, err):
        self.detect_btn.setEnabled(True)
        if err:
            self.status.setText(f"<span style='color:#ff6b6b'>{err}</span>")
            return
        self.info_text = " ".join(x for x in (info.manufacturer, info.model,
                                              f"fw {info.firmware}" if info.firmware else "") if x)
        if not info.profiles:
            self.status.setText(f"{self.info_text}: no stream profiles reported. Add an RTSP URL manually.")
            return
        self.streams.clear()
        for p in info.profiles:
            self._add_stream(p.label(), p.stream_uri)
        self.status.setText(f"<span style='color:#5fd37a'>✓ {self.info_text} — {len(info.profiles)} stream(s) found</span>")
        if not self.name.text().strip():
            self.name.setText(info.model or self.host.currentText())

    def _add_stream(self, label: str, uri: str):
        it = QListWidgetItem(f"{label}    {uri}")
        it.setData(Qt.ItemDataRole.UserRole, (label, uri))
        self.streams.addItem(it)

    def _add_manual(self):
        u = self.manual.text().strip()
        if not u.startswith("rtsp://"):
            self.status.setText("The URL must start with rtsp://")
            return
        if "@" in u.split("/", 3)[2]:  # store credentials separately, never inside the URL
            creds, rest = u[7:].split("@", 1)
            if ":" in creds and not self.user.text():
                cu, cp = creds.split(":", 1)
                self.user.setText(unquote(cu))
                self.password.setText(unquote(cp))
            u = "rtsp://" + rest
        self._add_stream(u.rsplit("/", 1)[-1] or "Stream", u)
        self.manual.clear()

    def _accept(self):
        if not self.host.currentText().strip():
            self.status.setText("Enter the camera IP.")
            return
        if self.streams.count() == 0:
            self.status.setText("Click “Detect streams (ONVIF)” or add an RTSP URL.")
            return
        self.accept()

    def camera(self) -> cfg.Camera:
        streams = [cfg.Stream(*self.streams.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.streams.count())]
        host = self.host.currentText().strip()
        o = self._orig
        return cfg.Camera(
            name=self.name.text().strip() or host, host=host, onvif_port=self.port.value(),
            user=self.user.text().strip(), password=self.password.text(), streams=streams, info=self.info_text,
            id=o.id if o else "", stream_index=min(o.stream_index, len(streams) - 1) if o else 0,
            monitor=self.monitor.isChecked(), motion_source=self.motion_src.currentData(),
            motion_sensitivity=self.sens.value(), motion_record=self.m_record.isChecked(),
            motion_notify=self.m_notify.isChecked(),
            alarm_sound=self.a_sound.currentData(), alarm_file=self.a_file.text().strip(),
            alarm_volume=self.a_vol.value(), alarm_repeat=self.a_repeat.isChecked(),
            alarm_max_minutes=self.a_max.value(), alarm_hours_only=self.a_hours.isChecked(),
            alarm_from=self.a_from.time().toString("HH:mm"), alarm_to=self.a_to.time().toString("HH:mm"))


# ====================================================================== settings dialog
class _DaysWidget(QWidget):
    def __init__(self, days: list[int]):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 0, 4, 0)
        lay.setSpacing(2)
        self.boxes = []
        for i, n in enumerate(DAY_NAMES):
            b = QCheckBox(n)
            b.setChecked(i in days)
            lay.addWidget(b)
            self.boxes.append(b)

    def days(self) -> list[int]:
        return [i for i, b in enumerate(self.boxes) if b.isChecked()]


class SettingsDialog(QDialog):
    def __init__(self, settings: cfg.Settings, busy_paths: set[str], parent=None, sab=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumSize(760, 520)
        self.s = settings
        self.busy = busy_paths
        self.sab = sab
        self._tasks: list[Task] = []
        tabs = QTabWidget()
        tabs.addTab(self._general(), "General")
        tabs.addTab(self._motion(), "Motion && alerts")
        tabs.addTab(self._recording(), "Recording")
        tabs.addTab(self._schedule(), "Schedule")
        if sab is not None:
            tabs.addTab(self._sysaibrain(), "SysAiBrain")
        tabs.addTab(self._kiosk(), "Kiosk")
        self.tabs = tabs
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(bb)

    # ---------------------------------------------------------- tabs
    def _general(self):
        w = QWidget()
        f = QFormLayout(w)
        self.autoconnect = QCheckBox("Connect automatically when the app starts")
        self.autoconnect.setChecked(self.s.autoconnect)
        self.tray = QCheckBox("Closing the window keeps SysIPCamView running in the system tray")
        self.tray.setChecked(self.s.close_to_tray)
        self.startup = QCheckBox("Start with Windows (minimized to the tray)")
        self.startup.setChecked(self.s.start_with_windows)
        self.grid_sub = QCheckBox("Grid view uses the low-resolution sub-stream (less CPU/network; "
                                  "recordings made while in grid are then low-res too)")
        self.grid_sub.setChecked(self.s.grid_use_substream)
        self.overlay = QCheckBox("Show camera name and time on the video")
        self.overlay.setChecked(self.s.show_overlay)
        self.awake = QCheckBox("Keep the PC from going to sleep while cameras are monitored "
                               "(needed for night alarms; the screen can still turn off)")
        self.awake.setChecked(self.s.keep_awake)
        for x in (self.autoconnect, self.tray, self.startup, self.awake, self.grid_sub, self.overlay):
            f.addRow(x)
        return w

    def _kiosk(self):
        w = QWidget()
        f = QFormLayout(w)
        self.kiosk_view = QComboBox()
        self.kiosk_view.addItem("All cameras (grid)", "grid")
        for c in self.s.cameras:
            self.kiosk_view.addItem(f"Only: {c.name}", c.id)
        self.kiosk_view.setCurrentIndex(max(0, self.kiosk_view.findData(self.s.kiosk_view)))
        f.addRow("The kiosk screen shows", self.kiosk_view)
        self.pin_state = QLabel()
        self.pin_new = QLineEdit()
        self.pin_new2 = QLineEdit()
        for e in (self.pin_new, self.pin_new2):
            e.setEchoMode(QLineEdit.EchoMode.Password)
            e.setPlaceholderText("at least 4 characters")
        self._pin_clear = False
        rm = QPushButton("Remove PIN")
        rm.clicked.connect(lambda: (setattr(self, "_pin_clear", True), self.pin_new.clear(), self.pin_new2.clear(),
                                    self._pin_show()))
        f.addRow("Unlock PIN", self.pin_state)
        f.addRow("New PIN", self.pin_new)
        f.addRow("Repeat new PIN", self.pin_new2)
        f.addRow("", rm)
        self._pin_show()
        note = QLabel(
            "<b>Kiosk mode</b> fills the screen with the cameras. Viewers can watch, double-click a camera to "
            "enlarge it, mute, stop an alarm, take a snapshot and zoom, but they can't close the app or change "
            "anything. <b>Ctrl+Shift+K</b> + the PIN opens your menu (Settings, add a camera, normal window, "
            "restart, sign out).<br><br>"
            "Start it with <code>SysIPCamView.exe --kiosk</code>, or let the installer's <i>Set up this PC as a "
            "camera kiosk</i> do everything: a dedicated Windows user that signs in by itself and only sees "
            "SysIPCamView. Monitoring, alarms, recording and the SysAiBrain link keep working in kiosk mode.")
        note.setWordWrap(True)
        note.setTextFormat(Qt.TextFormat.RichText)
        note.setStyleSheet("color:#9aa4b2")
        f.addRow(note)
        return w

    def _pin_show(self):
        has = bool(self.s.kiosk_pin) and not self._pin_clear
        self.pin_state.setText("✓ PIN set" if has else
                               "⚠ No PIN - anyone who knows Ctrl+Shift+K can open the kiosk menu")

    def accept(self):
        a, b = self.pin_new.text(), self.pin_new2.text()
        if a or b:
            msg = "The two PINs are different." if a != b else ("The PIN needs at least 4 characters." if len(a) < 4 else "")
            if msg:
                from PySide6.QtWidgets import QMessageBox
                self.tabs.setCurrentIndex(self.tabs.count() - 1)
                QMessageBox.warning(self, "Kiosk PIN", msg)
                return
        super().accept()

    def _motion(self):
        w = QWidget()
        f = QFormLayout(w)
        self.pre = QSpinBox()
        self.pre.setRange(0, 15)
        self.pre.setSuffix(" s")
        self.pre.setValue(self.s.pre_seconds)
        self.post = QSpinBox()
        self.post.setRange(5, 600)
        self.post.setSuffix(" s")
        self.post.setValue(self.s.post_seconds)
        self.cool = QSpinBox()
        self.cool.setRange(0, 3600)
        self.cool.setSuffix(" s")
        self.cool.setValue(self.s.notify_cooldown)
        self.sound = QCheckBox("Play alarm sounds (master switch)")
        self.sound.setChecked(self.s.motion_sound)
        self.show_cam = QCheckBox("When an alarm sounds, bring SysIPCamView to the front, show that camera "
                                  "and turn the screen on")
        self.show_cam.setChecked(self.s.alarm_show_camera)
        f.addRow("Record before motion (pre-buffer)", self.pre)
        f.addRow("Keep recording after motion stops", self.post)
        f.addRow("Minimum time between alerts", self.cool)
        f.addRow(self.sound)
        f.addRow(self.show_cam)
        note = QLabel("Detection type, sensitivity, auto-record and the alarm sound (which sound, volume, "
                      "repeat, night hours) are set per camera: Camera → Edit camera → Motion & alarm. "
                      "Stop a ringing alarm with the red STOP ALARM button, the A key, or the tray menu.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9aa4b2")
        f.addRow(note)
        return w

    def _recording(self):
        w = QWidget()
        f = QFormLayout(w)
        self.rec_dir = QLineEdit(str(self.s.recordings))
        self.snap_dir = QLineEdit(str(self.s.snapshots))
        f.addRow("Recordings folder", self._dir_row(self.rec_dir))
        f.addRow("Snapshots folder", self._dir_row(self.snap_dir))
        self.segment = QSpinBox()
        self.segment.setRange(1, 240)
        self.segment.setSuffix(" min")
        self.segment.setValue(self.s.segment_minutes)
        f.addRow("Split long recordings every", self.segment)
        self.days = QSpinBox()
        self.days.setRange(0, 3650)
        self.days.setSpecialValueText("keep forever")
        self.days.setSuffix(" days")
        self.days.setValue(self.s.retention_days)
        f.addRow("Delete recordings older than", self.days)
        self.gb = QDoubleSpinBox()
        self.gb.setRange(0, 100000)
        self.gb.setDecimals(1)
        self.gb.setSpecialValueText("unlimited")
        self.gb.setSuffix(" GB")
        self.gb.setValue(self.s.max_storage_gb)
        f.addRow("Maximum space for recordings", self.gb)
        self.usage = QLabel()
        clean = QPushButton("Clean up now")
        clean.clicked.connect(self._clean)
        row = QHBoxLayout()
        row.addWidget(self.usage, 1)
        row.addWidget(clean)
        f.addRow("Current usage", row)
        note = QLabel("When a limit is reached the oldest recordings are deleted first. "
                      "Recordings in progress are never deleted. Snapshots are never deleted.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9aa4b2")
        f.addRow(note)
        self._update_usage()
        return w

    def _schedule(self):
        w = QWidget()
        v = QVBoxLayout(w)
        info = QLabel("Continuous recording during these time windows (end before start = overnight).")
        info.setStyleSheet("color:#9aa4b2")
        v.addWidget(info)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["On", "Camera", "Days", "From", "To"])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for c in (0, 1, 3, 4):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        add = QPushButton("Add schedule")
        add.clicked.connect(lambda: self._add_sched(None))
        rem = QPushButton("Remove selected")
        rem.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()) if self.table.currentRow() >= 0 else None)
        row.addWidget(add)
        row.addWidget(rem)
        row.addStretch(1)
        v.addLayout(row)
        for sc in self.s.schedules:
            self._add_sched(sc)
        if not self.s.cameras:
            add.setEnabled(False)
        return w

    def _sysaibrain(self):
        """This PC as the camera agent of a SysAiBrain family (sab.py)."""
        from .sab import default_name

        w = QWidget()
        f = QFormLayout(w)
        intro = QLabel("SysAiBrain is the family's AI companion. Linked, this PC lets the family see these cameras in the "
                       "SysAiBrain Care app (a snapshot, or live view in home monitoring), and sends a photo when there is "
                       "motion while the avatar is in home monitoring mode. Only pictures and camera names are sent — "
                       "never camera addresses or passwords. Which cameras are used, and when, is chosen in SysAiBrain → "
                       "Settings → 📹 IP cameras (family owner).")
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#9aa4b2")
        f.addRow(intro)
        self.sab_status = QLabel()
        f.addRow("Status", self.sab_status)
        self.sab_on = QCheckBox("Work for SysAiBrain (alerts, snapshots, live view)")
        self.sab_on.setChecked(self.s.sab_enabled)
        f.addRow(self.sab_on)
        self.sab_server = QLineEdit(self.s.sab_server)
        f.addRow("Server", self.sab_server)
        self.sab_name = QLineEdit(self.s.sab_name)
        self.sab_name.setPlaceholderText(default_name())
        f.addRow("This PC's name in SysAiBrain", self.sab_name)
        self.sab_code = QLineEdit()
        self.sab_code.setPlaceholderText("8-character code from SysAiBrain → Settings → 📹 IP cameras → Link a camera PC")
        self.sab_code.setMaxLength(12)
        self.sab_link = QPushButton("Link")
        self.sab_link.clicked.connect(self._sab_pair)
        row = QHBoxLayout()
        row.addWidget(self.sab_code, 1)
        row.addWidget(self.sab_link)
        f.addRow("Link code", row)
        self.sab_unlink = QPushButton("Unlink this PC")
        self.sab_unlink.clicked.connect(self._sab_unlink)
        f.addRow(self.sab_unlink)
        note = QLabel("Keep this PC on and SysIPCamView running (it can stay in the tray, and can start with Windows). "
                      "Cameras opened only for SysAiBrain do not record and do not sound the alarm on this PC.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9aa4b2")
        f.addRow(note)
        self.sab.status_changed.connect(self._sab_show)
        self._sab_show()
        return w

    def _sab_show(self, *_):
        linked = bool(self.s.sab_token)
        self.sab_status.setText(self.sab.status if linked else "Not linked")
        self.sab_unlink.setEnabled(linked)
        self.sab_link.setText("Link again" if linked else "Link")

    def _sab_pair(self):
        from .sab import SabError, default_name, pair

        code = "".join(ch for ch in self.sab_code.text().upper() if ch.isalnum())
        if len(code) != 8:
            self.sab_status.setText("⚠ The code has 8 letters and numbers")
            return
        self.sab_link.setEnabled(False)
        self.sab_status.setText("Linking…")

        def done(res, err):
            self.sab_link.setEnabled(True)
            if err is not None:
                self.sab_status.setText(f"⚠ {err if isinstance(err, SabError) else 'Could not link: ' + str(err)}")
                return
            self.s.sab_server = res["server"]
            self.s.sab_token = res["token"]
            self.s.sab_enabled = True
            self.s.sab_name = self.sab_name.text().strip()
            cfg.save(self.s)
            self.sab_server.setText(self.s.sab_server)
            self.sab_on.setChecked(True)
            self.sab_code.clear()
            self.sab.restart()
            self.sab_status.setText(f"✓ Linked to {res.get('family') or 'the family'}")

        self._run(pair, done, self.sab_server.text().strip(), code, self.sab_name.text().strip() or default_name())

    def _sab_unlink(self):
        self.sab.unlink()
        self.sab_on.setChecked(False)
        self._sab_show()

    def _run(self, fn, cb, *args):
        t = Task(fn, *args, parent=self)
        t.done.connect(cb)
        t.finished.connect(lambda: self._tasks.remove(t) if t in self._tasks else None)
        self._tasks.append(t)
        t.start()

    def done(self, r):
        if self.sab is not None:
            try:
                self.sab.status_changed.disconnect(self._sab_show)
            except (RuntimeError, TypeError):
                pass
        for t in list(self._tasks):
            t.wait(15000)
        super().done(r)

    # ---------------------------------------------------------- helpers
    def _dir_row(self, edit: QLineEdit):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(edit, 1)
        b = QPushButton("Browse…")
        b.clicked.connect(lambda: (d := QFileDialog.getExistingDirectory(self, "Choose folder", edit.text())) and edit.setText(d))
        h.addWidget(b)
        o = QPushButton("Open")
        o.clicked.connect(lambda: (Path(edit.text()).mkdir(parents=True, exist_ok=True), os.startfile(edit.text())))
        h.addWidget(o)
        return w

    def _add_sched(self, sc: cfg.Schedule | None):
        sc = sc or cfg.Schedule(camera_id=self.s.cameras[0].id if self.s.cameras else "")
        r = self.table.rowCount()
        self.table.insertRow(r)
        on = QCheckBox()
        on.setChecked(sc.enabled)
        cell = QWidget()
        cl = QHBoxLayout(cell)
        cl.setContentsMargins(8, 0, 0, 0)
        cl.addWidget(on)
        self.table.setCellWidget(r, 0, cell)
        cam = QComboBox()
        for c in self.s.cameras:
            cam.addItem(c.name, c.id)
        idx = cam.findData(sc.camera_id)
        cam.setCurrentIndex(max(idx, 0))
        self.table.setCellWidget(r, 1, cam)
        self.table.setCellWidget(r, 2, _DaysWidget(sc.days))
        for col, val in ((3, sc.start), (4, sc.end)):
            te = QTimeEdit(QTime.fromString(val, "HH:mm"))
            te.setDisplayFormat("HH:mm")
            self.table.setCellWidget(r, col, te)
        self.table.setRowHeight(r, 34)

    def _update_usage(self):
        n, b = storage.usage(Path(self.rec_dir.text()))
        size = f"{b / 1024 ** 3:.2f} GB" if b >= 1024 ** 3 else f"{b / 1024 ** 2:.1f} MB"
        self.usage.setText(f"{n} recordings, {size}")

    def _clean(self):
        deleted = storage.cleanup(Path(self.rec_dir.text()), self.days.value(), self.gb.value(), self.busy)
        self._update_usage()
        self.usage.setText(self.usage.text() + f"  —  deleted {len(deleted)}")

    # ---------------------------------------------------------- apply
    def apply(self):
        s = self.s
        s.autoconnect = self.autoconnect.isChecked()
        s.close_to_tray = self.tray.isChecked()
        startup_changed = s.start_with_windows != self.startup.isChecked()
        s.start_with_windows = self.startup.isChecked()
        s.grid_use_substream = self.grid_sub.isChecked()
        s.show_overlay = self.overlay.isChecked()
        s.pre_seconds = self.pre.value()
        s.post_seconds = self.post.value()
        s.notify_cooldown = self.cool.value()
        s.motion_sound = self.sound.isChecked()
        s.alarm_show_camera = self.show_cam.isChecked()
        s.keep_awake = self.awake.isChecked()
        default_rec = str(cfg._user_folder("Videos"))
        default_snap = str(cfg._user_folder("Pictures"))
        s.record_dir = "" if self.rec_dir.text().strip() in ("", default_rec) else self.rec_dir.text().strip()
        s.snapshot_dir = "" if self.snap_dir.text().strip() in ("", default_snap) else self.snap_dir.text().strip()
        s.segment_minutes = self.segment.value()
        s.retention_days = self.days.value()
        s.max_storage_gb = self.gb.value()
        if self.sab is not None:
            s.sab_enabled = self.sab_on.isChecked() and bool(s.sab_token)
            s.sab_server = self.sab_server.text().strip().rstrip("/") or s.sab_server
            s.sab_name = self.sab_name.text().strip()
        scheds = []
        for r in range(self.table.rowCount()):
            on = self.table.cellWidget(r, 0).findChild(QCheckBox).isChecked()
            cam = self.table.cellWidget(r, 1).currentData()
            days = self.table.cellWidget(r, 2).days()
            start = self.table.cellWidget(r, 3).time().toString("HH:mm")
            end = self.table.cellWidget(r, 4).time().toString("HH:mm")
            if cam:
                scheds.append(cfg.Schedule(camera_id=cam, days=days, start=start, end=end, enabled=on))
        s.schedules = scheds
        s.kiosk_view = self.kiosk_view.currentData() or "grid"
        if self.pin_new.text() and self.pin_new.text() == self.pin_new2.text() and len(self.pin_new.text()) >= 4:
            s.kiosk_pin = cfg.hash_pin(self.pin_new.text())
        elif self._pin_clear:
            s.kiosk_pin = ""
        return startup_changed

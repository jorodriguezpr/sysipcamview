# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Per-user settings in %APPDATA%\\SysIPCamView\\config.json.

Passwords are encrypted with Windows DPAPI (bound to the current Windows user),
so the JSON file never contains them in clear text.
"""
from __future__ import annotations

import base64
import ctypes
import datetime as _dt
import uuid
import ctypes.wintypes as wt
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import APP_NAME


def config_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def _user_folder(kind: str) -> Path:
    """Windows' real Pictures / Videos folder (follows OneDrive redirection)."""
    from PySide6.QtCore import QStandardPaths as SP

    loc = SP.StandardLocation.PicturesLocation if kind == "Pictures" else SP.StandardLocation.MoviesLocation
    base = SP.writableLocation(loc) or str(Path.home() / kind)
    return Path(base) / APP_NAME


# ------------------------------------------------------------------ DPAPI
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    inp = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, None, None, None, 0x1, ctypes.byref(out)):  # UI_FORBIDDEN
        raise OSError("DPAPI operation failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def encrypt_secret(s: str) -> str:
    if not s:
        return ""
    if sys.platform == "win32":
        return "dpapi:" + base64.b64encode(_dpapi(s.encode(), True)).decode()
    return "b64:" + base64.b64encode(s.encode()).decode()


def decrypt_secret(s: str) -> str:
    try:
        if s.startswith("dpapi:"):
            return _dpapi(base64.b64decode(s[6:]), False).decode()
        if s.startswith("b64:"):
            return base64.b64decode(s[4:]).decode()
    except (OSError, ValueError):
        return ""
    return s


# ------------------------------------------------------------------ model
@dataclass
class Stream:
    label: str
    uri: str  # rtsp:// URL WITHOUT credentials (they are added at connect time)


MOTION_SOURCES = ("off", "onvif", "software", "both")


@dataclass
class Camera:
    name: str
    host: str
    onvif_port: int = 8899
    user: str = ""
    password: str = ""  # clear text in memory only
    streams: list[Stream] = field(default_factory=list)
    stream_index: int = 0
    info: str = ""  # manufacturer/model text from ONVIF
    id: str = ""
    # monitoring
    monitor: bool = True             # keep connected in background (motion + schedule) even when not shown
    motion_source: str = "both"      # off | onvif (camera's detector) | software (frame difference) | both
    motion_sensitivity: int = 5      # 1 (low) .. 10 (high), software detector
    motion_record: bool = True       # auto-record when motion is detected
    motion_notify: bool = True       # Windows notification
    # alarm sound on motion
    alarm_sound: str = "chime"       # none | alarm | siren | beeps | chime | custom
    alarm_file: str = ""             # custom .wav/.mp3
    alarm_volume: int = 100          # 0-100, independent from the live-audio volume
    alarm_repeat: bool = False       # loop until stopped
    alarm_max_minutes: int = 5       # auto-stop a repeating alarm
    alarm_hours_only: bool = False   # only sound between alarm_from and alarm_to
    alarm_from: str = "22:00"
    alarm_to: str = "07:00"

    def alarm_armed(self, now: _dt.datetime) -> bool:
        if self.alarm_sound == "none":
            return False
        if not self.alarm_hours_only:
            return True
        return Schedule(self.id, list(range(7)), self.alarm_from, self.alarm_to).active(now)

    def __post_init__(self):
        if not self.id:
            self.id = uuid.uuid4().hex[:12]
        if self.motion_source not in MOTION_SOURCES:
            self.motion_source = "both"


@dataclass
class Schedule:
    camera_id: str
    days: list[int] = field(default_factory=lambda: list(range(7)))  # 0 = Monday
    start: str = "22:00"
    end: str = "06:00"
    enabled: bool = True

    def active(self, now: _dt.datetime) -> bool:
        if not self.enabled:
            return False
        try:
            sh, sm = map(int, self.start.split(":"))
            eh, em = map(int, self.end.split(":"))
        except ValueError:
            return False
        start, end, cur = sh * 60 + sm, eh * 60 + em, now.hour * 60 + now.minute
        if start == end:  # whole day
            return now.weekday() in self.days
        if start < end:
            return now.weekday() in self.days and start <= cur < end
        # overnight window: belongs to the day it starts on
        if cur >= start:
            return now.weekday() in self.days
        return (now.weekday() - 1) % 7 in self.days and cur < end


@dataclass
class Settings:
    cameras: list[Camera] = field(default_factory=list)
    schedules: list[Schedule] = field(default_factory=list)
    last_camera: int = 0
    snapshot_dir: str = ""
    record_dir: str = ""
    autoconnect: bool = True
    show_overlay: bool = True
    audio_enabled: bool = True
    volume: int = 80  # 0-100
    view_mode: str = "single"        # single | grid
    grid_use_substream: bool = False   # True saves CPU, but grid-time recordings are low-res
    # motion
    pre_seconds: int = 5
    post_seconds: int = 20
    notify_cooldown: int = 60        # seconds between notifications per camera
    motion_sound: bool = True        # master switch for alarm sounds
    alarm_show_camera: bool = True   # bring the window to the front on an alarm
    keep_awake: bool = False         # stop Windows from sleeping while monitoring
    # recording management
    segment_minutes: int = 30        # split long recordings
    retention_days: int = 14         # 0 = keep forever
    max_storage_gb: float = 50.0     # 0 = unlimited
    # app
    close_to_tray: bool = True
    start_with_windows: bool = False
    tray_hint_shown: bool = False
    # SysAiBrain link (sab.py): this PC as the family's camera agent
    sab_enabled: bool = False
    sab_server: str = "https://sysaibrain.com"
    sab_token: str = ""              # clear text in memory only (DPAPI in the file, like camera passwords)
    sab_name: str = ""               # how SysAiBrain lists this PC ('' = the computer name)
    # kiosk mode (--kiosk / --kiosk-shell, kiosk.py)
    kiosk_view: str = "grid"         # what the kiosk screen shows: "grid" or a camera id
    kiosk_pin: str = ""              # salted PBKDF2 hash of the unlock PIN ("" = no PIN set)

    @property
    def snapshots(self) -> Path:
        return Path(self.snapshot_dir) if self.snapshot_dir else _user_folder("Pictures")

    @property
    def recordings(self) -> Path:
        return Path(self.record_dir) if self.record_dir else _user_folder("Videos")


def set_start_with_windows(enabled: bool) -> None:
    """Add/remove the HKCU Run entry (starts minimized to the tray)."""
    if sys.platform != "win32":
        return
    import winreg

    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                         winreg.KEY_SET_VALUE)
    try:
        if enabled:
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}" --minimized'
            else:
                pyw = Path(sys.executable).with_name("pythonw.exe")
                launcher = Path(__file__).resolve().parent.parent / "SysIPCamView.pyw"
                cmd = f'"{pyw}" "{launcher}" --minimized'
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
    finally:
        winreg.CloseKey(key)


_PIN_ITER = 200_000


def hash_pin(pin: str) -> str:
    """kiosk unlock PIN -> 'pbkdf2$<iterations>$<salt>$<hash>' (the PIN itself is never stored)"""
    import hashlib
    salt = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, _PIN_ITER)
    return f"pbkdf2${_PIN_ITER}${salt.hex()}${h.hex()}"


def check_pin(stored: str, pin: str) -> bool:
    import hashlib
    import hmac
    try:
        kind, it, salt, h = stored.split("$")
        if kind != "pbkdf2":
            return False
        got = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(got.hex(), h)
    except (ValueError, TypeError):
        return False


def events_log() -> Path:
    return config_dir() / "events.log"


def _path() -> Path:
    return config_dir() / "config.json"


def load() -> Settings:
    p = _path()
    if not p.exists():
        return Settings()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    cams = []
    for c in raw.get("cameras", []):
        streams = [Stream(**s) for s in c.pop("streams", [])]
        c["password"] = decrypt_secret(c.get("password", ""))
        known = {k: v for k, v in c.items() if k in Camera.__dataclass_fields__}
        cams.append(Camera(streams=streams, **known))
    scheds = []
    for sc in raw.get("schedules", []):
        try:
            scheds.append(Schedule(**{k: v for k, v in sc.items() if k in Schedule.__dataclass_fields__}))
        except TypeError:
            pass
    s = Settings(cameras=cams, schedules=scheds)
    for k in Settings.__dataclass_fields__:
        if k not in ("cameras", "schedules") and k in raw:
            setattr(s, k, raw[k])
    s.sab_token = decrypt_secret(s.sab_token or "")
    return s


def save(s: Settings) -> None:
    data = asdict(s)
    for c in data["cameras"]:
        c["password"] = encrypt_secret(c["password"])
    data["sab_token"] = encrypt_secret(data.get("sab_token") or "")
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, _path())

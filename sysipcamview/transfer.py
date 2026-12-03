# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Export / import the camera setup (.sipcv file) - e.g. from your own Windows user to the kiosk user.

Camera passwords are DPAPI-encrypted per Windows user in config.json, so another user cannot read them. The export
file therefore carries them encrypted with a passphrase the owner chooses (scrypt key + HMAC-SHA256 keystream,
encrypt-then-MAC). Without a passphrase the file has no passwords (they are typed again after the import).
Never exported: the SysAiBrain link (pairing is per PC), folders, PIN.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from dataclasses import asdict

from . import __version__
from . import config as cfg

FORMAT = "sysipcamview-cameras"
EXT = ".sipcv"


def _keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    k = hashlib.scrypt(passphrase.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=64)
    return k[:32], k[32:]


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out, i = bytearray(), 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
        i += 1
    return bytes(out[:n])


def seal(data: bytes, passphrase: str) -> dict:
    salt, nonce = os.urandom(16), os.urandom(16)
    ek, mk = _keys(passphrase, salt)
    ct = bytes(a ^ b for a, b in zip(data, _stream(ek, nonce, len(data))))
    tag = hmac.new(mk, b"sipcv1" + nonce + ct, hashlib.sha256).digest()
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return {"kdf": "scrypt-32768-8-1", "salt": b(salt), "nonce": b(nonce), "data": b(ct), "tag": b(tag)}


def unseal(box: dict, passphrase: str) -> bytes:
    try:
        salt, nonce, ct, tag = (base64.b64decode(box[k]) for k in ("salt", "nonce", "data", "tag"))
    except (KeyError, ValueError, TypeError) as e:
        raise ValueError("the file is damaged") from e
    ek, mk = _keys(passphrase, salt)
    if not hmac.compare_digest(hmac.new(mk, b"sipcv1" + nonce + ct, hashlib.sha256).digest(), tag):
        raise ValueError("wrong passphrase (or the file was changed)")
    return bytes(a ^ b for a, b in zip(ct, _stream(ek, nonce, len(ct))))


def export_cameras(s: cfg.Settings, path: str, passphrase: str = "") -> int:
    cams = []
    for c in s.cameras:
        d = asdict(c)
        d.pop("password", None)
        cams.append(d)
    out = {"format": FORMAT, "version": 1, "app": __version__, "cameras": cams,
           "schedules": [asdict(x) for x in s.schedules if any(c.id == x.camera_id for c in s.cameras)],
           "kiosk_view": s.kiosk_view}
    if passphrase:
        secrets = {c.id: c.password for c in s.cameras if c.password}
        out["passwords"] = seal(json.dumps(secrets).encode(), passphrase)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    os.replace(tmp, path)
    return len(cams)


def read_file(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError(f"could not read the file: {e}") from e
    if not isinstance(raw, dict) or raw.get("format") != FORMAT:
        raise ValueError("this is not a SysIPCamView camera export")
    return raw


def has_passwords(raw: dict) -> bool:
    return "passwords" in raw


def load_cameras(raw: dict, passphrase: str = "") -> tuple[list[cfg.Camera], list[cfg.Schedule], str]:
    secrets = json.loads(unseal(raw["passwords"], passphrase)) if has_passwords(raw) else {}
    cams = []
    for c in raw.get("cameras", []):
        c = dict(c)
        streams = [cfg.Stream(**st) for st in c.pop("streams", []) if isinstance(st, dict)]
        known = {k: v for k, v in c.items() if k in cfg.Camera.__dataclass_fields__ and k != "password"}
        cam = cfg.Camera(streams=streams, **known)
        cam.password = secrets.get(cam.id, "")
        cams.append(cam)
    ids = {c.id for c in cams}
    scheds = []
    for x in raw.get("schedules", []):
        try:
            sc = cfg.Schedule(**{k: v for k, v in x.items() if k in cfg.Schedule.__dataclass_fields__})
        except TypeError:
            continue
        if sc.camera_id in ids:
            scheds.append(sc)
    return cams, scheds, str(raw.get("kiosk_view") or "grid")


def apply(s: cfg.Settings, cams: list[cfg.Camera], scheds: list[cfg.Schedule], kiosk_view: str, replace: bool) -> None:
    """replace=True: the imported cameras become the whole list. False: same camera (id) is updated, others added."""
    if replace:
        s.cameras = list(cams)
        s.schedules = list(scheds)
        s.last_camera = 0
    else:
        by_id = {c.id: i for i, c in enumerate(s.cameras)}
        for c in cams:
            if c.id in by_id:
                s.cameras[by_id[c.id]] = c
            else:
                s.cameras.append(c)
        ids = {c.id for c in cams}
        s.schedules = [x for x in s.schedules if x.camera_id not in ids] + list(scheds)
    if kiosk_view == "grid" or any(c.id == kiosk_view for c in s.cameras):
        s.kiosk_view = kiosk_view

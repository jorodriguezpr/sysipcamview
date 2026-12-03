# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Kiosk mode.

  SysIPCamView.exe --kiosk         fullscreen camera screen that viewers cannot close or change.
                                   Ctrl+Shift+K + PIN opens the owner's menu.
  SysIPCamView.exe --kiosk-shell   watchdog used as the kiosk user's Windows shell (setup-kiosk.ps1): starts
                                   --kiosk and starts it again whenever it closes or crashes; stops on "Sign out".
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

EXIT_SIGN_OUT = 77            # the app asks the watchdog to stop (the user is signing out)
UNLOCK_KEYS = "Ctrl+Shift+K"
MAX_TRIES, LOCK_SECONDS = 5, 60


def child_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--kiosk"]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return [pyw if os.path.exists(pyw) else sys.executable, os.path.join(root, "SysIPCamView.pyw"), "--kiosk"]


def watchdog(cmd: list[str] | None = None, sleep=time.sleep, runs: int | None = None) -> int:
    """Keep the kiosk app running. Quick repeated failures back off up to a minute (no busy loop)."""
    cmd = cmd or child_command()
    fails = 0
    n = 0
    while runs is None or n < runs:
        n += 1
        t0 = time.monotonic()
        try:
            rc = subprocess.call(cmd)
        except OSError:
            rc = -1
        if rc == EXIT_SIGN_OUT:
            return 0
        fails = fails + 1 if time.monotonic() - t0 < 15 else 0
        sleep(min(60, 2 + 5 * fails))
    return 0


def sign_out_windows() -> None:
    if sys.platform == "win32":
        subprocess.Popen(["shutdown", "/l"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# ------------------------------------------------------------------ owner's menu (Qt only from here)
def unlock_dialog(parent, settings):
    """PIN prompt + owner's menu. Returns the chosen action or None:
    'settings' | 'add' | 'normal' | 'restart' | 'signout'"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog, QGridLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

    from . import config as cfg

    st = parent.__dict__.setdefault("_kiosk_pin_state", {"fails": 0, "until": 0.0})
    d = QDialog(parent)
    d.setWindowTitle("SysIPCamView kiosk")
    d.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    d.setMinimumWidth(420)
    lay = QVBoxLayout(d)
    choice = {"v": None}
    menu = QGridLayout()
    buttons = []
    for i, (key, text) in enumerate((("import", "📥  Import cameras"), ("add", "➕  Add camera"),
                                     ("settings", "⚙  Settings"), ("normal", "🗔  Normal window (until restart)"),
                                     ("restart", "↻  Restart SysIPCamView"), ("signout", "⏻  Sign out of Windows"))):
        b = QPushButton(text)
        b.setMinimumHeight(40)
        b.clicked.connect(lambda _=False, k=key: (choice.__setitem__("v", k), d.accept()))
        menu.addWidget(b, i // 2, i % 2)
        buttons.append(b)
    cancel = QPushButton("Cancel")
    cancel.clicked.connect(d.reject)

    def show_menu(note=""):
        if note:
            n = QLabel(note)
            n.setWordWrap(True)
            n.setStyleSheet("color:#f0b429")
            lay.addWidget(n)
        lay.addLayout(menu)
        lay.addWidget(cancel)
        for b in buttons + [cancel]:
            b.show()                       # added to a dialog that is already open

    if not settings.kiosk_pin:
        show_menu("No kiosk PIN is set, so anyone who knows this key combination can open this menu. "
                  "Set a PIN in Settings → Kiosk.")
    else:
        msg = QLabel("Enter the kiosk PIN")
        pin = QLineEdit()
        pin.setEchoMode(QLineEdit.EchoMode.Password)
        pin.setMinimumHeight(36)
        ok = QPushButton("Unlock")
        lay.addWidget(msg)
        lay.addWidget(pin)
        lay.addWidget(ok)
        lay.addWidget(cancel)

        def try_pin():
            now = time.monotonic()
            if now < st["until"]:
                msg.setText(f"Too many wrong PINs - wait {int(st['until'] - now) + 1} s")
                return
            if cfg.check_pin(settings.kiosk_pin, pin.text()):
                st["fails"] = 0
                for w in (msg, pin, ok):
                    w.hide()
                lay.removeWidget(cancel)
                show_menu()
                return
            st["fails"] += 1
            pin.clear()
            if st["fails"] >= MAX_TRIES:
                st["fails"], st["until"] = 0, now + LOCK_SECONDS
                msg.setText(f"Too many wrong PINs - locked for {LOCK_SECONDS} s")
            else:
                msg.setText(f"Wrong PIN ({MAX_TRIES - st['fails']} tries left)")

        ok.clicked.connect(try_pin)
        pin.returnPressed.connect(try_pin)
    d.exec()
    return choice["v"]

# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Windowless launcher (used by the desktop shortcut, 'Start with Windows', the kiosk shell and PyInstaller)."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

if "--kiosk-shell" in sys.argv:                 # watchdog only: never loads Qt
    from sysipcamview.kiosk import watchdog  # noqa: E402
    sys.exit(watchdog())

from sysipcamview.app import main  # noqa: E402

sys.exit(main())

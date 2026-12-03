# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
import sys

if "--kiosk-shell" in sys.argv:                 # watchdog only: never loads Qt
    from sysipcamview.kiosk import watchdog
    sys.exit(watchdog())

from sysipcamview.app import main

sys.exit(main())

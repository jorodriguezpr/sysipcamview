# SysIPCamView

Viewer and recorder for **RTSP / ONVIF IP cameras**: a Windows desktop app, plus an Android app for watching the same cameras on your local network.

![SysIPCamView grid view](screenshots/desktop-grid.png)

*All screenshots use demo cameras with drawn test pictures and documentation-only addresses (192.0.2.x). They show no real cameras or homes.*

- **Desktop (Windows 10/11):** live view, grid of all cameras, motion detection with alarm sounds, motion and scheduled recording with automatic clean-up, background monitoring in the tray, and a kiosk mode for a PC that only shows the cameras.
- **Android (7.0 and later):** live view of your cameras on the **local network** (same Wi-Fi or LAN), with motion alarms and per-camera sound.

Installation and building: see **[INSTALL.md](INSTALL.md)**.

---

## Desktop app (Windows)

| | |
|---|---|
| **Live view** | RTSP over TCP with low latency, H.264/H.265, auto-reconnect, main and sub-stream |
| **Live audio** | 🔊 / `M`, volume slider; the buffer is capped at about 300 ms |
| **Digital zoom / pan** | Mouse wheel (up to 8×) and drag to pan, with a mini-map; `+` `-` `0` keys. Snapshots save what you see at full resolution |
| **Grid view** | `G`: all cameras side by side. Click a tile to select it, double-click to open it alone. Tiles are decoded at tile size to save CPU |
| **Find cameras** | ONVIF discovery on the local network and stream detection (*Detect streams*), or type the RTSP address by hand |
| **Motion detection** | Per camera: the camera's own detector (ONVIF events), software (image difference), or both. The software detector ignores the camera's clock area and brightness jumps (IR switch). Sensitivity 1–10 |
| **Motion alerts** | Red border and MOTION badge, a Windows notification (click it to jump to the camera), sound, and a cooldown |
| **Alarm sound on motion** | Per camera: built-in **Alarm clock / Siren / Triple beep / Chime**, or any WAV/MP3. Own volume per camera, repeat until stopped (with an auto-stop limit), and optional hours, e.g. 22:00–07:00. On an alarm the window comes to the front showing that camera. Stop it with the red **STOP ALARM** bar, the `A` key, a click on the video, or the tray menu |
| **Auto-record on motion** | Includes 5 s **before** the motion (pre-buffer) and keeps recording 20 s after it ends (both adjustable) |
| **Scheduled recording** | Per camera, by day of week and time range, including overnight windows |
| **Recording management** | Long recordings are split (30 min by default). Old recordings are deleted by age (14 days) and by total size (50 GB), oldest first. Files being written and snapshots are never deleted |
| **Background monitoring** | Closing the window keeps the app running in the tray; motion detection, recording and schedules continue. *Start with Windows* is optional, and *Keep PC awake* stops Windows from sleeping while cameras are monitored |
| **Events panel** | `E`: motion, recordings and snapshots. Double-click an entry to open the file |
| **Export / import cameras** | File → Export cameras… writes a `.sipcv` file. Camera passwords are only included when you choose a passphrase, and then they are encrypted |
| **Kiosk mode** | `--kiosk`: a full-screen camera screen that viewers cannot close or change. **Ctrl+Shift+K** + PIN opens the owner's menu |

Recordings keep the original video and audio, with no re-encoding. They are `.mov` files (fragmented, so a file stays playable even if the PC loses power) or `.mkv`, saved in `Videos\SysIPCamView`. Snapshots go in `Pictures\SysIPCamView`. Both folders can be changed in Settings.

Shortcuts: `Space` connect · `S` snapshot · `R` record · `M` sound · `G` grid · `E` events · `A` stop alarm · `F11` fullscreen · `Esc` · `Ctrl+,` settings

| Single camera with digital zoom | Camera: connection |
|---|---|
| ![Single camera, zoomed](screenshots/desktop-single-zoom.png) | ![Camera connection settings](screenshots/desktop-camera-connection.png) |

| Camera: motion and alarm | Settings: motion and alerts |
|---|---|
| ![Per-camera motion and alarm settings](screenshots/desktop-camera-motion-alarm.png) | ![Motion and alerts settings](screenshots/desktop-settings-motion-and-alerts.png) |

| Settings: recording | Settings: kiosk |
|---|---|
| ![Recording settings](screenshots/desktop-settings-recording.png) | ![Kiosk settings](screenshots/desktop-settings-kiosk.png) |

### Kiosk mode

`SysIPCamView.exe --kiosk` fills the screen with the cameras: the grid of all cameras, or one camera (Settings → Kiosk).

- **Viewers can:** watch, double-click a camera to enlarge it, mute, stop an alarm, take a snapshot and zoom.
- **Viewers can't:** close or minimize it, leave full screen, open Settings, or add, edit or remove cameras.
- **To unlock:** **Ctrl+Shift+K** + the PIN opens the owner's menu: Import cameras, Add camera, Settings, Normal window, Restart, Sign out. Five wrong PINs lock it for 60 s. The PIN is stored as a salted hash.

**A PC that only shows the cameras (Windows 10/11 Pro).** Windows' own kiosk wizard only offers Store apps and Edge. The installer's option *Set up this PC as a camera kiosk* runs `kiosk/setup-kiosk.ps1`, which does the same for SysIPCamView:
- a standard local user `camview` that signs in automatically when the PC starts;
- for that user only, Windows starts `SysIPCamView.exe --kiosk-shell` instead of the desktop, and a watchdog restarts the camera screen if it ever closes;
- no Task Manager, no screen lock, no screen saver, no sleep.

To leave the kiosk: Ctrl+Shift+K + PIN → Sign out, and **hold Shift** while it signs out. To undo it: Start menu → *Remove SysIPCamView kiosk setup*, or uninstall.

### SysAiBrain link (optional)

A PC running SysIPCamView can act as the camera agent of a [SysAiBrain](https://sysaibrain.com) family: caregivers then see these cameras in the SysAiBrain Care app and get alerts on motion. It is off by default (Settings → SysAiBrain) and needs a one-time link code from SysAiBrain.

- **Outgoing only:** HTTPS requests to the SysAiBrain server; no router changes, no open ports.
- **What is sent:** camera names and pictures only. Camera addresses, users and passwords never leave the PC.
- The link token is encrypted with Windows DPAPI, like the camera passwords.

![SysAiBrain settings](screenshots/desktop-settings-sysaibrain.png)

### Privacy and security

- Settings are stored per Windows user in `%APPDATA%\SysIPCamView\config.json`. Camera passwords are encrypted with Windows DPAPI: only the same Windows user on the same PC can decrypt them.
- The app talks only to your cameras, plus the SysAiBrain server if you link it. There is no telemetry.

---

## Android app

The Android app shows the same cameras on a phone or tablet. **It connects only to cameras on your local network:** private addresses such as `192.168.x.x`, `10.x.x.x` and `172.16–31.x.x`, link-local addresses, and local host names that resolve to them. Any other address is refused, and the app includes no remote-access or tunnel feature.

| | |
|---|---|
| **Live view** | RTSP over TCP, main and sub-stream, automatic reconnect |
| **Grid and full screen** | All cameras side by side; double-tap a camera to open it full screen |
| **Per-camera sound** | Turn the camera microphone on or off per camera (long-press → Sound on/off) |
| **Motion alarm** | Per camera: on/off, sensitivity 1–10, sound (Alarm clock / Siren / Triple beep / Chime), volume, ring time and alarm hours. A notification with a **Stop** button, and a red banner in the app. Works while the camera screen is open |
| **Enable / disable cameras** | Long-press a tile to switch a camera off without deleting it |
| **Import from the desktop** | **Import** reads the desktop app's camera export (`.sipcv`) |
| **Encrypted settings** | Camera list and passwords are kept in Android's encrypted storage (Android Keystore) |
| **SysAiBrain link** | Optional and experimental (Settings → SysAiBrain) |

| Cameras | Full screen | Camera menu |
|---|---|---|
| ![Android grid](screenshots/android-grid.png) | ![Android full screen](screenshots/android-fullscreen.png) | ![Android camera menu](screenshots/android-menu.png) |

| Camera settings | Motion alarm | Settings and About |
|---|---|---|
| ![Android camera editor](screenshots/android-camera-edit.png) | ![Android motion alarm](screenshots/android-camera-alarm.png) | ![Android settings](screenshots/android-settings.png) |

---

## Project layout

| Path | What it is |
|---|---|
| `sysipcamview/` | Desktop app (Python 3.12, PySide6, PyAV/FFmpeg, NumPy) |
| `tests/` | Desktop tests (kiosk, export/import, SysAiBrain protocol, GUI smoke test) |
| `kiosk/setup-kiosk.ps1` | Kiosk PC setup for Windows 10/11 Pro |
| `installer/SysIPCamView.iss` | Windows installer (Inno Setup 6) |
| `build/make_assets.py`, `build_exe.bat` | Icon, version resource and the single-file `SysIPCamView.exe` (PyInstaller) |
| `android/` | Android app (Kotlin, Media3/ExoPlayer, Gradle) |

## Developer

**Jose Rodriguez Arroyo**: [jrpcone@gmail.com](mailto:jrpcone@gmail.com) · [microrepair.net](https://microrepair.net) · [github.com/jorodriguezpr](https://github.com/jorodriguezpr)

## License

Copyright 2026 Jose Rodriguez Arroyo.

Licensed under the **Apache License, Version 2.0**. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
You may not use this project except in compliance with the License. Unless required by
applicable law or agreed to in writing, software distributed under the License is distributed
on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.

Third-party components (PySide6, PyAV/FFmpeg, NumPy, AndroidX, Media3, OkHttp and others) keep their own licenses; see [NOTICE](NOTICE).

# Installing SysIPCamView

- [Desktop app (Windows 10/11)](#desktop-app-windows-1011)
  - [With the installer](#with-the-installer)
  - [Portable .exe](#portable-exe)
  - [From source](#from-source)
  - [Building the .exe and the installer](#building-the-exe-and-the-installer)
  - [Kiosk PC](#kiosk-pc-windows-1011-pro)
- [Android app](#android-app)
- [Adding your cameras](#adding-your-cameras)
- [Troubleshooting](#troubleshooting)

## Desktop app (Windows 10/11)

### With the installer

1. Download `SysIPCamView-Setup-<version>.exe` from the repository's **Releases** page.
2. Run it. Windows may show *"Windows protected your PC"* because the installer is not code-signed: choose **More info → Run anyway**.
3. Choose the options:
   - **Create a desktop shortcut** (optional).
   - **Set up this PC as a camera kiosk:** leave this unticked unless the PC should show only the cameras. See [Kiosk PC](#kiosk-pc-windows-1011-pro).
4. Start **SysIPCamView** from the Start menu.

SysIPCamView is installed in `C:\Program Files\SysIPCamView`. Uninstall it from Settings → Apps. Your settings in `%APPDATA%\SysIPCamView` and your recordings are kept.

### Portable .exe

`SysIPCamView.exe` from the Releases page is a single file: copy it to any Windows 10/11 PC and run it. It needs no Python and no installer.

Option `--minimized` starts it hidden in the system tray. *Start with Windows* (Settings → General) uses it.

### From source

Requirements: Windows 10/11 and **Python 3.12** (`py -3.12` must work).

```bat
git clone https://github.com/jorodriguezpr/sysipcamview.git
cd sysipcamview
SysIPCamView.bat
```

The first run creates a virtual environment in `.venv` and installs the requirements (PySide6, PyAV, NumPy). Later runs start the app directly. To run it with a console instead:

```bat
.venv\Scripts\python.exe -m sysipcamview
```

Tests (they use a temporary settings folder, never your own):

```bat
set QT_QPA_PLATFORM=offscreen
.venv\Scripts\python.exe tests\kiosk_test.py
.venv\Scripts\python.exe tests\smoke_gui.py
```

### Building the .exe and the installer

1. `build_exe.bat` builds the single-file `dist\SysIPCamView.exe` with PyInstaller (icon and version information included).
2. For the installer, install [Inno Setup 6](https://jrsoftware.org/isinfo.php), then run:

   ```bat
   "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" /DAppVersion=2.3.2 /DExeDir=..\dist installer\SysIPCamView.iss
   ```

   Use the path where Inno Setup is installed on your PC; it may be under `C:\Program Files (x86)\Inno Setup 6`. The installer is written to `installer\out\SysIPCamView-Setup-<version>.exe`.

### Kiosk PC (Windows 10/11 Pro)

For a PC that should show only the cameras, for example a screen at a reception desk:

1. Install SysIPCamView on that PC and tick **Set up this PC as a camera kiosk**. You can also do it later: Start menu → *SysIPCamView Kiosk* → *SysIPCamView kiosk setup*.
2. The setup creates a standard local user `camview` that signs in automatically. For that user, Windows shows only SysIPCamView, with no desktop, taskbar or Task Manager.
3. Restart the PC. It signs in as `camview` and shows the cameras.
4. Press **Ctrl+Shift+K** to open the owner's menu. Add or import your cameras, then set a PIN in Settings → Kiosk.

To bring your cameras from another PC: in your normal SysIPCamView, use **File → Export cameras…** with a passphrase. Copy the `.sipcv` file to the kiosk PC, then use **Ctrl+Shift+K → Import cameras**.

To leave the kiosk: Ctrl+Shift+K + PIN → **Sign out**, and **hold Shift** while it signs out. To undo the setup: Start menu → *Remove SysIPCamView kiosk setup*, or uninstall SysIPCamView.

## Android app

The Android app connects **only to cameras on your local network** (the same Wi-Fi or LAN as the cameras). It has no remote access.

Requirements: Android 7.0 or later.

### Install an APK

1. Download the `.apk` from the repository's **Releases** page, or build it yourself (below).
2. On the phone, open the file and allow installing apps from that source when Android asks.
3. Open **SysIPCamView**, allow notifications (needed for the motion alarm), and add or import your cameras.

### Build it yourself

Requirements: JDK 17 or later and the Android SDK (platform 35, build tools 35). The easiest way to get both is Android Studio.

```bat
cd android
set ANDROID_HOME=%LOCALAPPDATA%\Android\Sdk
gradlew.bat assembleDebug
```

The APK is written to `android\app\build\outputs\apk\debug\app-debug.apk`. You can also open the `android` folder in Android Studio and press **Run**.

Unit tests: `gradlew.bat testDebugUnitTest`.

A debug build is signed with your own debug key. For a release build, create your own signing key and add a `signingConfig` to `android/app/build.gradle.kts`. Never commit the key.

## Adding your cameras

**Desktop:** Camera → **Add camera**.
1. Type the camera's IP address, or press **Find cameras** to search the local network (ONVIF).
2. Enter the camera's user name and password.
3. Press **Detect streams (ONVIF)**, or add the RTSP address by hand, for example `rtsp://192.168.1.100:554/stream1`. The user name and password are added automatically.

**Android:** **Add camera** with the IP address, RTSP port (usually 554), user name, password and stream paths. Or use **Import** with a camera export from the desktop app. The desktop export holds no passwords unless you exported with a passphrase: if a camera asks for one, long-press its tile → Edit.

The RTSP path depends on the camera brand. Check the camera's manual, or use ONVIF detection on the desktop.

## Troubleshooting

| Problem | What to try |
|---|---|
| A camera stays on *Connecting…* | Check the IP address, the RTSP port (usually 554), and the user name and password. Open the same RTSP address in VLC to confirm the camera answers |
| Android: *"… is not on the local network"* | The app only connects to local addresses. Use the camera's LAN address (e.g. `192.168.1.100`), and make sure the phone is on the same Wi-Fi |
| No sound | Turn on sound for that camera (desktop: 🔊 / `M`; Android: long-press → Sound on). Some cameras send no audio on the sub-stream |
| No motion alarm at night (desktop) | Turn on Settings → General → **Keep the PC from going to sleep while cameras are monitored**, and check the camera's alarm hours |
| No motion alarm (Android) | Allow notifications for the app, check that the alarm is armed (Settings, or the **Alarm** button), and keep the camera screen open |
| Grid view uses a lot of CPU (desktop) | Settings → General → **Grid view uses the low-resolution sub-stream** |

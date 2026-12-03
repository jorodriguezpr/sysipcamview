@echo off
rem Copyright 2026 Jose Rodriguez Arroyo
rem SPDX-License-Identifier: Apache-2.0
rem Build a single portable dist\SysIPCamView.exe (no Python needed on the target PC).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv || goto :error
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :error
)
".venv\Scripts\python.exe" -m pip install -q pyinstaller || goto :error
".venv\Scripts\python.exe" build\make_assets.py || goto :error
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name SysIPCamView ^
    --icon "%~dp0build\SysIPCamView.ico" ^
    --version-file "%~dp0build\version_info.txt" ^
    --workpath build\work --specpath build --distpath dist ^
    --exclude-module tkinter ^
    SysIPCamView.pyw || goto :error
echo.
echo Built: %~dp0dist\SysIPCamView.exe
exit /b 0
:error
echo BUILD FAILED
exit /b 1

@echo off
rem Copyright 2026 Jose Rodriguez Arroyo
rem SPDX-License-Identifier: Apache-2.0
rem Launch SysIPCamView (no console window). First run creates the venv.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Setting up SysIPCamView, please wait...
    py -3.12 -m venv .venv || python -m venv .venv
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
start "" ".venv\Scripts\pythonw.exe" -m sysipcamview

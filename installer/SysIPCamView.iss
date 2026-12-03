; Copyright 2026 Jose Rodriguez Arroyo
; SPDX-License-Identifier: Apache-2.0
; SysIPCamView - Windows installer (Inno Setup 6)
; Developer: Jose Rodriguez Arroyo <jrpcone@gmail.com> - Apache License 2.0
; Build (after build_exe.bat):  ISCC.exe /DAppVersion=<version> /DExeDir=..\dist installer\SysIPCamView.iss
; It builds nothing itself: it packs <ExeDir>\SysIPCamView.exe into installer\out\.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef ExeDir
  #define ExeDir "..\dist"
#endif

#define AppName "SysIPCamView"
#define AppExe "SysIPCamView.exe"
#define AppPublisher "Jose Rodriguez Arroyo"
#define AppUrl "https://github.com/jorodriguezpr/sysipcamview"

[Setup]
; Never change AppId: upgrades and the uninstaller find the installed copy by it.
AppId={{6F3C2A91-5B7E-4D8A-9C14-2E7B0D5F8A63}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}
VersionInfoVersion={#AppVersion}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Setup
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
; Program Files for every user: the kiosk user runs the same copy
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupIconFile=..\build\SysIPCamView.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
OutputDir=out
OutputBaseFilename={#AppName}-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[CustomMessages]
english.Kiosk=Set up this PC as a camera kiosk (a dedicated Windows user signs in by itself and only sees SysIPCamView)
spanish.Kiosk=Configurar esta PC como quiosco de cámaras (un usuario de Windows dedicado entra solo y únicamente ve SysIPCamView)
english.KioskGroup=Kiosk:
spanish.KioskGroup=Quiosco:
english.KioskSetup=SysIPCamView kiosk setup
spanish.KioskSetup=Configurar quiosco de SysIPCamView
english.KioskRemove=Remove SysIPCamView kiosk setup
spanish.KioskRemove=Quitar quiosco de SysIPCamView
english.KioskRun=Setting up the camera kiosk...
spanish.KioskRun=Configurando el quiosco de cámaras...

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "kiosk"; Description: "{cm:Kiosk}"; GroupDescription: "{cm:KioskGroup}"; Flags: unchecked

[Files]
Source: "{#ExeDir}\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\kiosk\setup-kiosk.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
; the setup script needs administrator rights: these shortcuts ask for them (UAC)
Name: "{autoprograms}\{#AppName} Kiosk\{cm:KioskSetup}"; Filename: "powershell.exe"; \
  Parameters: "-NoProfile -WindowStyle Hidden -Command ""Start-Process powershell.exe -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \""{app}\setup-kiosk.ps1\""'"""; \
  IconFilename: "{app}\{#AppExe}"
Name: "{autoprograms}\{#AppName} Kiosk\{cm:KioskRemove}"; Filename: "powershell.exe"; \
  Parameters: "-NoProfile -WindowStyle Hidden -Command ""Start-Process powershell.exe -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \""{app}\setup-kiosk.ps1\"" -Remove'"""; \
  IconFilename: "{app}\{#AppExe}"

[Run]
; the installer already runs as administrator; the window asks for the kiosk user's password
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup-kiosk.ps1"""; \
  StatusMsg: "{cm:KioskRun}"; Tasks: kiosk; Flags: waituntilterminated
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; \
  Flags: nowait postinstall skipifsilent; Tasks: not kiosk

[UninstallRun]
; the kiosk user's screen points at this copy: give it the normal desktop back before the files go
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup-kiosk.ps1"" -Remove -NoPause"; \
  Flags: runhidden waituntilterminated; RunOnceId: "SysIPCamViewKioskRemove"

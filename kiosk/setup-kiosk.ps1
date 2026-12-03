# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
  Make this Windows 10/11 Pro PC a SysIPCamView camera kiosk (or undo it with -Remove).

.DESCRIPTION
  Windows' own kiosk wizard (Settings > Accounts > Other users > Set up a kiosk) only offers Store apps and
  Microsoft Edge, and Shell Launcher (for desktop apps) exists only in Enterprise/Education. This script gives
  Windows Pro the same result:
    1. a standard local user (default "camview") - created if it does not exist
    2. that user signs in automatically when the PC starts (the password is kept as an encrypted LSA secret,
       the way Sysinternals Autologon does it - never as plain text in the registry)
    3. for that user ONLY, Windows starts SysIPCamView instead of the desktop (no taskbar, Start menu or desktop):
       "SysIPCamView.exe --kiosk-shell", which keeps the camera screen running and restarts it if it ever closes
    4. that user cannot open Task Manager or lock the PC; no screen saver
    5. the screen and the PC never go to sleep (power plan, plugged in)
  Your own (administrator) account is not changed.

  Getting out: in the kiosk press Ctrl+Shift+K + PIN > "Sign out of Windows" (or Ctrl+Alt+Del > Sign out) and
  HOLD SHIFT while it signs out - the sign-in screen appears instead of the automatic kiosk sign-in.

.PARAMETER User      Name of the kiosk user (default camview).
.PARAMETER Exe       Path of SysIPCamView.exe (default: the one next to this script).
.PARAMETER Remove    Undo everything except the user account itself (and the power settings).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File "C:\Program Files\SysIPCamView\setup-kiosk.ps1"
  powershell -ExecutionPolicy Bypass -File "C:\Program Files\SysIPCamView\setup-kiosk.ps1" -Remove
#>
param(
    [string]$User = "camview",
    [string]$Exe = (Join-Path $PSScriptRoot "SysIPCamView.exe"),
    [switch]$Remove,
    [switch]$NoPause                      # used by the uninstaller
)
$ErrorActionPreference = "Stop"

function Say($t, $c = "Gray") { Write-Host $t -ForegroundColor $c }
function Done($ok) {
    if ($Host.Name -eq "ConsoleHost" -and -not $NoPause) { Write-Host ""; Read-Host "Press Enter to close" | Out-Null }
    exit $(if ($ok) { 0 } else { 1 })
}

$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Say "Run this as administrator (right-click > Run as administrator)." Red; Done $false
}
if ($User -notmatch '^[A-Za-z0-9._-]{1,20}$') { Say "User name: letters, digits, . _ - (max 20)." Red; Done $false }

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class SipcvKiosk {
    [StructLayout(LayoutKind.Sequential)] struct LSA_UNICODE_STRING { public ushort Length; public ushort MaximumLength; public IntPtr Buffer; }
    [StructLayout(LayoutKind.Sequential)] struct LSA_OBJECT_ATTRIBUTES { public int Length; public IntPtr RootDirectory; public IntPtr ObjectName; public uint Attributes; public IntPtr SecurityDescriptor; public IntPtr SecurityQualityOfService; }
    [DllImport("advapi32.dll")] static extern uint LsaOpenPolicy(IntPtr system, ref LSA_OBJECT_ATTRIBUTES attr, uint access, out IntPtr handle);
    [DllImport("advapi32.dll")] static extern uint LsaStorePrivateData(IntPtr policy, ref LSA_UNICODE_STRING key, IntPtr data);
    [DllImport("advapi32.dll")] static extern uint LsaNtStatusToWinError(uint status);
    [DllImport("advapi32.dll")] static extern uint LsaClose(IntPtr handle);
    [DllImport("userenv.dll", CharSet = CharSet.Unicode)] static extern int CreateProfile(string sid, string user, StringBuilder path, uint len);

    static LSA_UNICODE_STRING Str(string s) {
        var u = new LSA_UNICODE_STRING();
        u.Buffer = Marshal.StringToHGlobalUni(s); u.Length = (ushort)(s.Length * 2); u.MaximumLength = (ushort)(s.Length * 2 + 2);
        return u;
    }
    // value == null deletes the secret
    public static void StoreSecret(string key, string value) {
        var attr = new LSA_OBJECT_ATTRIBUTES(); attr.Length = Marshal.SizeOf(attr);
        IntPtr pol;
        uint st = LsaOpenPolicy(IntPtr.Zero, ref attr, 0x000F0FFF, out pol);
        if (st != 0) throw new System.ComponentModel.Win32Exception((int)LsaNtStatusToWinError(st));
        var k = Str(key); IntPtr dp = IntPtr.Zero; LSA_UNICODE_STRING d = new LSA_UNICODE_STRING();
        try {
            if (value != null) { d = Str(value); dp = Marshal.AllocHGlobal(Marshal.SizeOf(d)); Marshal.StructureToPtr(d, dp, false); }
            st = LsaStorePrivateData(pol, ref k, dp);
            if (st != 0 && !(value == null && LsaNtStatusToWinError(st) == 2)) throw new System.ComponentModel.Win32Exception((int)LsaNtStatusToWinError(st));
        } finally {
            LsaClose(pol); Marshal.FreeHGlobal(k.Buffer);
            if (dp != IntPtr.Zero) { Marshal.FreeHGlobal(d.Buffer); Marshal.FreeHGlobal(dp); }
        }
    }
    // returns the profile folder (creates it if the user never signed in)
    public static string EnsureProfile(string sid, string user) {
        var sb = new StringBuilder(260);
        int hr = CreateProfile(sid, user, sb, 260);
        if (hr != 0 && hr != unchecked((int)0x800700B7)) Marshal.ThrowExceptionForHR(hr);
        return sb.ToString();
    }
}
"@

$winlogon = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon"
$hive = "HKU\SIPCV_Kiosk"
$hivePs = "Registry::HKEY_USERS\SIPCV_Kiosk"

function With-UserHive([string]$sid, [scriptblock]$body) {
    $prof = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$sid" -ErrorAction SilentlyContinue).ProfileImagePath
    if (-not $prof) { throw "No Windows profile for $User yet." }
    if (Test-Path "Registry::HKEY_USERS\$sid") {                   # the user is signed in: its hive is already loaded
        & $body "Registry::HKEY_USERS\$sid"; return
    }
    & reg.exe load $hive (Join-Path $prof "NTUSER.DAT") | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not open $User's settings (is $User signed in on another session?)" }
    try { & $body $hivePs } finally { [GC]::Collect(); Start-Sleep -Milliseconds 300; & reg.exe unload $hive | Out-Null }
}
function RegSet($key, $name, $type, $value) {
    if (-not (Test-Path $key)) { New-Item -Path $key -Force | Out-Null }
    New-ItemProperty -Path $key -Name $name -PropertyType $type -Value $value -Force | Out-Null
}
function RegDel($key, $name) { Remove-ItemProperty -Path $key -Name $name -ErrorAction SilentlyContinue }

try {
    $acct = Get-LocalUser -Name $User -ErrorAction SilentlyContinue

    if ($Remove) {
        Say "Removing the SysIPCamView kiosk setup..." Cyan
        if ((Get-ItemProperty $winlogon -ErrorAction SilentlyContinue).DefaultUserName -eq $User) {
            Set-ItemProperty $winlogon -Name AutoAdminLogon -Value "0"
            Remove-ItemProperty $winlogon -Name DefaultPassword -ErrorAction SilentlyContinue
            [SipcvKiosk]::StoreSecret("DefaultPassword", $null)
            Say "  automatic sign-in: off"
        }
        if ($acct) {
            With-UserHive $acct.SID.Value {
                param($h)
                RegDel "$h\Software\Microsoft\Windows NT\CurrentVersion\Winlogon" "Shell"
                RegDel "$h\Software\Microsoft\Windows\CurrentVersion\Policies\System" "DisableTaskMgr"
                RegDel "$h\Software\Microsoft\Windows\CurrentVersion\Policies\System" "DisableLockWorkstation"
            }
            Say "  $User gets the normal Windows desktop again (the account itself was kept)"
        }
        Say "Done. Restart the PC." Green
        Done $true
    }

    if (-not (Test-Path $Exe)) { Say "SysIPCamView.exe not found: $Exe" Red; Done $false }
    $Exe = (Resolve-Path $Exe).Path
    Say "SysIPCamView kiosk setup for this PC ($env:COMPUTERNAME)" Cyan
    Say "  app: $Exe"

    # 1. the kiosk user
    if (-not $acct) {
        Say "Creating the standard user '$User' (not an administrator)."
        $pw = Read-Host "Choose a password for $User" -AsSecureString
        $pw2 = Read-Host "Repeat the password" -AsSecureString
        $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($pw))
        $plain2 = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($pw2))
        if ($plain -ne $plain2) { Say "The passwords are different." Red; Done $false }
        if ($plain.Length -lt 4) { Say "Use at least 4 characters." Red; Done $false }
        $acct = New-LocalUser -Name $User -Password $pw -FullName "SysIPCamView kiosk" `
            -Description "Camera kiosk (SysIPCamView)" -PasswordNeverExpires -UserMayNotChangePassword
        $users = (New-Object Security.Principal.SecurityIdentifier("S-1-5-32-545")).Translate([Security.Principal.NTAccount]).Value.Split("\")[-1]
        Add-LocalGroupMember -Group $users -Member $User -ErrorAction SilentlyContinue
        Say "  user created" Green
    } else {
        Say "The user '$User' exists. Its password is needed for the automatic sign-in."
        $pw = Read-Host "Password of $User" -AsSecureString
        $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($pw))
        Add-Type -AssemblyName System.DirectoryServices.AccountManagement
        $ctx = New-Object System.DirectoryServices.AccountManagement.PrincipalContext("Machine")
        if (-not $ctx.ValidateCredentials($User, $plain)) { Say "That password is wrong." Red; Done $false }
        if ((Get-LocalGroupMember -SID "S-1-5-32-544" -ErrorAction SilentlyContinue | Where-Object { $_.Name -like "*\$User" })) {
            Say "  warning: $User is an administrator - a kiosk user should be a standard user" Yellow
        }
    }
    $sid = $acct.SID.Value
    $null = [SipcvKiosk]::EnsureProfile($sid, $User)

    # 2. automatic sign-in (password as LSA secret)
    Set-ItemProperty $winlogon -Name AutoAdminLogon -Value "1"
    Set-ItemProperty $winlogon -Name DefaultUserName -Value $User
    Set-ItemProperty $winlogon -Name DefaultDomainName -Value $env:COMPUTERNAME
    Remove-ItemProperty $winlogon -Name DefaultPassword -ErrorAction SilentlyContinue
    Remove-ItemProperty $winlogon -Name AutoLogonCount -ErrorAction SilentlyContinue
    [SipcvKiosk]::StoreSecret("DefaultPassword", $plain)
    $plain = $null; $plain2 = $null
    # Windows 11 hides password sign-in when "only Windows Hello for Microsoft accounts" is on; local auto sign-in needs it off
    $pl = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device"
    if (Test-Path $pl) { Set-ItemProperty $pl -Name DevicePasswordLessBuildVersion -Value 0 -Type DWord }
    Set-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System" -Name EnableFirstLogonAnimation -Value 0 -Type DWord
    Say "  automatic sign-in as ${User}: on (password stored encrypted)" Green

    # 3 + 4. SysIPCamView instead of the desktop, for that user only
    With-UserHive $sid {
        param($h)
        RegSet "$h\Software\Microsoft\Windows NT\CurrentVersion\Winlogon" "Shell" "String" "`"$Exe`" --kiosk-shell"
        RegSet "$h\Software\Microsoft\Windows\CurrentVersion\Policies\System" "DisableTaskMgr" "DWord" 1
        RegSet "$h\Software\Microsoft\Windows\CurrentVersion\Policies\System" "DisableLockWorkstation" "DWord" 1
        RegSet "$h\Control Panel\Desktop" "ScreenSaveActive" "String" "0"
    }
    Say "  $User sees only SysIPCamView (no desktop, taskbar, Task Manager or lock)" Green

    # 5. never sleep while plugged in
    foreach ($a in "monitor-timeout-ac", "standby-timeout-ac", "hibernate-timeout-ac") { & powercfg.exe /change $a 0 | Out-Null }
    Say "  screen and sleep timeouts (plugged in): never" Green

    Say ""
    Say "Done. Restart the PC: it signs in as $User and shows the cameras." Cyan
    Say "First time: press Ctrl+Shift+K > Add camera, then Settings > Kiosk to choose the screen and set a PIN."
    Say "(Cameras are saved per Windows user, so they are added inside the kiosk.)"
    Say "To leave the kiosk: Ctrl+Shift+K + PIN > Sign out, and hold SHIFT while it signs out."
    Done $true
} catch {
    Say "Failed: $($_.Exception.Message)" Red
    Done $false
}

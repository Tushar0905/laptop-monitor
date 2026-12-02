<#
.SYNOPSIS
  Laptop Monitor installer for Windows. No administrator rights: everything goes under your user profile.
.DESCRIPTION
  .\install\install.ps1                 install, or upgrade when already installed (safe to re-run)
  .\install\install.ps1 -Uninstall      stop and remove the autostart entry, launcher, venv and app (keeps your data)
  .\install\install.ps1 -Uninstall -Purge   ... and also delete settings, database and pairing tokens
  Options: -Source DIR (tree to install from; default: the folder above this script), -NoService, -NoRemote

  If scripts are blocked on your PC, run it as:
    powershell -NoProfile -ExecutionPolicy Bypass -File .\install\install.ps1
  Run it from an unpacked release (laptop-monitor-<version>.zip, which includes the built frontend) or from a checkout
  (build the frontend first: scripts/build-frontend.sh).
#>
[CmdletBinding()]
param(
    [switch]$Uninstall,
    [switch]$Purge,
    [switch]$NoService,
    [switch]$NoRemote,
    [string]$Source
)
$ErrorActionPreference = 'Stop'
$MinMajor = 3; $MinMinor = 11

function Say($m) { Write-Host $m }
function Die($m) { Write-Host "error: $m" -ForegroundColor Red; exit 1 }

if (-not $Source) { $Source = Split-Path -Parent $PSScriptRoot }
$DefaultData = Join-Path $env:APPDATA 'Laptop Monitor'
$Data = if ($env:CCC_DATA_DIR) { $env:CCC_DATA_DIR } else { $DefaultData }
$App = Join-Path $Data 'app'
$Venv = Join-Path $Data 'venv'
$BinDir = Join-Path $Data 'bin'
$Launcher = Join-Path $BinDir 'ccc.cmd'
$VPy = Join-Path $Venv 'Scripts\python.exe'

function Invoke-Ccc {
    # run `python -m ccc.cli ...` from the venv; returns the exit code, output goes to the console
    & $VPy -m ccc.cli @args | Out-Host
    return $LASTEXITCODE
}

function Find-Tailscale {
    $c = Get-Command tailscale -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    foreach ($base in @($env:ProgramFiles, $env:ProgramW6432, ${env:ProgramFiles(x86)})) {
        if ($base) {
            $p = Join-Path $base 'Tailscale\tailscale.exe'
            if (Test-Path $p) { return $p }
        }
    }
    return $null
}

# The user PATH lives in HKCU\Environment as REG_EXPAND_SZ. [Environment]::Get/SetEnvironmentVariable('Path','User') would
# expand %USERPROFILE%-style entries and write them back as plain REG_SZ, so read/write the raw value instead (HKCU only).
function Get-UserPathRaw {
    $k = Get-Item -Path 'HKCU:\Environment'
    return [string]$k.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
}
function Set-UserPathRaw($value) {
    Set-ItemProperty -Path 'HKCU:\Environment' -Name 'Path' -Value $value -Type ExpandString
    # tell Explorer the environment changed (the .NET call broadcasts WM_SETTINGCHANGE); the dummy variable never exists
    [Environment]::SetEnvironmentVariable('LAPTOP_MONITOR_PATH_REFRESH', $null, 'User')
}
function Remove-FromUserPath($dir) {
    $cur = Get-UserPathRaw
    if (-not $cur) { return }
    $parts = @($cur -split ';' | Where-Object { $_ -and ($_.TrimEnd('\') -ne $dir.TrimEnd('\')) })
    if ($parts.Count -ne @($cur -split ';' | Where-Object { $_ }).Count) { Set-UserPathRaw ($parts -join ';') }
}

# -Purge deletes the data folder. Never let a CCC_DATA_DIR that points at a shared folder (your profile, a drive root,
# Documents ...) take everything with it: delete the whole folder only when it is the default one, otherwise only our files.
function Remove-DataDir($dir) {
    if (-not $dir -or -not (Test-Path -LiteralPath $dir -PathType Container)) { return }
    $full = (Resolve-Path -LiteralPath $dir).Path.TrimEnd('\')
    $default = $DefaultData.TrimEnd('\')
    $forbidden = @($env:USERPROFILE, $env:APPDATA, $env:LOCALAPPDATA, $env:SystemRoot, $env:ProgramFiles, $HOME) |
        Where-Object { $_ } | ForEach-Object { $_.TrimEnd('\') }
    if ($full -match '^[A-Za-z]:$' -or $forbidden -contains $full) { Say "Not deleting $full (not a Laptop Monitor folder)."; return }
    if ($full -eq $default) { Remove-Item -LiteralPath $full -Recurse -Force; return }
    foreach ($n in @('ccc.sqlite3', 'ccc.sqlite3-wal', 'ccc.sqlite3-shm', 'ccc.sqlite3-journal', 'token', 'statusline', 'logs',
                     'backups', 'settings.json', 'ccc.pid')) {
        $t = Join-Path $full $n
        if (Test-Path -LiteralPath $t) { Remove-Item -LiteralPath $t -Recurse -Force }
    }
    Get-ChildItem -LiteralPath $full -Force -File -Filter 'export-*' -ErrorAction SilentlyContinue | Remove-Item -Force
    if (-not (Get-ChildItem -LiteralPath $full -Force)) { Remove-Item -LiteralPath $full -Force }
    else { Say "Kept $full : it also contains files that are not Laptop Monitor's." }
}

# ------------------------------------------------------------------------------------------------ uninstall
if ($Uninstall) {
    if (Test-Path $VPy) {
        if (Find-Tailscale) { try { Invoke-Ccc remote off | Out-Null } catch { } }
        try { Invoke-Ccc stop | Out-Null } catch { }
        try { Invoke-Ccc uninstall-service | Out-Null } catch { }
    }
    Remove-FromUserPath $BinDir
    # only what this installer made (a CCC_DATA_DIR such as your profile may hold a `venv`/`app`/`bin` of your own)
    if (Test-Path -LiteralPath $Launcher) { Remove-Item -LiteralPath $Launcher -Force }
    if ((Test-Path -LiteralPath $BinDir) -and -not (Get-ChildItem -LiteralPath $BinDir -Force)) { Remove-Item -LiteralPath $BinDir -Force }
    if (Test-Path -LiteralPath (Join-Path $Venv 'pyvenv.cfg')) { Remove-Item -LiteralPath $Venv -Recurse -Force }
    foreach ($p in @($App, "$App.new", "$App.old")) {
        if (Test-Path -LiteralPath (Join-Path $p 'backend\ccc\cli.py')) { Remove-Item -LiteralPath $p -Recurse -Force }
    }
    if ($Purge) { Remove-DataDir $Data; Say 'Laptop Monitor removed, including its settings and data.' }
    else { Say "Laptop Monitor removed. Your data is kept in: $Data  (add -Purge to delete it too)" }
    exit 0
}

# ------------------------------------------------------------------------------------------------ install / upgrade
function Test-PythonOk($exe, $extra) {
    try {
        & $exe @extra -c "import sys; sys.exit(0 if sys.version_info >= ($MinMajor, $MinMinor) else 1)" 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }   # includes the Microsoft Store python.exe stub, which fails to run
}

function Find-Python {
    foreach ($cand in @(@('py', @('-3')), @('python', @()), @('python3', @()))) {
        $cmd = Get-Command $cand[0] -ErrorAction SilentlyContinue
        if ($cmd -and (Test-PythonOk $cmd.Source $cand[1])) {
            $exe = (& $cmd.Source @($cand[1]) -c 'import sys; print(sys.executable)' 2>$null)
            if ($exe) { return $exe.Trim() }
        }
    }
    return $null
}

$Py = Find-Python
if (-not $Py) { Die "Python $MinMajor.$MinMinor or newer is required but was not found. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') and run this again." }
if (-not (Test-Path (Join-Path $Source 'backend\ccc\cli.py'))) { Die "$Source does not look like a Laptop Monitor tree (backend\ccc\cli.py missing). Use -Source DIR." }
if (-not (Test-Path (Join-Path $Source 'requirements.txt'))) { Die "requirements.txt missing in $Source" }

Say "Installing Laptop Monitor (Windows) into: $Data"
New-Item -ItemType Directory -Force -Path $Data | Out-Null

# 1. the app files (skipped when re-running from the installed copy itself)
New-Item -ItemType Directory -Force -Path $App | Out-Null
if ((Resolve-Path $Source).Path.TrimEnd('\') -ne (Resolve-Path $App).Path.TrimEnd('\')) {
    $new = "$App.new"
    if (Test-Path $new) { Remove-Item -Recurse -Force $new }
    New-Item -ItemType Directory -Force -Path $new | Out-Null
    foreach ($item in @('backend', 'scripts', 'requirements.txt', 'ccc', 'LICENSE', 'pyproject.toml', 'install', 'frontend\dist', 'docs')) {
        $from = Join-Path $Source $item
        if (-not (Test-Path $from)) { continue }
        $to = Join-Path $new $item
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to) | Out-Null
        Copy-Item -Recurse -Force $from $to
    }
    Get-ChildItem -Path $new -Recurse -Directory -Filter __pycache__ -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
    # the dashboard may be running from the old copy: stop it before swapping (a re-run restarts it below)
    if (Test-Path $VPy) { try { Invoke-Ccc stop | Out-Null } catch { } }
    if (Test-Path "$App.old") { Remove-Item -Recurse -Force "$App.old" }
    Remove-Item -Recurse -Force $App
    Move-Item $new $App
}
if (-not (Test-Path (Join-Path $App 'frontend\dist\index.html'))) {
    Say 'warning: no built frontend (frontend\dist) in the source: the API works but the dashboard page will be empty. Use a release archive or run scripts/build-frontend.sh, then re-run this installer.'
}

# 2. virtualenv + dependencies (needs network for pip on first run / upgrades)
if ((Test-Path $VPy) -and -not (Test-PythonOk $VPy @())) { Remove-Item -Recurse -Force $Venv }
if (-not (Test-Path $VPy)) { & $Py -m venv $Venv; if ($LASTEXITCODE -ne 0) { Die 'could not create a virtualenv' } }
& $VPy -m pip install --quiet --disable-pip-version-check -r (Join-Path $App 'requirements.txt')
if ($LASTEXITCODE -ne 0) { Die 'pip install failed (no network?)' }
# the .pth is written by Python itself in the encoding its site module reads (a profile path like C:\Users\Jörg must survive)
$env:LM_BACKEND = (Join-Path $App 'backend')
# (no double quotes inside -c code: Windows PowerShell 5.1 does not escape them for native commands and they vanish)
& $VPy -c 'import os, sysconfig; open(os.path.join(sysconfig.get_path(''purelib''), ''laptop-monitor.pth''), ''w'', encoding=''locale'').write(os.environ[''LM_BACKEND''] + chr(10))'
if ($LASTEXITCODE -ne 0) { Die 'could not register the app with the virtualenv' }
Remove-Item Env:\LM_BACKEND

# 3. the `ccc` command (a .cmd shim in <data>\bin, added to your user PATH - no admin)
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
# relative to the shim's own folder (%~dp0 = <data>\bin\), so the file stays ASCII whatever the profile path contains
Set-Content -Path $Launcher -Value "@echo off`r`n`"%~dp0..\venv\Scripts\python.exe`" -m ccc.cli %*" -Encoding ASCII
$userPath = Get-UserPathRaw
if (-not (($userPath -split ';') | Where-Object { $_.TrimEnd('\') -eq $BinDir.TrimEnd('\') })) {
    Set-UserPathRaw ((@($userPath, $BinDir) | Where-Object { $_ }) -join ';')
    $pathNote = 'Open a new terminal to use the `ccc` command.'
}
if ((Invoke-Ccc version) -ne 0) { Die 'installed files do not start; see the message above' }

# 4. autostart at logon (HKCU\...\CurrentVersion\Run entry, current user, no admin) + start now
if (-not $NoService) {
    if ((Invoke-Ccc install-service) -eq 0) {
        if ((Invoke-Ccc start) -ne 0) { Say "Autostart is set up but the dashboard did not answer yet; check: `"$Launcher`" logs" }
    } else {
        Say "Could not set up autostart (see the message above). Run the dashboard in a terminal with: `"$Launcher`" serve"
    }
}

# 5. phone access over Tailscale (optional)
$remoteMsg = $null
if (-not $NoRemote -and -not $NoService) {
    if (Find-Tailscale) {
        if ((Invoke-Ccc remote on) -ne 0) { $remoteMsg = "Tailscale is installed but not signed in. Sign in to it, then run: ccc remote on" }
    } else {
        $remoteMsg = 'For phone access: install Tailscale (https://tailscale.com/download) on this PC and your phone, sign in to the same account, then run: ccc remote on'
    }
}

# 6. what next
Say ''
Say 'Laptop Monitor is installed.'
$port = (& $VPy -m ccc.cli port | Select-Object -Last 1)
Say "  Dashboard : http://127.0.0.1:$port/"
Say "  Command   : $Launcher  (start|stop|status|logs|pair|remote ...)"
if ($pathNote) { Say "  Note      : $pathNote" }
if ($remoteMsg) { Say "  Phone     : $remoteMsg" }
Say '  Link a phone: install the Laptop Monitor Android app, then open the dashboard > Phones > Link a phone'
Say '                (or run "ccc pair" to print a code and QR) and scan it with the app.'
Say '  Upgrade   : unpack the new release and run this installer again.'

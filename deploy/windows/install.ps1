# apexwatch Windows 11 installer (run in PowerShell; no admin needed except for winget prompts)
#   Set-ExecutionPolicy -Scope Process Bypass; .\deploy\windows\install.ps1
# UNTESTED by the author on Windows - please report issues.
$ErrorActionPreference = "Stop"
$AppDir = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $AppDir

function Say($m) { Write-Host "==> $m" -ForegroundColor Green }

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
  Say "installing Python 3.12 via winget"; winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
}
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
  Say "installing ffmpeg via winget (restart the terminal afterwards if 'ffmpeg' is still not found)"
  winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements
}

Say "creating virtual environment"
python -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip wheel | Out-Null
.\.venv\Scripts\pip install -e .

if (-not (Test-Path "config.yaml")) { Copy-Item config.example.yaml config.yaml; Say "wrote config.yaml - edit it" }

Say "allowing the dashboard (TCP 8080) and camera stream (UDP 2224) through Windows Firewall"
try {
  New-NetFirewallRule -DisplayName "apexwatch dashboard" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow -ErrorAction SilentlyContinue | Out-Null
  New-NetFirewallRule -DisplayName "apexwatch camera stream" -Direction Inbound -Protocol UDP -LocalPort 2224 -Action Allow -ErrorAction SilentlyContinue | Out-Null
} catch { Write-Warning "could not add firewall rules (run as admin): $_" }

Say "done.  Next:"
Write-Host "  1. Connect Windows Wi-Fi to the camera (SSID on the camera screen, password 12345678)."
Write-Host "  2. .\.venv\Scripts\apexwatch probe"
Write-Host "  3. .\.venv\Scripts\apexwatch run"
Write-Host "  To start at logon in the background:  .\deploy\windows\install-task.ps1"

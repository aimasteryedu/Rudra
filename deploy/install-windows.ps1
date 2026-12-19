# RUDRA-AI One-Click Windows Installer (RUDRA-AI Desktop Core + Rudra EYE + Native WebView2 GUI)
param(
  [switch]$AutoStart,
  [switch]$NoShortcuts
)
$ErrorActionPreference = "Stop"
$Dst = Split-Path -Parent $PSScriptRoot
Write-Host "=== RUDRA-AI Windows One-Click Setup ===" -ForegroundColor Cyan

if ($PSVersionTable.PSVersion.Major -ge 7) {
  $PSNativeCommandUseErrorActionPreference = $true
}
function Invoke-Checked {
  param([string]$Program, [string[]]$Arguments)
  & $Program @Arguments
  if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE." }
}

# 1. Install the verified Windows execution core when it is absent.
if (-not (Test-Path "$env:ProgramFiles\Freefall\bin\freefall-windows.exe")) {
  $msi = Join-Path $env:TEMP ("RUDRA-AI-Freefall-" + [guid]::NewGuid().ToString("N") + ".msi")
  try {
    Invoke-WebRequest -Uri "https://github.com/walidboulanouar/freefall/releases/download/v0.3.0/Freefall-windows-x64.msi" -OutFile $msi
    if ((Get-FileHash $msi -Algorithm SHA256).Hash -ne "3d8e58fe9de50db96f83176f8855cac56ed002b3a0c885660820832f03c96da9") {
      throw "Freefall MSI checksum mismatch."
    }
    $process = Start-Process msiexec.exe -ArgumentList "/i `"$msi`" /passive /norestart" -Wait -PassThru
    if ($process.ExitCode -notin @(0, 3010)) { throw "Freefall MSI failed with exit code $($process.ExitCode)." }
    if ($process.ExitCode -eq 3010) { Write-Warning "Restart Windows before running Freefall." }
  } finally {
    Remove-Item -LiteralPath $msi -ErrorAction SilentlyContinue
  }
}

# 2. Install dependencies, including when a previous run created an incomplete venv.
$python = "$Dst\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
  Invoke-Checked python @("-m", "venv", "$Dst\.venv")
}
Invoke-Checked $python @("-m", "pip", "install", "-r", "$Dst\requirements.txt")

# 3. Build the globe at the revision verified with this app.
$RudraEye = Join-Path $Dst "rudra-eye"
$revision = "ea19f271ce03e62961e169adb9e5c43024c5830a"
if (-not (Test-Path "$RudraEye\package.json")) {
  Invoke-Checked git @("init", $RudraEye)
  Invoke-Checked git @("-C", $RudraEye, "fetch", "--depth", "1", "https://github.com/bilawalsidhu/gods-eye-view.git", $revision)
  Invoke-Checked git @("-C", $RudraEye, "checkout", "--detach", "FETCH_HEAD")
}
if (-not (Test-Path "$RudraEye\dist\index.html")) {
  Invoke-Checked $python @("$PSScriptRoot\brand-rudra-eye.py", $RudraEye)
  Push-Location $RudraEye
  try {
    Invoke-Checked npm.cmd @("ci", "--engine-strict=false", "--no-audit", "--no-fund")
    Invoke-Checked npm.cmd @("run", "build")
  } finally {
    Pop-Location
  }
}

# 4. Generate icons & shortcuts
Invoke-Checked $python @("$Dst\generate_rudra_icon.py")
if ($NoShortcuts) {
  Write-Host "RUDRA-AI setup complete. Launch rudra_app.py using the installed virtual environment."
  return
}
$sh = New-Object -ComObject WScript.Shell
$targets = @(
  "$env:USERPROFILE\Desktop\RUDRA-AI.lnk",
  "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\RUDRA-AI.lnk"
)
if ($AutoStart) {
  $targets += "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\RUDRA-AI.lnk"
}
foreach ($t in $targets) {
  $lnk = $sh.CreateShortcut($t)
  $lnk.TargetPath = "$Dst\.venv\Scripts\pythonw.exe"
  $lnk.Arguments = "`"$Dst\rudra_app.py`""
  $lnk.WorkingDirectory = $Dst
  $lnk.IconLocation = "$Dst\assets\rudra-ai.ico,0"
  $lnk.Description = "RUDRA-AI - Autonomous Desktop + Rudra EYE + 24/7 Cloud Hub"
  $lnk.Save()
  Write-Host "Created shortcut: $t" -ForegroundColor Green
}
Write-Host "RUDRA-AI setup complete! Launch from Desktop shortcut." -ForegroundColor Cyan

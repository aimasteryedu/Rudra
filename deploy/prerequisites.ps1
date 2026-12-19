$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Start-Transcript -Path "$root\setup.log" -Force
function Install-Dependency([string]$Id) {
    if (!(Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw "Install Microsoft App Installer to obtain $Id, then rerun Setup."
    }
    winget.exe install --id $Id --exact --source winget --silent --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE) { throw "Unable to install $Id ($LASTEXITCODE)" }
    $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
}
try {
    Set-Location -LiteralPath $root
    $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User') + ';' + $env:Path
    if (Test-Path 'C:\Program Files\nodejs\node.exe') {
        $env:Path = 'C:\Program Files\nodejs;' + $env:Path
    }
    if (!(Get-Command git.exe -ErrorAction SilentlyContinue)) { Install-Dependency Git.Git }
    $node = Get-Command node.exe -ErrorAction SilentlyContinue
    if (!$node -or ([version]((& node.exe --version).TrimStart('v'))).Major -lt 24) {
        Install-Dependency OpenJS.NodeJS.LTS
    }
    if (!(Test-Path "${env:ProgramFiles(x86)}\Microsoft\EdgeWebView\Application\*\msedgewebview2.exe") -and
        !(Test-Path "$env:LOCALAPPDATA\Microsoft\EdgeWebView\Application\*\msedgewebview2.exe")) {
        Install-Dependency Microsoft.EdgeWebView2Runtime
    }
    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if (!$python -or $python.Source -like '*WindowsApps*' -or ([version](& python.exe -c 'import platform; print(platform.python_version())')) -lt [version]'3.11') {
        Install-Dependency Python.Python.3.13
        $env:Path = "$env:LOCALAPPDATA\Programs\Python\Python313;$env:ProgramFiles\Python313;$env:Path"
    }
    & "$PSScriptRoot\install-windows.ps1" -NoShortcuts
    & "$root\.venv\Scripts\python.exe" -c 'import rudra_server, webview, win32api, qrcode, PIL'
    if ($LASTEXITCODE -or !(Test-Path "$root\rudra-eye\dist\index.html")) { throw 'Installation validation failed.' }
} catch {
    Write-Host $_.Exception.Message
    Write-Host $_.ScriptStackTrace
    throw
} finally {
    Stop-Transcript
}

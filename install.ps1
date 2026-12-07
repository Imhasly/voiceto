<#
.SYNOPSIS
    Installs VoiceTo into a local .venv and pre-downloads the speech models.

.DESCRIPTION
    - Creates .venv with Python 3.12: `py -3.12` first, then the per-user install, then
      `python` on PATH (never the Microsoft Store stub).
    - pip install -e .[dev,cleanup]   (add [pause] yourself if you want music_mode = "pause").
    - Pre-downloads the Parakeet model in both precisions (fp32 and int8) and the AI tidy-up
      model (Qwen2.5 1.5B, about 1.1 GB, if [cleanup] is enabled) so the app, and a later
      precision switch, run with Wi-Fi off.
    - Ends with exit code 1 when pip or the model download fails; running it again carries on
      from what is already downloaded.
    - -Startup: drops a shortcut in the Startup folder that runs `pythonw -m voiceto` at logon.
    - -Desktop: drops the same shortcut on the Desktop.  Both carry the VoiceTo icon.
    - -NoModels: skip the model download (re-running just to refresh the shortcuts).
    - Re-running also removes the Whisper packages that earlier builds installed.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -Startup -Desktop
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -Startup -Desktop -NoModels
#>
param(
    [switch]$Startup,
    [switch]$Desktop,
    [switch]$NoModels
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Stop-Install([string]$what) {
    # Ends the run with exit code 1, so whoever started it sees that it failed.
    Write-Host ""
    Write-Host "VoiceTo is NOT installed: $what (see the lines above)."
    Write-Host "Run this script again to finish it: it carries on from what is already downloaded."
    exit 1
}

function Find-Python {
    # Python 3.12 as `py -3.12` finds it, then the per-user install, then `python` on the PATH,
    # but never the Microsoft Store stub in WindowsApps, which runs no Python.
    $ErrorActionPreference = "Continue"  # with "Stop", any line py prints on stderr would stop the script
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        $found = & py.exe -3.12 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) { return $found }
    }
    $perUser = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
    if (Test-Path $perUser) { return $perUser }
    $onPath = Get-Command python.exe -All -CommandType Application -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike "*\WindowsApps\*" } | Select-Object -First 1
    if ($onPath) { return $onPath.Source }
}

$python = Find-Python
if (-not $python) {
    Write-Host "Python 3.12 was not found: not with 'py -3.12', not in $env:LOCALAPPDATA\Programs\Python\Python312, and not as 'python' on the PATH."
    Write-Host "Install it, for example with"
    Write-Host "    winget install --id Python.Python.3.12 -e --source winget --accept-source-agreements --accept-package-agreements"
    Write-Host "then open a new PowerShell window and run this again."
    exit 1
}
Write-Host "Using Python: $python"

# From here to the end of the model step, a line a program prints on stderr (pip's notices,
# the download's progress bars) must not stop the script: under Windows PowerShell 5.1 a
# redirected native stderr line becomes a terminating error with "Stop".  Exit codes decide.
$eap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $python --version

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating .venv ..."
    & $python -m venv .venv
    if ($LASTEXITCODE -ne 0) { Stop-Install "Python could not make its environment (.venv)" }
}
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

Write-Host "Installing VoiceTo and dependencies ..."
& $venvPy -m pip install --upgrade pip
# The `cleanup` extra (AI tidy-up) needs llama-cpp-python; its prebuilt CPU wheel comes from the
# author's package index (PyPI only has the source, which would need a C++ compiler).
& $venvPy -m pip install -e ".[dev,cleanup]" --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu --only-binary llama-cpp-python
if ($LASTEXITCODE -ne 0) { Stop-Install "pip could not install its packages" }

# Leftovers of the Whisper engine that earlier builds installed: its packages.  A harmless
# no-op on a fresh machine (-qq keeps pip's "Skipping ... not installed" quiet).
& $venvPy -m pip uninstall -y -qq faster-whisper ctranslate2 tokenizers | Out-Null

if (-not $NoModels) {
    Write-Host "Pre-downloading the models: Parakeet fp32 and int8, and the AI tidy-up model (the only time VoiceTo uses the network) ..."
    & $venvPy -c "import sys; from voiceto.cli import predownload; sys.exit(predownload())"
    if ($LASTEXITCODE -ne 0) { Stop-Install "the speech models did not all download" }
}
$ErrorActionPreference = $eap

function New-VoiceToShortcut([string]$Path) {
    # A shortcut to `pythonw -m voiceto` in the venv, with the VoiceTo icon.  Re-running
    # overwrites an existing one (so a refreshed icon shows up).
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($Path)
    $shortcut.TargetPath = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
    $shortcut.Arguments = "-m voiceto"
    $shortcut.WorkingDirectory = $PSScriptRoot
    $shortcut.Description = "VoiceTo push-to-talk dictation"
    $shortcut.IconLocation = (Join-Path $PSScriptRoot "assets\voiceto.ico") + ",0"
    $shortcut.Save()
    Write-Host "Shortcut created: $Path"
}

if ($Startup) { New-VoiceToShortcut (Join-Path ([Environment]::GetFolderPath("Startup")) "VoiceTo.lnk") }
if ($Desktop) { New-VoiceToShortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "VoiceTo.lnk") }
if ($Startup -or $Desktop) {
    Write-Host "If a shortcut still shows an old icon, Explorer's icon cache is stale: run 'ie4uinit.exe -show'."
}

Write-Host ""
Write-Host "Done. Start VoiceTo with run.bat (tray only) or run_debug.bat (console + verbose log)."
Write-Host "Config: $env:APPDATA\VoiceTo\config.toml (created on first run; edit it via the tray Settings window)."

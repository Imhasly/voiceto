<#
.SYNOPSIS
    Installs VoiceTo into a local .venv and pre-downloads the speech models.

.DESCRIPTION
    - Creates .venv with the system Python 3.12 (falls back to `python` on PATH).
    - pip install -e .[dev,cleanup]   (add [pause] yourself if you want music_mode = "pause").
    - Pre-downloads the Parakeet model in both precisions (fp32 and int8) and the AI tidy-up
      model (Qwen2.5 1.5B, about 1.1 GB, if [cleanup] is enabled) so the app, and a later
      precision switch, run with Wi-Fi off.
    - -Startup: drops a shortcut in the Startup folder that runs `pythonw -m voiceto` at logon.
    - -Desktop: drops the same shortcut on the Desktop.  Both carry the VoiceTo icon.
    - -NoModels: skip the model download (re-running just to refresh the shortcuts).
    - Re-running also removes the Whisper packages that earlier builds installed.

.EXAMPLE
    .\install.ps1
    .\install.ps1 -Startup -Desktop
    .\install.ps1 -Startup -Desktop -NoModels
#>
param(
    [switch]$Startup,
    [switch]$Desktop,
    [switch]$NoModels
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$python = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
if (-not (Test-Path $python)) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $cmd) { throw "Python 3.12 not found at $python and no 'python' on PATH." }
    $python = $cmd.Source
}
Write-Host "Using Python: $python"
& $python --version

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating .venv ..."
    & $python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "venv creation failed" }
}
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

Write-Host "Installing VoiceTo and dependencies ..."
& $venvPy -m pip install --upgrade pip
# The `cleanup` extra (AI tidy-up) needs llama-cpp-python; its prebuilt CPU wheel comes from the
# author's package index (PyPI only has the source, which would need a C++ compiler).
& $venvPy -m pip install -e ".[dev,cleanup]" --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu --only-binary llama-cpp-python
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

# Leftovers of the Whisper engine that earlier builds installed: its packages.  A harmless
# no-op on a fresh machine.  (No stderr redirect here: under Windows PowerShell 5.1 a
# redirected native stderr line becomes a terminating error with
# $ErrorActionPreference = "Stop"; -qq keeps pip's "Skipping ... not installed" quiet.)
$eap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $venvPy -m pip uninstall -y -qq faster-whisper ctranslate2 tokenizers | Out-Null
$ErrorActionPreference = $eap

if (-not $NoModels) {
    Write-Host "Pre-downloading the models: Parakeet fp32 and int8, and the AI tidy-up model (the only time VoiceTo uses the network) ..."
    & $venvPy -c "import sys; from voiceto.cli import predownload; sys.exit(predownload())"
    if ($LASTEXITCODE -ne 0) { Write-Warning "Model download reported errors; check the output above." }
}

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

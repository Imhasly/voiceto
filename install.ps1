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
    - -ShortcutFolder <folder>: drops the same shortcut in that folder as well.
    - Re-running also removes the Whisper packages that earlier builds installed.
    - Pasted into PowerShell as one line, on a PC with no copy of VoiceTo yet, it fetches one
      first: it installs Git and Python 3.12 if they are missing (with winget), puts VoiceTo
      in "Productivity Tools Suite\VoiceTo" in the user folder (or in the folder that
      $env:PRODUCTIVITY_TOOLS names) and runs that copy's install.ps1, with a shortcut on the
      desktop.

.EXAMPLE
    irm https://raw.githubusercontent.com/Imhasly/voiceto/main/install.ps1 | iex
    powershell -ExecutionPolicy Bypass -File .\install.ps1
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -Startup -Desktop
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -Startup -Desktop -NoModels
#>
[CmdletBinding()]  # a misspelt option stops it, instead of being passed over
param(
    [switch]$Startup,
    [switch]$Desktop,
    [switch]$NoModels,
    [string]$ShortcutFolder = ""
)

if (-not ($PSScriptRoot -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot "voiceto\cli.py")))) {
    # Pasted into PowerShell (irm ... | iex): this text is not in a copy of VoiceTo, so fetch a
    # copy and run its install.ps1.  Everything is inside the braces, so the pasted line leaves
    # the PowerShell window's settings as they were.
    & {
        param([string]$ShortcutFolder, [bool]$NoModels)
        $ErrorActionPreference = "Stop"

        function Update-Path {  # adds what a new PowerShell window would have, so a fresh install is found at once
            $have = $env:Path -split ";"
            $fresh = ([Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")) -split ";" |
                Where-Object { $_ -and $have -notcontains $_ }
            if ($fresh) { $env:Path = (@($have) + @($fresh)) -join ";" }
        }

        function Install-WithWinget([string]$id, [string]$what) {
            if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
                throw "$what is missing and winget is not available to install it.  Install $what yourself, then run this again."
            }
            "installing $what"
            $ErrorActionPreference = "Continue"  # a line winget prints on stderr must not stop the script
            winget install --id $id -e --source winget --accept-source-agreements --accept-package-agreements
            Update-Path
        }

        if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) { Install-WithWinget "Git.Git" "Git" }
        if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) {
            throw "Git is still not found.  If Windows asked you to approve its install and it was turned down, run this again and approve it.  Otherwise close this window, open a new PowerShell and run this again."
        }

        # Below, a program's exit code says whether it worked.  It is set to -1 first, which it
        # stays at when the program could not even be started.

        # Python 3.12 as the copy's install.ps1 looks for it; it says so itself if it is still missing.
        $hasPython = Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe")
        if (-not $hasPython -and (Get-Command py.exe -ErrorAction SilentlyContinue)) {
            # "Continue" only inside the braces, so py's "No suitable Python runtime found" does not stop the script
            & { $ErrorActionPreference = "Continue"; $global:LASTEXITCODE = -1; & py.exe -3.12 -c "pass" 2>$null }; $hasPython = $LASTEXITCODE -eq 0
        }
        if (-not $hasPython) { Install-WithWinget "Python.Python.3.12" "Python 3.12" }

        $folder = if ($env:PRODUCTIVITY_TOOLS) { $env:PRODUCTIVITY_TOOLS } else { Join-Path $env:USERPROFILE "Productivity Tools Suite" }
        $voiceto = Join-Path $folder "VoiceTo"
        if (-not (Test-Path -LiteralPath $voiceto)) {
            New-Item -ItemType Directory -Force -Path $folder | Out-Null
            "fetching VoiceTo"
            & { $ErrorActionPreference = "Continue"; $global:LASTEXITCODE = -1; git clone --quiet "https://github.com/Imhasly/voiceto.git" $voiceto }
            if ($LASTEXITCODE -ne 0) { throw "VoiceTo could not be fetched from https://github.com/Imhasly/voiceto." }
        }
        elseif (-not (Test-Path -LiteralPath (Join-Path $voiceto "voiceto\cli.py"))) {
            throw "$voiceto is there already, but it is not a copy of VoiceTo.  Move it out of the way, then run this again."
        }
        else { "have     VoiceTo" }

        if (-not $ShortcutFolder) { $ShortcutFolder = [Environment]::GetFolderPath("Desktop") }
        $run = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $voiceto "install.ps1"), "-ShortcutFolder", $ShortcutFolder)
        if ($NoModels) { $run += "-NoModels" }
        & { $ErrorActionPreference = "Continue"; $global:LASTEXITCODE = -1; & powershell.exe @run }
        ""
        if ($LASTEXITCODE -eq 0) { "VoiceTo is installed.  Open it with the VoiceTo icon on the desktop, then hold Caps Lock and speak." }
        else { "VoiceTo is not installed yet: see the lines above.  Paste the line again to finish it; it carries on from what is already there." }
        "It is in $voiceto"
    } $ShortcutFolder $NoModels.IsPresent
    return
}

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
    # but never the Microsoft Store stub in WindowsApps, which runs no Python.  py is asked for
    # the path as hex: printed as text, a user folder with an accent in its name is garbled on
    # the way, and nothing is found at the garbled path.
    $ErrorActionPreference = "Continue"  # with "Stop", any line py prints on stderr would stop the script
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        $hex = & py.exe -3.12 -c "import sys; print(sys.executable.encode().hex())" 2>$null | Select-Object -Last 1
        if ($LASTEXITCODE -eq 0 -and $hex) {
            $found = [Text.Encoding]::UTF8.GetString([byte[]]($hex.Trim() -split "(..)" -ne "" | ForEach-Object { [Convert]::ToByte($_, 16) }))
            if (Test-Path -LiteralPath $found) { return $found }
        }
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
if ($ShortcutFolder) { New-VoiceToShortcut (Join-Path $ShortcutFolder "VoiceTo.lnk") }
if ($Startup -or $Desktop -or $ShortcutFolder) {
    Write-Host "If a shortcut still shows an old icon, Explorer's icon cache is stale: run 'ie4uinit.exe -show'."
}

Write-Host ""
Write-Host "Done. Start VoiceTo with run.bat (tray only) or run_debug.bat (console + verbose log)."
Write-Host "Config: $env:APPDATA\VoiceTo\config.toml (created on first run; edit it via the tray Settings window)."

@echo off
rem Start VoiceTo in the tray without a console window.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo .venv not found - run install.ps1 first.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m voiceto %*

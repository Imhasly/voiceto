@echo off
rem Start VoiceTo with a console and verbose logging (Ctrl+C to stop).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo .venv not found - run install.ps1 first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m voiceto --debug %*
pause

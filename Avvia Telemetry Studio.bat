@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Ambiente virtuale non trovato in .venv!
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m telemetry_studio.main

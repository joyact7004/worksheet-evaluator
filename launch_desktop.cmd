@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Install the desktop environment first using requirements-desktop.txt.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m desktop.app

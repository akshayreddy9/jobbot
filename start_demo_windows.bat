@echo off
REM Try JobBot with a sample person, sample jobs and a fake AI. Your real data is not touched.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo JobBot is not installed yet. Double-click install_windows.bat first.
    pause
    exit /b 1
)
.venv\Scripts\python run.py --demo
if errorlevel 1 pause

@echo off
REM Start JobBot. Double-click this file. Keep the black window open while you use JobBot.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo JobBot is not installed yet. Double-click install_windows.bat first.
    pause
    exit /b 1
)
.venv\Scripts\python run.py %*
if errorlevel 1 pause

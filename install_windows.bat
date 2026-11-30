@echo off
REM JobBot installer for Windows 10/11. Double-click this file.
setlocal
cd /d "%~dp0"
echo.
echo  === Installing JobBot ===
echo.

REM ---- 1. Find Python 3.11 or newer ----
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto :have_python
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto :have_python

REM No Python found. If the "uv" tool is installed we can use it instead.
where uv >nul 2>nul
if errorlevel 1 goto :no_python
echo Python not found, using uv to set it up...
if not exist .venv\Scripts\python.exe (
    uv venv .venv --python 3.12 --seed
    if errorlevel 1 goto :fail
)
goto :have_venv

:have_python
echo Using Python: %PY%
REM ---- 2. Create the private Python environment (.venv) ----
if not exist .venv\Scripts\python.exe (
    echo Creating the .venv folder...
    %PY% -m venv .venv
    if errorlevel 1 goto :fail
)

:have_venv
REM ---- 3. Install JobBot's packages and the browser it uses ----
echo Installing packages (this takes a few minutes the first time)...
REM Some environments come without pip - add it if needed
.venv\Scripts\python -m pip --version >nul 2>nul
if errorlevel 1 .venv\Scripts\python -m ensurepip --upgrade >nul
.venv\Scripts\python -m pip install --upgrade pip >nul 2>nul
.venv\Scripts\python -m pip install -r requirements.txt
if errorlevel 1 goto :fail
echo Installing the Chromium browser used for PDFs and form filling...
.venv\Scripts\python -m playwright install chromium
if errorlevel 1 goto :fail

REM ---- 4. Folders and your personal files ----
if not exist data\logs mkdir data\logs
if not exist output\resumes mkdir output\resumes
if not exist output\screenshots mkdir output\screenshots
if not exist profile.yaml copy profile.example.yaml profile.yaml >nul
if not exist config.yaml copy config.example.yaml config.yaml >nul

echo.
echo  === Done! ===
echo  Double-click start_windows.bat to start JobBot.
echo.
pause
exit /b 0

:no_python
echo.
echo  Python 3.11 or newer was not found.
echo  1. Download it from https://www.python.org/downloads/
echo  2. In the installer, tick "Add python.exe to PATH", then click Install Now.
echo  3. Double-click install_windows.bat again.
echo.
pause
exit /b 1

:fail
echo.
echo  Something went wrong - see the messages above.
echo  Check your internet connection and run install_windows.bat again.
echo.
pause
exit /b 1

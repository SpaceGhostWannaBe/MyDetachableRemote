@echo off
rem Double-click to start TV Commander. The first run installs what it needs (about a minute).
rem It opens the remote in your web browser. Close this window to stop it.
rem Option:   "TV Commander.cmd" --lan       let phones/tablets on your Wi-Fi use the remote too
setlocal EnableExtensions
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\TVCommander\venv"

fc /b requirements.txt "%VENV%\requirements.installed" >nul 2>nul
if not errorlevel 1 goto run

echo Setting up TV Commander (first run only)...
if exist "%VENV%\Scripts\python.exe" goto install

set "PYEXE="
for %%V in (3.12 3.13 3.11 3.10 3.14) do call :trypy %%V
if not defined PYEXE (
  python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE (
  echo.
  echo Python 3.10 or newer is required. Install it from https://www.python.org/downloads/
  echo ^(tick "Add python.exe to PATH" during setup^), then run this again.
  pause
  exit /b 1
)
%PYEXE% -m venv "%VENV%"
if errorlevel 1 goto failed

:install
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -q --upgrade pip
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
copy /y requirements.txt "%VENV%\requirements.installed" >nul

:run
if "%TVC_SETUP_ONLY%"=="1" exit /b 0
rem The console stays open while TV Commander runs: it shows the address, and closing it stops the app.
"%VENV%\Scripts\python.exe" -m tvcommander %*
exit /b

:trypy
if defined PYEXE exit /b 0
py -%1 -c "import sys" >nul 2>nul && set "PYEXE=py -%1"
exit /b 0

:failed
echo.
echo Setup failed. Check your internet connection and try again.
pause
exit /b 1

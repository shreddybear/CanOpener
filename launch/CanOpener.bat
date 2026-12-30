@echo off
rem CanOpener - run one file and it does the rest (Windows).
rem Double-click it. First run fetches CanOpener from GitHub, sets up Python's
rem dependencies, then opens the app window.
setlocal
set "DIR=%~dp0"
set "ROOT=%DIR%.."
set "APPDIR=%ROOT%"

rem A full copy already holds the app (app.py in the parent of launch\) - just
rem run it.
if exist "%ROOT%app.py" goto :ready

rem Already fetched into the .co folder beside this file - just run it.
if exist "%DIR%.co\CanOpener-main\app.py" (
  set "APPDIR=%DIR%.co\CanOpener-main"
  goto :ready
)
if exist "%DIR%.co\app.py" (
  set "APPDIR=%DIR%.co"
  goto :ready
)

rem First run: fetch the app from GitHub (one-time). Everything below uses the
rem stable %DIR% so nothing is set-and-used inside a single if-block.
echo First run: fetching CanOpener from GitHub ^(one-time, a moment^)...
if exist "%DIR%.co" rd /s /q "%DIR%.co"
powershell -NoProfile -ExecutionPolicy Bypass -Command "try{$ErrorActionPreference='Stop';$d='%DIR%.co';Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue;New-Item -ItemType Directory -Path $d | Out-Null;$z=Join-Path $d 'co.zip';Invoke-WebRequest -Uri 'https://github.com/shreddybear/CanOpener/archive/refs/heads/main.zip' -OutFile $z;Expand-Archive -Path $z -DestinationPath $d -Force;Remove-Item -LiteralPath $z;exit 0}catch{exit 1}"
if errorlevel 1 (
  echo.
  echo The download did not complete.
  echo Usually this means the CanOpener repo is not public yet - the files
  echo only download once it is public. If it is public, check your
  echo connection and double-click again.
  pause
  exit /b 1
)

set "APPDIR=%DIR%.co\CanOpener-main"
if not exist "%APPDIR%\app.py" set "APPDIR=%DIR%.co"
if not exist "%APPDIR%\app.py" (
  echo.
  echo Setup failed - the app files could not be found after the download.
  pause
  exit /b 1
)

:ready
cd /d "%APPDIR%"

set "PYCMD="
where python >nul 2>nul && set "PYCMD=python"
if not defined PYCMD where py >nul 2>nul && set "PYCMD=py"
if defined PYCMD "%PYCMD%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 set "PYCMD="

if not defined PYCMD (
  echo CanOpener needs Python 3.10 or newer, and none was found on this PC.
  echo.
  echo   1. Download the installer:  https://www.python.org/downloads/
  echo   2. Install it - IMPORTANT: tick "Add python.exe to PATH" on the first screen.
  echo   3. Double-click this launcher again.
  echo.
  pause
  exit /b 1
)

set "PYTHON_BIN=%PYCMD%"
if exist .venv\Scripts\python.exe goto :venv_ok

echo Setting up CanOpener - a minute or two, you will see progress...
echo.
call launch\install.bat
if errorlevel 1 goto :setup_failed
if not exist .venv\Scripts\python.exe goto :setup_failed

:venv_ok
rem one quick check the dependencies really landed - a failed install must
rem never open a window that dies silently
.venv\Scripts\python.exe -c "import flask, duckdb, pandas, zstandard, webview" >nul 2>nul
if errorlevel 1 goto :setup_failed

rem launch without a console window
if exist .venv\Scripts\pythonw.exe (
  start "" .venv\Scripts\pythonw.exe app.py
) else (
  start "" .venv\Scripts\python.exe app.py
)
endlocal & exit /b 0

:setup_failed
echo.
echo Setup failed - the steps above did not finish.
echo Read the message above it, fix it, then double-click this launcher again.
pause
exit /b 1

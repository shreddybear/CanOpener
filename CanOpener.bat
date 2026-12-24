@echo off
rem CanOpener - double-click to run (Windows)
setlocal
cd /d "%~dp0"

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
  echo   3. Double-click CanOpener.bat again.
  echo.
  pause
  exit /b 1
)

set "PYTHON_BIN=%PYCMD%"
if not exist .venv\Scripts\python.exe (
  echo First run: setting up CanOpener ^(a minute or two, you'll see progress^)...
  echo.
  call install.bat
  if errorlevel 1 (
    echo.
    echo Setup failed - fix the message above, then double-click again.
    pause
    exit /b 1
  )
  echo.
)

rem launch without a console window
if exist .venv\Scripts\pythonw.exe (
  start "" .venv\Scripts\pythonw.exe app.py
) else (
  start "" .venv\Scripts\python.exe app.py
)
endlocal & exit /b 0

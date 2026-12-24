@echo off
rem CanOpener - run one file and it does the rest (Windows).
rem Double-click it. First run fetches CanOpener from GitHub, sets up Python's
rem dependencies, then opens the app window.
setlocal
set "DIR=%~dp0"
set "APPDIR=%DIR%"

rem If this folder does not already hold the app, fetch it from GitHub once.
if not exist "%DIR%app.py" (
  set "EXTRACT=%DIR%.co"
  if not exist "%EXTRACT%\app.py" if not exist "%EXTRACT%\CanOpener-main\app.py" (
    echo First run: fetching CanOpener from GitHub ^(one-time, a moment^)...
    if exist "%EXTRACT%" rd /s /q "%EXTRACT%"
    mkdir "%EXTRACT%"
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; Invoke-WebRequest -Uri 'https://github.com/shreddybear/CanOpener/archive/refs/heads/main.zip' -OutFile '%EXTRACT%\co.zip'"
    if errorlevel 1 (
      echo.
      echo Download failed - check your internet connection and double-click again.
      pause
      exit /b 1
    )
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Path '%EXTRACT%\co.zip' -DestinationPath '%EXTRACT%' -Force"
    if errorlevel 1 (
      echo.
      echo Could not unpack the download - double-click again.
      pause
      exit /b 1
    )
    del "%EXTRACT%\co.zip"
  )
  set "APPDIR=%EXTRACT%\CanOpener-main"
  if not exist "%APPDIR%\app.py" set "APPDIR=%EXTRACT%"
  if not exist "%APPDIR%\app.py" (
    echo.
    echo Setup failed - the app files could not be found.
    pause
    exit /b 1
  )
)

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
  echo   3. Double-click CanOpener.bat again.
  echo.
  pause
  exit /b 1
)

set "PYTHON_BIN=%PYCMD%"
if not exist .venv\Scripts\python.exe (
  echo Setting up CanOpener ^(a minute or two, you will see progress^)...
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

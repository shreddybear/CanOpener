@echo off
rem CanOpener - one-command install (Windows)
rem Usage: launch\install.bat             (installs app + desktop window)
rem        launch\install.bat --full      (also downloads every auto-downloadable source)
rem (The launch\CanOpener.bat launcher calls this automatically on first run -
rem  you only need to run it yourself if you like terminals.)
cd /d "%~dp0.."

set "PYCMD=%PYTHON_BIN%"
if not defined PYCMD (
  where python >nul 2>nul && set "PYCMD=python"
  if not defined PYCMD where py >nul 2>nul && set "PYCMD=py"
)
if not defined PYCMD (
  echo python not found - install Python 3.10+ first.
  echo Get it from python.org and tick "Add python.exe to PATH" during setup.
  exit /b 1
)
"%PYCMD%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 (
  echo Python 3.10 or newer is required. Your version:
  "%PYCMD%" --version
  exit /b 1
)

if not exist .venv (
  echo ==^> 1/5 Creating virtual environment (.venv^)
  "%PYCMD%" -m venv .venv
) else (
  echo ==^> 1/5 Virtual environment already there - keeping it
)
if not exist .venv\Scripts\python.exe (
  echo.
  echo Could not create the virtual environment - see the error above.
  exit /b 1
)
call .venv\Scripts\activate.bat
echo ==^> 2/5 Updating pip
python -m pip install --upgrade pip
echo.
echo ==^> 3/5 Installing the data + web dependencies (duckdb, flask, pandas, zstandard)
echo      This downloads a few hundred MB of wheels - the long step, a few minutes.
python -m pip install -r requirements/requirements.txt
if errorlevel 1 goto :failed
echo.
echo ==^> 4/5 Installing the desktop window (pywebview - uses the built-in WebView2^)
python -m pip install pywebview
if errorlevel 1 goto :failed
echo.
echo ==^> 5/5 Initializing the local database
python canopy.py init
if errorlevel 1 goto :failed

if "%~1"=="--full" (
  echo ==^> Downloading all auto-downloadable sources (full dataset, ~3 GB, a long while^)
  python canopy.py setup all
)

echo.
echo Install complete.
echo.
echo Start the app - no terminal needed:
echo     double-click launch\CanOpener.bat
echo.
echo ...or, if you like terminals:
echo     .venv\Scripts\activate
echo     python app.py             rem opens the CanOpener desktop window
echo     python app.py --server    rem headless, LAN-only server ^(URL printed^)
echo.
echo Choose what data to download:
echo     python canopy.py setup --list
echo     python canopy.py setup  rem interactive pick
echo.
echo Live portal searches (grants / travel / contracts / ATI) work with no
echo local data - searches for a source without local data fetch it live.
exit /b 0

:failed
echo.
echo Install did not finish - see the error above. Fix it, then run launch\install.bat again.
pause
exit /b 1

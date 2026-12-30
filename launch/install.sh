#!/usr/bin/env bash
# CanOpener — one-command install (Linux / macOS)
# Usage: ./launch/install.sh             (installs app + desktop window)
#        ./launch/install.sh --full      (also downloads every auto-downloadable source)
#        ./launch/install.sh --no-window (headless: skip the desktop-window dependencies)
#        ./launch/install.sh --desktop   (Linux: register the "CanOpener" app-menu entry)
# (The launch/CanOpener.command / launch/CanOpener.sh launchers call this automatically
#  on first run — you only need to run it yourself if you like terminals.)
set -e
cd "$(dirname "$0")/.."

NO_WINDOW=0
FULL=0
DESKTOP=0
for a in "$@"; do
  [ "$a" = "--no-window" ] && NO_WINDOW=1
  [ "$a" = "--full" ] && FULL=1
  [ "$a" = "--desktop" ] && DESKTOP=1
done

PY="${PYTHON_BIN:-python3}"
if ! command -v "$PY" >/dev/null; then
  echo "Python not found — install Python 3.10+ first." >&2
  echo "  macOS:   https://www.python.org/downloads/  or  brew install python" >&2
  echo "  Windows: python.org installer (tick 'Add python.exe to PATH')" >&2
  echo "  Linux:   your distro's python3 (Ubuntu/Debian: sudo apt install python3-venv)" >&2
  exit 1
fi
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
  echo "Python 3.10 or newer is required (found: $("$PY" --version 2>&1))." >&2
  exit 1
}

if [ ! -d .venv ]; then
  echo "==> Creating virtual environment (.venv)"
  "$PY" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --quiet --upgrade pip
echo "==> Installing dependencies (duckdb, flask, pandas)"
pip install --quiet -r requirements/requirements.txt
if [ "$NO_WINDOW" -eq 0 ]; then
  case "$(uname -s)" in
    Darwin)
      echo "==> Installing desktop window (pywebview — uses the built-in macOS webview)"
      pip install --quiet pywebview || echo "   (window deps failed — the app still works in a browser)"
      ;;
    *)
      echo "==> Installing desktop window (pywebview + Qt WebEngine, ~150 MB)"
      pip install --quiet -r requirements/requirements-window.txt || echo "   (window deps failed — the app still works in a browser; on some distros: sudo apt install libminizip1)"
      ;;
  esac
fi

echo "==> Initializing local database (data/canopener.duckdb)"
python canopy.py init

if [ "$FULL" -eq 1 ]; then
  echo "==> Downloading all auto-downloadable sources (full dataset, ~3 GB, a long while)"
  python canopy.py setup all
fi

if [ "$DESKTOP" -eq 1 ] && [ "$(uname -s)" = "Linux" ]; then
  DIR="$(pwd)"
  APP_DIR="$HOME/.local/share/applications"
  mkdir -p "$APP_DIR"
  cat > "$APP_DIR/CanOpener.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=CanOpener
Comment=Search Canada's federal public records
Exec=$DIR/launch/CanOpener.sh
Path=$DIR
Icon=$DIR/app/static/img/logo-256.png
Terminal=false
Categories=Office;Utility;
EOF
  echo "==> Registered the 'CanOpener' app-menu entry"
fi

cat <<'EOF'

Install complete.

Start the app — no terminal needed:
    double-click the launcher (macOS: launch/CanOpener.command, Windows: launch/CanOpener.bat,
    Linux: launch/CanOpener.sh or the 'CanOpener' menu entry after ./launch/install.sh --desktop)

...or, if you like terminals:
    . .venv/bin/activate
    python app.py             # opens the CanOpener desktop window
    python app.py --server    # headless, LAN-only server (URL printed for you)

Choose what data to download (sizes are listed; estimates is tiny,
grants is ~2.5 GB, hansard is ~50-100 MB):
    python canopy.py setup --list
    python canopy.py setup            # interactive pick

Live portal searches (grants / travel / contracts / ATI) work with NO
local data — any search for a source without local data fetches it live.
EOF

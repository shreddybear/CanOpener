#!/bin/bash
# CanOpener — run one file and it does the rest (macOS).
# Double-click it. First run fetches CanOpener from GitHub, sets up Python's
# dependencies, then opens the app window.

pause() { read -n 1 -r -p "Press any key to close..."; }

dir="$(cd "$(dirname "$0")" && pwd)"

fetch_app() {
  local dest="$1" tmp src
  local url="https://github.com/shreddybear/CanOpener/archive/refs/heads/main.zip"
  tmp="$(mktemp -d)"
  local ok=0
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --max-time 300 -o "$tmp/co.zip" "$url" && ok=1
  elif command -v wget >/dev/null 2>&1; then
    wget -T 300 -q -O "$tmp/co.zip" "$url" && ok=1
  fi
  if [ "$ok" != "1" ] || [ ! -s "$tmp/co.zip" ]; then
    echo "Could not download CanOpener from GitHub."
    echo "Check your internet connection, then double-click again."
    rm -rf "$tmp"
    return 1
  fi
  if ! command -v unzip >/dev/null 2>&1; then
    echo "unzip is not installed - it is needed to unpack CanOpener."
    echo "Install the command line tools:  xcode-select --install"
    rm -rf "$tmp"
    return 1
  fi
  unzip -q "$tmp/co.zip" -d "$tmp" || { echo "Could not unpack the download. Try again."; rm -rf "$tmp"; return 1; }
  src="$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -n1)"
  mkdir -p "$dest"
  cp -R "$src"/. "$dest"/ || { rm -rf "$tmp"; return 1; }
  rm -rf "$tmp"
  [ -f "$dest/app.py" ]
}

# The launchers live in launch/; the app lives in the parent directory when we
# are a full copy, otherwise we fetch it once, into a .canopener folder next to
# the launchers.
root="$dir/.."
appdir="$root"
if [ ! -f "$root/app.py" ]; then
  appdir="$dir/.canopener"
  if [ ! -f "$appdir/app.py" ]; then
    echo "First run: fetching CanOpener from GitHub (one-time)..."
    fetch_app "$appdir" || { pause; exit 1; }
    echo
  fi
fi

cd "$appdir" || { pause; exit 1; }

find_python() {
  local c
  for c in "${PYTHON_BIN:-}" python3 python; do
    [ -n "$c" ] || continue
    command -v "$c" >/dev/null 2>&1 || continue
    "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null && { echo "$c"; return 0; }
  done
  return 1
}

PY="$(find_python)" || {
  echo "CanOpener needs Python 3.10 or newer, and none was found on this Mac."
  echo
  echo "  1. Download the installer:  https://www.python.org/downloads/macos/"
  echo "  2. Install it (click through the wizard)."
  echo "  3. Double-click this launcher again."
  pause
  exit 1
}

export PYTHON_BIN="$PY"
if [ ! -x .venv/bin/python ]; then
  echo "Setting up CanOpener (a minute or two, you will see progress)..."
  echo
  ./launch/install.sh || { echo; echo "Setup failed - fix the message above, then double-click again."; pause; exit 1; }
  echo
fi

exec .venv/bin/python app.py

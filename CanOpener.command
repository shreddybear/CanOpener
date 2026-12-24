#!/bin/bash
# CanOpener — double-click to run (macOS)
cd "$(dirname "$0")" || exit 1

find_python() {
  for c in python3 python; do
    command -v "$c" >/dev/null 2>&1 || continue
    "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null && { echo "$c"; return 0; }
  done
  return 1
}

PY=$(find_python) || {
  echo "CanOpener needs Python 3.10 or newer, and none was found on this Mac."
  echo
  echo "  1. Download the installer:  https://www.python.org/downloads/macos/"
  echo "  2. Install it (click through the wizard)."
  echo "  3. Double-click CanOpener.command again."
  echo
  read -n 1 -r -p "Press any key to close..."
  exit 1
}

export PYTHON_BIN="$PY"
if [ ! -x .venv/bin/python ]; then
  echo "First run: setting up CanOpener (a minute or two, you'll see progress)..."
  echo
  ./install.sh || { echo; echo "Setup failed — fix the message above, then double-click again."; read -n 1 -r -p "Press any key to close..."; exit 1; }
  echo
fi

exec .venv/bin/python app.py

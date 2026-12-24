#!/usr/bin/env bash
# CanOpener — double-click / menu launcher (Linux)
cd "$(dirname "$0")" || exit 1

find_python() {
  for c in "$PYTHON_BIN" python3 python; do
    [ -n "$c" ] || continue
    command -v "$c" >/dev/null 2>&1 || continue
    "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null && { echo "$c"; return 0; }
  done
  return 1
}

PY=$(find_python) || {
  echo "CanOpener needs Python 3.10 or newer, and none was found."
  echo "Ubuntu/Debian:  sudo apt install python3 python3-venv"
  echo "Then run this file again."
  exit 1
}

export PYTHON_BIN="$PY"
if [ ! -x .venv/bin/python ]; then
  echo "First run: setting up CanOpener (a minute or two, you'll see progress)..."
  echo
  ./install.sh || { echo; echo "Setup failed — fix the message above, then run this file again."; exit 1; }
  echo
fi

exec .venv/bin/python app.py

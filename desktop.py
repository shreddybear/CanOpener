"""Entry point for the packaged (PyInstaller) build — the .exe / .app / AppImage.

The installers ship the app only, no data: the database, the download cache
(the bundle and per-source pieces land under <data>/cache) and the startup
error log all live in a per-user data directory, so an uninstall leaves your
data untouched by default (the Windows uninstaller offers to delete it —
packaging/CanOpener.iss).

Windows:  %LOCALAPPDATA%\\CanOpener
macOS:    ~/Library/Application Support/CanOpener
Linux:    ~/.local/share/CanOpener  (honours $XDG_DATA_HOME)
"""
from __future__ import annotations

import os
import pathlib
import sys


def data_dir() -> pathlib.Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(pathlib.Path.home() / "AppData" / "Local")
        return pathlib.Path(base) / "CanOpener"
    if sys.platform == "darwin":
        return pathlib.Path.home() / "Library" / "Application Support" / "CanOpener"
    base = os.environ.get("XDG_DATA_HOME") or str(pathlib.Path.home() / ".local" / "share")
    return pathlib.Path(base) / "CanOpener"


def _app_module():
    """Load the top-level app.py under an alias.

    Its plain name is shadowed by the app/ package (the Flask app), so
    `import app` gives the package, not the module — in a frozen bundle
    app.py is shipped as a data file (see packaging/canopener.spec).
    """
    import importlib.util

    if getattr(sys, "frozen", False):
        path = pathlib.Path(getattr(sys, "_MEIPASS", ".")) / "app.py"
    else:
        path = pathlib.Path(__file__).resolve().parent / "app.py"
    spec = importlib.util.spec_from_file_location("_canopener_app", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> None:
    base = data_dir()
    base.mkdir(parents=True, exist_ok=True)
    argv = sys.argv[1:]
    if not any(a == "--db" or a.startswith("--db=") for a in argv):
        argv = ["--db", str(base / "canopener.duckdb"), *argv]
    sys.argv = ["canopener", *argv]
    _app_module().main()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        import traceback

        tb = traceback.format_exc()
        try:
            sys.stderr.write(tb)
        except Exception:
            pass
        # the packaged app has no console on first launch — keep the traceback visible
        log = data_dir() / "canopener-error.log"
        try:
            log.write_text(tb, encoding="utf-8")
        except OSError:
            log = None
        # the packaged build is a console-less (GUI) exe: without this, a
        # startup failure (window mode or --server) is invisible
        if sys.platform == "win32" and log is not None:
            try:
                import ctypes

                ctypes.windll.user32.MessageBoxW(
                    0, f"CanOpener failed to start.\n\nDetails: {log}", "CanOpener", 0x10
                )
            except Exception:
                pass
        sys.exit(1)

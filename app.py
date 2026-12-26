from __future__ import annotations

import argparse
import pathlib

from app.server import create_app

ROOT = pathlib.Path(__file__).parent


def _port_open(port: int) -> bool:
    import socket

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _lan_ip() -> str:
    """IP of the interface with the default route — the LAN this box is on.

    Binding the server to it makes it reachable from the local network and
    nowhere else (no 0.0.0.0, so it never appears on WAN or other interfaces).
    """
    import socket

    for probe in ("8.8.8.8", "1.1.1.1"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((probe, 80))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            pass
    return "127.0.0.1"


def _preload_minizip() -> None:
    """PyQt6-WebEngine needs libminizip.so.1 (Linux only); use the system copy or the vendored one."""
    import ctypes
    import os
    import sys

    if sys.platform != "linux":
        return
    try:
        ctypes.CDLL("libminizip.so.1")
        return
    except OSError:
        pass
    candidates = [
        ROOT / "runtime" / "libminizip" / "libminizip.so.1",
        pathlib.Path("/snap/gnome-46-2404/current/usr/lib/aarch64-linux-gnu/libminizip.so.1"),
    ]
    for c in candidates:
        if not c.exists():
            continue
        try:
            ctypes.CDLL(str(c), mode=ctypes.RTLD_GLOBAL)
        except OSError:
            continue
        # QtWebEngine spawns helper processes; they need the lib on their own
        os.environ["LD_LIBRARY_PATH"] = str(c.parent) + os.pathsep + os.environ.get("LD_LIBRARY_PATH", "")
        return


def _ensure_webview2() -> None:
    """Windows: the desktop window needs the Microsoft Edge WebView2 runtime.

    The installer usually handles this at setup time (the bootstrapper is
    shipped in the app folder); if it is still missing, run that bundled
    bootstrapper with the exact command the Microsoft docs document
    ("/silent /install"), or point the user at the Microsoft download.
    Exits the app on failure — the window cannot render without the
    runtime.
    """
    import sys

    if sys.platform != "win32":
        return

    import ctypes
    import pathlib
    import subprocess
    import winreg

    GUIDS = (
        "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
        "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",
        "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",
        "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",
    )
    MIN_BUILD = (86, 0, 622, 0)

    def build_of(root: int, view: int, guid: str):
        # The runtime registers under the EdgeUpdate Clients key. Per the
        # Microsoft docs (Distribute your app and the WebView2 Runtime,
        # updated 2026-10), on 64-bit Windows a per-machine install writes
        # the 32-bit registry view (the WOW6432Node tree) even on x64, and
        # a per-user install writes under HKCU — so every view is checked,
        # not just the native one (checking one view reports an installed
        # runtime as missing, and the bootstrapper then fails with a
        # 0x8004xxxx error).
        path = rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"
        try:
            with winreg.OpenKey(root | view, path, 0, winreg.KEY_READ) as key:
                value = winreg.QueryValueEx(key, "pv")[0]
            return tuple(int(part) for part in str(value).split("."))
        except (OSError, ValueError):
            return None

    def have_runtime() -> bool:
        return any(
            (build := build_of(root, view, guid)) is not None and build >= MIN_BUILD
            for guid in GUIDS
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER)
            for view in (0, winreg.KEY_WOW64REG)
        )

    if have_runtime():
        return

    def say(message: str) -> None:
        ctypes.windll.user32.MessageBoxW(0, message, "CanOpener", 0)

    boot = pathlib.Path(sys.executable).parent / "webview2-bootstrapper.exe"
    if boot.exists():
        say(
            "CanOpener needs the Microsoft Edge WebView2 runtime.\n\n"
            "Installing it now — it downloads from Microsoft, so this takes\n"
            "as long as your connection allows.\n\n"
            "If nothing appears, check your connection and start CanOpener again."
        )
        try:
            subprocess.run(
                [str(boot), "/silent", "/install"],
                check=False,
                timeout=900,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        if have_runtime():
            return
    say(
        "CanOpener needs the Microsoft Edge WebView2 runtime,\n"
        "which could not be installed automatically on this PC.\n\n"
        "Install it manually (needs an internet connection), then start\n"
        "CanOpener again:\n"
        "https://go.microsoft.com/fwlink/p/?LinkId=2124703\n\n"
        "If it cannot be installed at all, you can still use CanOpener:\n"
        "run CanOpener.exe --server and open http://127.0.0.1:8321 in a browser."
    )
    sys.exit(1)


def _has_display() -> bool:
    import os
    import sys

    if sys.platform.startswith("win"):
        return True
    if sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY")) or bool(os.environ.get("WAYLAND_DISPLAY"))


def run_window(db_path: str, port: int) -> None:
    import os
    import threading
    import time

    _preload_minizip()
    _ensure_webview2()
    import webview

    reusing = _port_open(port)
    if not reusing:
        app = create_app(db_path)
        t = threading.Thread(
            target=lambda: app.run(host="127.0.0.1", port=port, debug=False, threaded=True),
            daemon=True,
        )
        t.start()
        for _ in range(50):
            if _port_open(port):
                break
            time.sleep(0.2)
    # the WinForms backend does System.Drawing.Icon(path), which rejects PNGs
    icon = ROOT / "app" / "static" / "img" / ("logo.ico" if os.name == "nt" else "logo-256.png")
    webview.create_window("CanOpener", f"http://127.0.0.1:{port}", width=1500, height=950)
    webview.start(icon=str(icon) if icon.exists() else None)
    print("CanOpener window closed." + ("  (existing server left running)" if reusing else "  (server stopped)"))


def run_server(db_path: str, host: str, port: int, lan_only: bool) -> None:
    if lan_only and host in ("", "auto"):
        ip = _lan_ip()
        if ip == "127.0.0.1":
            print("no LAN interface found — falling back to localhost only")
            host = ip
        else:
            # bind the specific LAN interface: reachable from the local
            # network and nowhere else. A loopback listener runs alongside it
            # (same process, same database) so local windows/browsers still work.
            import threading

            app = create_app(db_path)
            threading.Thread(
                target=lambda: app.run(host="127.0.0.1", port=port, debug=False, threaded=True),
                daemon=True,
            ).start()
            print(f"CanOpener server on the LAN: http://{ip}:{port}  (db: {db_path})")
            print("reachable from devices on this network; not from outside it. Ctrl-C stops it.")
            app.run(host=ip, port=port, debug=False, threaded=True)
            return
    print(f"CanOpener running at http://{host}:{port}  (db: {db_path})")
    app = create_app(db_path)
    app.run(host=host, port=port, debug=False, threaded=True)


def main():
    p = argparse.ArgumentParser(prog="canopener")
    p.add_argument("--db", default=str(ROOT / "data" / "canopener.duckdb"))
    p.add_argument("--host", default="auto", help="bind address for server mode ('auto' = this machine's LAN IP)")
    p.add_argument("--port", type=int, default=8321)
    p.add_argument("--server", action="store_true", help="headless server bound to this machine's LAN (not beyond)")
    p.add_argument("--window", action="store_true", help="explicitly open the desktop window (also the default)")
    args = p.parse_args()

    if args.server:
        run_server(args.db, args.host, args.port, lan_only=True)
        return

    if _has_display():
        run_window(args.db, args.port)
        return
    print("no display found — starting a local server instead:")
    run_server(args.db, "127.0.0.1", args.port, lan_only=False)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import sys
        import traceback

        tb = traceback.format_exc()
        sys.stderr.write(tb)
        # pythonw (double-click launch) has no console - keep the traceback visible
        try:
            (ROOT / "canopener-error.log").write_text(tb, encoding="utf-8")
        except OSError:
            pass
        sys.exit(1)

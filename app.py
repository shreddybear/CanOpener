from __future__ import annotations

import argparse
import pathlib

from app.server import create_app, register_shutdown_hooks, register_window_close
from core import db as dbmod

ROOT = pathlib.Path(__file__).parent


def _port_open(port: int) -> bool:
    import socket

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _server_ready(port: int) -> bool:
    # an open port is not a ready app: the socket binds before the server
    # can answer, so probe with a real request. The window must not leave
    # its opening page until the app actually responds (a premature load is
    # how the browser's error page used to flash at startup).
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as r:
            return 200 <= r.status < 300
    except Exception:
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
        ROOT / "packaging" / "runtime" / "libminizip" / "libminizip.so.1",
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


def _ensure_webview2(db_path: str = "") -> None:
    """Windows: the desktop window needs the Microsoft Edge WebView2 runtime.

    The installer usually handles this at setup time (the bootstrapper is
    shipped in the app folder); if it is still missing, run that bundled
    bootstrapper with the exact command the Microsoft docs document
    ("/silent /install"), or point the user at the Microsoft download.
    Exits the app on failure — the window cannot render without the
    runtime. A failed auto-install appends its exit code to
    canopener-error.log so the cause is diagnosable.
    """
    import datetime
    import sys

    if sys.platform != "win32":
        return

    import ctypes
    import pathlib
    import subprocess
    import winreg

    def log(line: str) -> None:
        if not db_path:
            return
        try:
            stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with open(pathlib.Path(db_path).parent / "canopener-error.log", "a", encoding="utf-8") as f:
                f.write(f"[webview2 {stamp}] {line}\n")
        except OSError:
            pass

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
        # 0x8004xxxx error). The WOW64 flag belongs in the ACCESS
        # (samDesired) parameter — the same form the standard library uses
        # (KEY_READ | KEY_WOW64_32KEY). OR-ing it onto the root handle is
        # not a documented RegOpenKeyEx usage: the HKEY_* constants already
        # occupy the low handle bits, so "root | view" either re-opens the
        # native view or passes a mangled handle, and the 32-bit view —
        # where per-machine runtimes live — is never read. (That bug kept
        # an installed 159.x runtime invisible on the owner's box.)
        path = rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"
        try:
            access = winreg.KEY_READ | (view if view else 0)
            with winreg.OpenKey(root, path, 0, access) as key:
                value = winreg.QueryValueEx(key, "pv")[0]
            return tuple(int(part) for part in str(value).split("."))
        except (OSError, ValueError):
            return None

    def loader_version():
        # The authoritative check — the docs' "Approach 2": the WebView2
        # loader asks the OS for the available runtime version. pywebview
        # uses exactly this loader to create the environment, so a version
        # from it means the window can render. (Registry reads can miss a
        # freshly installed runtime: the EdgeUpdate-based install registers
        # asynchronously, even after the bootstrapper has exited.)
        base = pathlib.Path(sys.executable).parent
        candidates = [
            base / "webview" / "lib" / "runtimes" / "win-x64" / "native" / "WebView2Loader.dll",
            base / "_internal" / "webview" / "lib" / "runtimes" / "win-x64" / "native" / "WebView2Loader.dll",
            base / "WebView2Loader.dll",
            pathlib.Path(__file__).parent.parent / "webview" / "lib" / "runtimes" / "win-x64" / "native" / "WebView2Loader.dll",
        ]
        try:
            import webview as _wv

            candidates.append(pathlib.Path(_wv.__file__).parent / "lib" / "runtimes" / "win-x64" / "native" / "WebView2Loader.dll")
        except Exception:
            pass
        for cand in candidates:
            if not cand.exists():
                continue
            try:
                lib = ctypes.CDLL(str(cand))
                buf = ctypes.create_unicode_buffer(256)
                if lib.GetAvailableCoreWebView2BrowserVersionString(buf) == 0 and buf.value:
                    return buf.value
            except (OSError, AttributeError):
                continue
        return None

    def detect():
        """-> (ok, details): ok = a runtime new enough for us is present."""
        details: list[str] = []
        ok = False
        v = loader_version()
        if v:
            try:
                vbuild = tuple(int(part) for part in v.split(".")[:4])
            except ValueError:
                vbuild = None
            if vbuild:
                if vbuild >= MIN_BUILD:
                    ok = True
                    details.append(f"loader API: {v}")
                else:
                    details.append(f"loader API: {v} — below floor {MIN_BUILD[0]}.{MIN_BUILD[1]}.{MIN_BUILD[2]}.{MIN_BUILD[3]} (bootstrapper will update)")
            else:
                details.append(f"loader API: {v!r} (unparseable)")
        else:
            details.append("loader API: no version (dll not found or no runtime)")
        for guid in GUIDS:
            for root, rname in ((winreg.HKEY_LOCAL_MACHINE, "HKLM"), (winreg.HKEY_CURRENT_USER, "HKCU")):
                for view, vname in ((0, "native"), (winreg.KEY_WOW64_32KEY, "32-bit")):
                    build = build_of(root, view, guid)
                    if build is None:
                        continue
                    label = f"registry {rname}/{vname} {guid[:8]}…: {'.'.join(map(str, build))}"
                    if build >= MIN_BUILD:
                        ok = True
                    else:
                        label += " (below floor)"
                    details.append(label)
        return ok, details

    ok, details = detect()
    if ok:
        log(f"WebView2 runtime present at launch — {'; '.join(details)}")
        return
    log("WebView2 runtime NOT detected at launch — " + "; ".join(details))

    def say(message: str) -> None:
        ctypes.windll.user32.MessageBoxW(0, message, "CanOpener", 0)

    import time

    boot = pathlib.Path(sys.executable).parent / "webview2-bootstrapper.exe"
    boot_rc = None
    if boot.exists():
        say(
            "CanOpener needs the Microsoft Edge WebView2 runtime.\n\n"
            "Installing it now — it downloads from Microsoft, so this takes\n"
            "as long as your connection allows.\n\n"
            "If nothing appears, check your connection and start CanOpener again."
        )
        try:
            boot_rc = subprocess.run(
                [str(boot), "/silent", "/install"],
                check=False,
                timeout=900,
            ).returncode
        except OSError as e:
            log(f"bootstrapper could not start: {e!r}")
        except subprocess.TimeoutExpired:
            boot_rc = "timeout-900s"
            log("bootstrapper timed out after 900 s")
        # The EdgeUpdate-based install registers asynchronously: the
        # bootstrapper can exit long before the runtime shows up — poll
        # instead of checking once.
        for attempt in range(40):
            time.sleep(3)
            ok, details = detect()
            if ok:
                log("bootstrapper exit %s — runtime present after %d s (%s), continuing" % (boot_rc, 3 * (attempt + 1), "; ".join(details)))
                return
        log(
            f"runtime still not detected 120 s after bootstrapper (exit code {boot_rc}) — "
            + "; ".join(details)
            + "; manual options: elevated cmd run of the bootstrapper, the Microsoft download page, "
            "or the documented offline path (standalone installer)"
        )
    else:
        log("bundled webview2-bootstrapper.exe not found in the app folder")
    log_path = f"{pathlib.Path(db_path).parent / 'canopener-error.log'}" if db_path else "(no data dir known)"
    say(
        "CanOpener needs the Microsoft Edge WebView2 runtime,\n"
        "which could not be installed automatically on this PC.\n\n"
        f"Details: {log_path}\n\n"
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


def _db_in_use(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return (
        "already open" in msg
        or "could not lock" in msg
        or "could not set lock" in msg
        or "file is already in use" in msg
        or "database file is already open" in msg
    )


class _InstanceBusy(Exception):
    """Another CanOpener process still holds (or is still releasing) the
    database. This is not a failure — the first instance is running or
    closing — so the launcher says so and exits quietly."""


def _create_server_app(db_path: str):
    """create_app, with an actionable message when another instance holds the DB.

    DuckDB allows one writer per file: a second CanOpener process (window
    plus --server, or two --server runs) dies here with a raw IO error.
    """
    try:
        return create_app(db_path)
    except Exception as e:
        if _db_in_use(e):
            raise _InstanceBusy(
                "another CanOpener instance has the database open - the app window (or an "
                "earlier --server run) is probably still running. Close CanOpener and try "
                "again; if a CanOpener server is already running, just use its URL "
                "instead of starting a second one."
            ) from e
        raise


def _can_bind(host: str, port: int) -> bool:
    """True when a listener could be opened on this address right now."""
    import socket

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _write_server_note(db_path: str, where: str, reused: bool) -> None:
    # the packaged Windows build is a console-less (GUI) exe - without a
    # terminal the running server's address is invisible; leave it in the
    # data directory so it can be found
    try:
        import time as _time

        note = pathlib.Path(db_path).parent / "canopener-server.txt"
        note.write_text(
            ("(reused an already-running server) " if reused else "")
            + f"CanOpener server: {where}\n"
            f"started: {_time.strftime('%Y-%m-%d %H:%M:%S')}\n",
            encoding="utf-8",
        )
    except OSError:
        pass


def _say_native(title: str, message: str) -> None:
    """A native dialog — the only user feedback available before the window
    exists (on a first launch with a pending migration there is no window yet).
    Windows: a real message box; elsewhere: the console (the console build has
    one)."""
    import sys

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, title, 0x40)
            return
        except Exception:
            pass
    print(message, flush=True)


def _first_run_notice(db_path: str, native: bool) -> None:
    """The one-time B19 rekey is pending on this database. That first launch
    then spends its startup re-keying (tens of seconds) with no window yet in
    window mode, so say so — otherwise the app looks frozen. Cheap read-only
    pre-check; nothing is written here."""
    if not pathlib.Path(db_path).exists():
        return  # fresh install: no data to rekey
    try:
        con = dbmod.open_db(db_path, create=False)
    except Exception:
        return
    try:
        needed = dbmod.briefing_rekey_needed(con)
    except Exception:
        needed = False
    finally:
        con.close()
    if not needed:
        return
    if native:
        _say_native(
            "CanOpener — first run",
            "Preparing your data on this first run:\n\n"
            "Briefing note identifiers are being re-keyed to a stable scheme.\n"
            "This happens once and takes up to a minute; no window appears\n"
            "until it finishes. Please wait.",
        )
    else:
        print(
            "first run: re-keying briefing note ids (one-time, up to a minute) — "
            "the server is ready only after it finishes",
            flush=True,
        )


def _serve(app, host: str, port: int, servers: list) -> None:
    """Serve until the server is shut down (the web UI's Stop button).

    make_server (unlike app.run) returns the server object before the serve
    loop begins, so the shutdown endpoint can stop it mid-flight.
    """
    from werkzeug.serving import make_server

    s = make_server(host, port, app, threaded=True)
    servers.append(s)
    s.serve_forever()


class _ReportBridge:
    """Native save helpers for the record report (desktop window only)."""

    def __init__(self) -> None:
        self._window = None

    def _basename(self, name: str) -> str:
        name = str(name or "").strip()
        return pathlib.PurePath(name).name or "canopener-report.png"

    def _pywebview_save(self, name: str):
        try:
            import webview
        except Exception:
            return "error"
        fn = getattr(self._window, "create_file_dialog", None)
        if not callable(fn):
            return "error"
        try:
            result = fn(
                webview.FileDialog.SAVE,
                save_filename=name,
                file_types=("PNG image (*.png)",),
            )
        except Exception:
            return "error"
        if not result:
            return None
        return str(result[0])

    def _tk_save(self, name: str):
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            path = filedialog.asksaveasfilename(
                title="Save report",
                defaultextension=".png",
                initialfile=name,
                filetypes=[("PNG image", "*.png")],
            )
            root.destroy()
            return str(path) if path else None
        except Exception:
            return None

    def _windows_save(self, name: str):
        try:
            import ctypes

            ctypes.windll.ole32.CoInitializeEx(None, 2)
            import clr

            clr.AddReference("System.Windows.Forms")
            import System.Windows.Forms as WinForms

            dlg = WinForms.SaveFileDialog()
            dlg.Title = "Save report"
            dlg.Filter = "PNG image (*.png)|*.png"
            dlg.FileName = name
            dlg.AddExtension = True
            dlg.DefaultExt = "png"
            if int(dlg.ShowDialog()) == 1:
                return str(dlg.FileName)
            return None
        except Exception:
            return self._tk_save(name)

    def _mac_save(self, name: str):
        try:
            import subprocess

            script = f'choose save name default name "{name}" with prompt "Save report"'
            p = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=120)
            if p.returncode == 0 and p.stdout.strip():
                return p.stdout.strip()
            return None
        except Exception:
            return self._tk_save(name)

    def _linux_save(self, name: str):
        import shutil
        import subprocess

        home = str(pathlib.Path.home())
        candidates = (
            ["zenity", "--save", "--title=Save report", "--file-filter=PNG image (*.png)", f"--filename={home}/{name}"],
            ["kdialog", "--getsavefilename", f"{home}/{name}", "PNG image (*.png)", "--title=Save report"],
        )
        for cmd in candidates:
            if not shutil.which(cmd[0]):
                continue
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            except Exception:
                continue
            if p.returncode == 0 and p.stdout.strip():
                return p.stdout.strip()
            if p.returncode not in (0, 127):
                return None
        return self._tk_save(name)

    def _downloads_save(self, name: str) -> str:
        d = pathlib.Path.home() / "Downloads"
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        i = 1
        while p.exists():
            p = d / f"{p.stem}-{i}{p.suffix}"
            i += 1
        return str(p)

    def _save_path(self, name: str):
        import sys

        name = self._basename(name)
        if self._window is not None:
            result = self._pywebview_save(name)
            if result is None:
                return None
            if result != "error":
                return result
        if sys.platform == "win32":
            path = self._windows_save(name)
        elif sys.platform == "darwin":
            path = self._mac_save(name)
        else:
            path = self._linux_save(name)
        if path:
            return str(path)
        return self._downloads_save(name)

    def save_png(self, data_url: str, default_name: str):
        import base64

        try:
            if not isinstance(data_url, str) or not data_url.startswith("data:image/png;base64,"):
                return {"error": "The report image was not ready."}
            payload = base64.b64decode(data_url.split(",", 1)[1], validate=True)
        except Exception as e:
            return {"error": f"Could not read the report image: {e}"}
        try:
            path = self._save_path(default_name)
        except Exception as e:
            return {"error": f"Could not open the save dialog: {e}"}
        if not path:
            return None
        try:
            pathlib.Path(path).write_bytes(payload)
        except OSError as e:
            return {"error": f"Could not save the file: {e}"}
        return {"path": str(path)}

    def open_folder(self, path: str) -> None:
        import shutil
        import subprocess
        import sys

        p = pathlib.Path(str(path or ""))
        if not p.exists():
            return
        folder = p.parent if p.suffix else p
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", str(folder)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            elif shutil.which("xdg-open"):
                subprocess.Popen(["xdg-open", str(folder)])
            elif shutil.which("gio"):
                subprocess.Popen(["gio", "open", str(folder)])
        except Exception:
            pass


def _page_url(body: str) -> str:
    # a data: URL, so the page needs no server (the database — and the
    # server that would serve a page — may still be opening)
    import urllib.parse

    return "data:text/html," + urllib.parse.quote(
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<style>"
        "body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;"
        "background:#101722;color:#dde6f1;font-family:system-ui,'Segoe UI',sans-serif;}"
        ".box{text-align:center;padding:24px;max-width:420px;}"
        ".logo{width:120px;height:120px;}"
        ".title{margin-top:16px;font-size:18px;font-weight:600;}"
        ".sub{margin-top:12px;font-size:13px;color:#97a4b8;}"
        "</style></head><body><div class='box'>" + body + "</div></body></html>"
    )


def _logo_tag() -> str:
    p = ROOT / "app" / "static" / "img" / "logo-256.png"
    if not p.exists():
        return ""
    import base64

    return (
        "<img class='logo' alt='' src='data:image/png;base64,"
        + base64.b64encode(p.read_bytes()).decode("ascii")
        + "'/>"
    )


def _opening_page_url() -> str:
    return _page_url(
        _logo_tag()
        + "<div class='title'>Opening your data…</div>"
        "<div class='sub'>this can take a minute on a first run</div>"
    )


def _error_page_url(title: str, sub: str) -> str:
    import html as _html

    return _page_url(
        _logo_tag()
        + "<div class='title'>" + _html.escape(title) + "</div>"
        + "<div class='sub'>" + _html.escape(sub) + "</div>"
    )


def _window_opener(db_path: str, port: int, window) -> None:
    # the database opens on this background thread while the "Opening your
    # data…" window is on screen; when the server answers, the window loads
    # the real app. (webview.start() must run on the main thread — it is the
    # GUI loop — so the slow open cannot happen before it.)
    import time
    import traceback

    try:
        _first_run_notice(db_path, native=True)
        app = _create_server_app(db_path)
    except _InstanceBusy as e:
        # a second launch while the first is running or closing: say so and
        # go away quietly — this is not a failure
        _say_native(
            "CanOpener",
            "CanOpener is still running or closing.\n\nWait a moment, then start it again.",
        )
        print(f"second launch refused: {e}", flush=True)
        try:
            window.destroy()
        except Exception:
            pass
        return
    except Exception as e:
        tb = traceback.format_exc()
        try:
            (ROOT / "canopener-error.log").write_text(tb, encoding="utf-8")
        except OSError:
            pass
        _say_native(
            "CanOpener",
            f"CanOpener could not open your data.\n\n{str(e)[:300]}\n\nDetails: {ROOT / 'canopener-error.log'}",
        )
        try:
            window.destroy()
        except Exception:
            pass
        return
    servers: list = []
    register_shutdown_hooks(servers)
    import threading

    def _serve_guarded() -> None:
        try:
            _serve(app, "127.0.0.1", port, servers)
        except Exception:
            # a dead server thread is rare (the port was free a moment ago
            # and another process took it, for instance) — record it where
            # the logo page's error text points
            try:
                (ROOT / "canopener-error.log").write_text(traceback.format_exc(), encoding="utf-8")
            except OSError:
                pass

    serve_t = threading.Thread(target=_serve_guarded, daemon=True)
    serve_t.start()
    # wait until the app actually answers — not just until the port opens
    # (the socket binds before it can serve), and not for a fixed time
    # (a slow first run used to time out and load a dead port, which the
    # browser showed as an error page). The logo page stays up until then.
    while not _server_ready(port):
        if not serve_t.is_alive():
            # the server died before it could answer: say so on the logo
            # page instead of leaving the window spinning or loading an
            # error page
            window.load_url(_error_page_url(
                "The built-in server stopped before it could start.",
                "Details are in canopener-error.log next to the app.",
            ))
            return
        time.sleep(0.5)
    window.load_url(f"http://127.0.0.1:{port}")


def run_window(db_path: str, port: int) -> None:
    import os
    import threading

    _preload_minizip()
    _ensure_webview2(db_path)
    import webview

    reusing = _port_open(port)
    # the WinForms backend does System.Drawing.Icon(path), which rejects PNGs
    icon = ROOT / "app" / "static" / "img" / ("logo.ico" if os.name == "nt" else "logo-256.png")
    report_bridge = _ReportBridge()
    if reusing:
        # an earlier run already serves: the data is open, straight to the app
        url = f"http://127.0.0.1:{port}"
        window = webview.create_window("CanOpener", url, width=1500, height=950, js_api=report_bridge)
    else:
        # the window appears first, with a small "Opening your data…" page;
        # the database (and a first-run migration) can take a while, and
        # without this a slow open looks dead
        window = webview.create_window("CanOpener", _opening_page_url(), width=1500, height=950, js_api=report_bridge)
        threading.Thread(
            target=_window_opener,
            args=(db_path, port, window),
            daemon=True,
        ).start()
    report_bridge._window = window
    # the web UI's Stop button stops the server; the window itself has to be
    # destroyed from the Python side — JS window.close() cannot close a
    # WebView2 main window, so without this the app would sit with a dead
    # server and a live window
    register_window_close(window.destroy)
    webview.start(icon=str(icon) if icon.exists() else None)
    print("CanOpener window closed." + ("  (existing server left running)" if reusing else "  (server stopped)"))


def run_server(db_path: str, host: str, port: int, lan_only: bool) -> None:
    if _port_open(port):
        # another CanOpener instance already serves on this port; it owns the
        # database, so a second server could not start anyway - point at the
        # running one instead of dying on the bind.
        where = f"http://127.0.0.1:{port}"
        print(f"a CanOpener server is already running at {where} - reusing it; nothing new was started.")
        _write_server_note(db_path, where, reused=True)
        return

    _first_run_notice(db_path, native=False)

    if lan_only and host in ("", "auto"):
        ip = _lan_ip()
        if ip == "127.0.0.1":
            print("no LAN interface found — falling back to localhost only")
            host = ip
        elif not _can_bind(ip, port):
            # the default-route IP is gone (NIC switched, VPN, stale DHCP):
            # binding it would crash the process, so serve on loopback
            print(f"LAN address {ip} cannot be bound (network changed?) — falling back to localhost only")
            host = "127.0.0.1"
        else:
            # bind the specific LAN interface: reachable from the local
            # network and nowhere else. A loopback listener runs alongside it
            # (same process, same database) so local windows/browsers still work.
            import threading

            app = _create_server_app(db_path)
            servers: list = []
            register_shutdown_hooks(servers)
            # the main server's socket is created BEFORE anything serves, so a
            # Stop click in the first moments can never miss it (the loopback
            # listener is a daemon and dies with the process either way)
            from werkzeug.serving import make_server

            main_s = make_server(ip, port, app, threaded=True)
            servers.append(main_s)
            threading.Thread(
                target=lambda: _serve(app, "127.0.0.1", port, servers),
                daemon=True,
            ).start()
            print(f"CanOpener server on the LAN: http://{ip}:{port}  (db: {db_path})")
            print("reachable from devices on this network; not from outside it. Stop button in the UI or Ctrl-C stops it.")
            _write_server_note(db_path, f"http://{ip}:{port} (loopback: http://127.0.0.1:{port})", reused=False)
            main_s.serve_forever()
            return
    print(f"CanOpener running at http://{host}:{port}  (db: {db_path})")
    app = _create_server_app(db_path)
    _write_server_note(db_path, f"http://{host}:{port}", reused=False)
    servers: list = []
    register_shutdown_hooks(servers)
    _serve(app, host, port, servers)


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
    except _InstanceBusy as e:
        # a second launch while the first is running or closing — say so and
        # wait, instead of an error trace (window mode handles this in
        # _window_opener, once its opening window is on screen)
        import sys

        _say_native(
            "CanOpener",
            "CanOpener is still running or closing.\n\nWait a moment, then start it again.",
        )
        print(f"second launch refused: {e}", flush=True)
        sys.exit(0)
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

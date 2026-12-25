# PyInstaller spec for the packaged CanOpener desktop app.
#
#   Windows:  pyinstaller packaging/canopener.spec   ->  dist/CanOpener/CanOpener.exe
#   macOS:    pyinstaller packaging/canopener.spec   ->  dist/CanOpener.app
#   Linux:    pyinstaller packaging/canopener.spec   ->  dist/CanOpener/  (AppImage-ready)
#
# The entry point is desktop.py (per-user data directory; see that file).
# app.py / canopy.py stay the source-checkout entry points.
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

# PyInstaller runs this spec with CWD = the spec's directory; anchor all
# relative paths (entry script, datas, icon) to the repo root instead.
# (SPECPATH is provided by PyInstaller in the spec namespace.)
ROOT = os.path.dirname(os.path.abspath(SPECPATH))
os.chdir(ROOT)

# In a frozen bundle the Python modules live in the archive, not on disk —
# so filesystem-based lookups need their targets shipped as data:
#  - app/static  (Flask static files, window icon)
#  - core/*      (schema.sql, pieces.json read relative to __file__)
#  - connectors/ (registry.py auto-discovers connectors by globbing this dir;
#                 the .py copies are inert — imports resolve from the archive)
datas = [
    (os.path.join(ROOT, "app", "static"), "app/static"),
    (os.path.join(ROOT, "app.py"), "."),  # file entry: dest is the directory, basename kept
    (os.path.join(ROOT, "connectors"), "connectors"),
    (os.path.join(ROOT, "core", "schema.sql"), "core"),
    (os.path.join(ROOT, "core", "pieces.json"), "core"),
]

# desktop.py loads app.py from its file path at runtime, so PyInstaller's
# static scan never sees app.py's graph — pull the app package + the
# window library in explicitly. Connector discovery is dynamic
# (importlib) and pywebview's platform backends are imported at runtime,
# so those are collected too.
hidden = (
    ["app", "app.server", "webview"]
    + collect_submodules("webview")
    + collect_submodules("connectors")
)
if sys.platform == "win32":
    hidden += ["pythonnet"]
elif sys.platform == "darwin":
    hidden += ["pyobjc"]
else:
    hidden += ["qtpy"] + collect_submodules("qtpy") + [
        "PyQt6", "PyQt6.QtCore", "PyQt6.QtGui", "PyQt6.QtWidgets",
        "PyQt6.QtWebEngineCore", "PyQt6.QtWebEngineWidgets",
    ]

if os.name == "nt":
    icon = os.path.join(ROOT, "app", "static", "img", "logo.ico")
elif sys.platform == "darwin":
    icon = os.environ.get("CANOPENER_ICNS") or None
else:
    icon = os.path.join(ROOT, "app", "static", "img", "logo-512.png")

a = Analysis(
    [os.path.join(ROOT, "desktop.py")],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CanOpener",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=icon,
    version=os.environ.get("CANOPENER_VERSION", "0.0.0"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="CanOpener",
)

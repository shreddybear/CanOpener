# License notices — Linux build (AppImage)

CanOpener itself is licensed under the MIT License (see the repository's
LICENSE file).

The Linux build bundles, in addition, the following components under the GNU
General Public License v3 (GPLv3):

- **Qt 6** (The Qt Company) — Qt for Python / PyQt6, including
  QtWebEngine (Chromium-based embedded browser), QtWebEngineWidgets,
  QtCore, QtGui and QtWidgets.
  Copyright (C) The Qt Company Ltd. and other contributors.
  License: GNU GPL v3 — full text at https://www.gnu.org/licenses/gpl-3.0.txt
  (the binary distribution also carries the required source-correspondence
  notice: source code and build information for these components are
  available from the upstream Qt project at https://www.qt.io, and building
  them from source makes this distribution compliant with GPLv3 §4 and §5).

- **Qt WebEngine runtime data** (pak files, locales, SwiftShader,
  QtWebEngineProcess) — Copyright (C) The Qt Company Ltd. and the
  Chromium project contributors; GPLv3 as above.

Everything else in the bundle (the Python standard library, duckdb, flask,
pandas, zstandard, pywebview, qtpy, and the CanOpener code) is licensed under
its own permissive license (MIT / BSD / Apache-2.0 family); no license
conflict arises from the combination, because the GPLv3 components are
distributed as separate works and the app talks to them only through
standard API calls.

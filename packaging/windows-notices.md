# License notices — Windows build

CanOpener itself is licensed under the MIT License (see the repository's
LICENSE file).

The Windows build also bundles these Microsoft components:

- **Visual C++ 2015-2022 runtime** — `VCRUNTIME140*.dll`, `MSVCP140*.dll`
  and the related DLLs in this folder, from the official Microsoft Visual
  C++ Redistributable for Visual Studio 2015-2022 (x64, MSVC 14.44).
  Copyright (C) Microsoft Corporation. All rights reserved. Redistribution
  is subject to the Microsoft Visual C++ Redistributable license terms,
  available with the official package at
  https://www.microsoft.com/en-us/download/details.aspx?id=48594
- **Microsoft Edge WebView2 Runtime** — `webview2-bootstrapper.exe` in this
  folder installs the runtime the app's window needs. Copyright (C)
  Microsoft Corporation. All rights reserved. The runtime downloads from
  Microsoft and is governed by the Microsoft Edge WebView2 runtime license
  terms, at https://learn.microsoft.com/en-us/microsoft-edge/webview2/

These are third-party Microsoft components, distributed as separate works and
used only through their standard interfaces; nothing in this folder is part
of the CanOpener code.

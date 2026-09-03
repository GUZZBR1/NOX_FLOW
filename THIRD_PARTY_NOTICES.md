# Third-party notices - NoxFlow 1.0.0rc1

This inventory describes components redistributed by the Windows x64 release
candidate. It is an engineering record, not legal advice. Full license texts
shipped with the package are available in `licenses/`.

## NoxFlow

NoxFlow itself is proprietary and is governed by the root `LICENSE` file. This
choice preserves the current internal, unpublished distribution intent and does
not apply an open-source license to the application.

## Qt for Python / PySide6

The build uses the community PyPI packages PySide6, PySide6-Essentials,
PySide6-Addons, and shiboken6 6.11.1. No Qt commercial entitlement is asserted.
Qt for Python is offered under LGPLv3/GPLv3 or a separate Qt commercial license.
This RC selects the LGPLv3 community option for the dynamically loaded Qt/PySide
libraries. The package includes `LGPL-3.0.txt` and `GPL-3.0.txt`.

The application directly uses QtCore, QtGui, and QtWidgets. The final build
manifest inventories the exact Qt DLLs and plugins collected by PyInstaller,
including the Windows platform plugin when present. Recipients may replace the
separately shipped Qt DLLs in the onedir installation; the installer must not
prevent inspection or replacement of those files.

Official licensing references:

- https://doc.qt.io/qtforpython-6/
- https://doc.qt.io/qtforpython-6/licenses.html
- https://www.qt.io/licensing/open-source-lgpl-obligations

Qt and the Qt logo are trademarks of The Qt Company Ltd. and/or its subsidiaries.

## Runtime components

| Component | Version | Role | License / shipped text |
|---|---:|---|---|
| CPython | 3.12.13 | Embedded Python runtime | PSF (`CPython-PSF.txt`) |
| PySide6 / Qt | 6.11.1 | GUI and Qt runtime | LGPLv3/GPLv3 community option (`LGPL-3.0.txt`, `GPL-3.0.txt`) |
| shiboken6 | 6.11.1 | PySide binding runtime | LGPLv3/GPLv3 community option |
| yt-dlp | 2026.07.04 | Frozen analysis/download helper | Unlicense (`yt-dlp-Unlicense.txt`) |
| SQLAlchemy | 2.0.51 | SQLite persistence | MIT (`SQLAlchemy-MIT.txt`) |
| Alembic | 1.18.5 | Database migrations | MIT (`Alembic-MIT.txt`) |
| Mako | 1.4.1 | Alembic dependency | MIT (`Mako-MIT.txt`) |
| MarkupSafe | 3.0.3 | Mako dependency | BSD-3-Clause (`MarkupSafe-BSD.txt`) |
| greenlet | 3.5.5 | SQLAlchemy dependency | MIT and PSF (`greenlet-MIT.txt`, `greenlet-PSF.txt`) |
| typing-extensions | 4.16.0 | Runtime compatibility dependency | PSF (`typing_extensions-PSF.txt`) |

SQLite is supplied through CPython's standard-library runtime.

## PyInstaller runtime

PyInstaller 6.22.2 is the pinned build tool. Its bootloader/runtime portions are
redistributed under GPLv2 with the PyInstaller bootloader exception; the full
text and exception are included as `PyInstaller-GPL2-exception.txt`. PyInstaller
itself is not presented as an application runtime dependency.

Inno Setup 6.7.3 produces the installer. The installer compiler is not bundled.

## External components not redistributed

FFmpeg and ffprobe remain external commands discovered through `PATH`. No FFmpeg
executable, DLL, codec, or license file is intentionally included. The license
of a user-provided FFmpeg build depends on that build's origin and configuration.

## Verification rule

`BUILD_MANIFEST.json` is the authoritative per-file inventory for the built RC.
Before distribution, compare that inventory with this notice and investigate any
new executable, DLL, plugin, Python package, or helper that is not covered here.

# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"
MIGRATIONS = SRC / "noxflow" / "adapters" / "database" / "migrations"

migration_data = []
for source in sorted(MIGRATIONS.rglob("*")):
    if source.is_file() and source.suffix in {".py", ".mako"}:
        relative_parent = source.parent.relative_to(SRC)
        migration_data.append((str(source), str(relative_parent)))

datas = migration_data
hiddenimports = ["alembic.context", "logging.config"]

a = Analysis(
    [str(ROOT / "release" / "noxflow_entry.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "mypy", "ruff"],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="NoxFlow",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=str(ROOT / "release" / "version_info.txt"),
    icon=str(ROOT / "release" / "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="NoxFlow",
)

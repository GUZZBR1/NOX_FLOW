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

a = Analysis(
    [str(ROOT / "release" / "runtime_probe.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=migration_data,
    hiddenimports=["alembic.context", "logging.config"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "mypy", "ruff", "yt_dlp"],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="NoxFlow.RuntimeProbe",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon="NONE",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="NoxFlow.RuntimeProbe",
)

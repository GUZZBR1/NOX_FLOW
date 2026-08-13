from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).parents[2] / "src" / "noxflow"

FORBIDDEN = {
    "domain": (
        "PySide6",
        "sqlalchemy",
        "alembic",
        "yt_dlp",
        "noxflow.adapters",
        "noxflow.presentation",
    ),
    "ports": (
        "PySide6",
        "sqlalchemy",
        "alembic",
        "yt_dlp",
        "noxflow.adapters",
        "noxflow.presentation",
    ),
    "application": (
        "PySide6",
        "sqlalchemy",
        "alembic",
        "yt_dlp",
        "noxflow.adapters",
        "noxflow.presentation",
    ),
    "presentation": ("sqlalchemy", "alembic", "yt_dlp", "noxflow.adapters"),
}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_layer_imports_point_inward() -> None:
    violations: list[str] = []
    for layer, prefixes in FORBIDDEN.items():
        for path in (ROOT / layer).rglob("*.py"):
            for imported in _imports(path):
                if imported.startswith(prefixes):
                    violations.append(f"{path.relative_to(ROOT)} -> {imported}")
    assert violations == []


def test_m3_listing_does_not_eagerly_depend_on_m4_transcript_discovery() -> None:
    listing_files = (
        ROOT / "application" / "source_analysis.py",
        ROOT / "presentation" / "source_analysis.py",
        ROOT / "presentation" / "source_table_model.py",
    )
    violations = {
        str(path.relative_to(ROOT)): sorted(
            imported
            for imported in _imports(path)
            if imported.startswith(
                (
                    "noxflow.application.transcripts",
                    "noxflow.adapters.media.ytdlp_transcript",
                )
            )
        )
        for path in listing_files
    }
    assert all(not imports for imports in violations.values()), violations

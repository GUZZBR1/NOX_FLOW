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
    "ai": (
        "PySide6",
        "sqlalchemy",
        "alembic",
        "yt_dlp",
        "noxflow.adapters",
        "noxflow.presentation",
        "noxflow.bootstrap",
    ),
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


def test_main_window_uses_only_public_panel_contracts() -> None:
    path = ROOT / "presentation" / "main_window.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    panel_names = {"video_analysis", "source_analysis", "media_panel", "transcript_panel"}
    violations: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or not node.attr.startswith("_"):
            continue
        owner = node.value
        if (
            isinstance(owner, ast.Attribute)
            and isinstance(owner.value, ast.Name)
            and owner.value.id == "self"
            and owner.attr in panel_names
        ):
            violations.append(f"{owner.attr}.{node.attr}")
    assert violations == []


def test_gui_has_no_direct_generation_entrypoints() -> None:
    presentation = ROOT / "presentation"
    forbidden = {
        "generate_video=",
        "generate_mp3=",
        "generate_batch=",
        "def start_generation(",
        "def start_individual(",
        "def start_batch(",
        "self.generate_button",
        "self.start_button",
        "self.batch_button",
    }
    violations: list[str] = []
    for path in (*presentation.rglob("*.py"), ROOT / "bootstrap" / "gui.py"):
        text = path.read_text(encoding="utf-8")
        for token in forbidden:
            if token in text:
                violations.append(f"{path.relative_to(ROOT)}: {token}")
    assert violations == []

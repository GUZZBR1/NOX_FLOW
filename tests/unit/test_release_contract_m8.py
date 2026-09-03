from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_baseline_manifest_identifies_mixed_dirty_baseline() -> None:
    manifest = json.loads((ROOT / "release" / "baseline-manifest.json").read_text("utf-8"))

    assert manifest["git"]["head"] == "57d2e7ca8f2281b636f8d547317e6229d04c7493"
    assert manifest["git"]["branch"] == "main"
    assert manifest["git"]["dirty"] is True
    assert manifest["application"]["version"] == "1.0.0rc1"
    assert manifest["build_environment"]["python"] == "3.12.13"
    assert manifest["build_environment"]["pyinstaller"] == "6.22.2"
    assert len(manifest["git"]["status_porcelain"]) > 50


def test_release_license_and_documentation_sources_are_complete() -> None:
    required = {
        ROOT / "LICENSE": 300,
        ROOT / "THIRD_PARTY_NOTICES.md": 2_000,
        ROOT / "release" / "README.txt": 300,
        ROOT / "release" / "VERSION.txt": 100,
        ROOT / "docs" / "guia_usuario_m8.md": 2_000,
        ROOT / "release" / "licenses" / "LGPL-3.0.txt": 7_000,
        ROOT / "release" / "licenses" / "GPL-3.0.txt": 30_000,
        ROOT / "release" / "licenses" / "CPython-PSF.txt": 20_000,
        ROOT / "release" / "licenses" / "PyInstaller-GPL2-exception.txt": 30_000,
    }

    for path, minimum_size in required.items():
        assert path.stat().st_size >= minimum_size, path


def test_distribution_probe_enforces_public_docs_qt_and_external_ffmpeg() -> None:
    probe = (ROOT / "scripts" / "probe_release.ps1").read_text("utf-8")

    for expected in (
        "README.txt",
        "THIRD_PARTY_NOTICES.md",
        "docs\\USER_GUIDE.md",
        "licenses\\LGPL-3.0.txt",
        "qwindows.dll",
        "ffmpeg.exe",
        "ffprobe.exe",
        'FfmpegPolicy = "external-PATH"',
    ):
        assert expected in probe


def test_installer_removes_only_managed_program_files_on_reinstall() -> None:
    installer = (ROOT / "release" / "NoxFlow.iss").read_text("utf-8")

    assert "[InstallDelete]" in installer
    assert 'Name: "{app}\\_internal"' in installer
    assert 'Name: "{app}\\tools"' in installer
    assert "{localappdata}\\Programs\\NoxFlow" in installer
    assert "\n[UninstallDelete]" not in installer


def test_build_contract_rejects_an_unknown_version_before_building() -> None:
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "scripts" / "build_release.ps1"),
            "-Version",
            "0.0.0-invalid",
            "-ValidateOnly",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )

    assert result.returncode != 0
    assert "BUILD ABORTADO" in result.stdout + result.stderr
    assert not (ROOT / "release-output" / "NoxFlow-0.0.0-invalid-windows-x64.zip").exists()

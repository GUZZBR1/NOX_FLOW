from __future__ import annotations

import argparse
import json
import types
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from noxflow.adapters.filesystem.export_manifest import ExportManifest
from noxflow.adapters.filesystem.local_export_writer import LocalFolderWriter
from noxflow.adapters.filesystem.windows_export_writer import PowerShellWriter, windows_unc
from noxflow.application.export import (
    ExportItem,
    LocalSong,
    clean_title,
    extract_video_id,
    plan_export,
    verify_report,
)
from noxflow.ports.media_storage import (
    MediaArtifactInspection,
    MediaArtifactKey,
    MediaArtifactRecord,
    MediaArtifactType,
    MediaIntegrityState,
)

VID_A = "AAAAAAAAAAA"
VID_B = "BBBBBBBBBBB"


# ---------- planning ----------


@pytest.mark.parametrize(
    ("file_name", "expected"),
    [
        (
            "Arueira _ Zambi _ Pare O Casamento (Ao Vivo) [_Kgskk8Ni8Q].mp3",
            "Arueira - Zambi - Pare O Casamento (Ao Vivo)",
        ),
        ("Pra Que_ [abJ5f4xEveM].mp3", "Pra Que"),
        ("Balanço  Zona   Sul [JQf0kHP9dsY].mp3", "Balanço Zona Sul"),
        ("Sem Id.mp3", "Sem Id"),
        ("Kevin MacLeod_ Sneaky Snitch [QrqjLoPbnyY].mp3", "Kevin MacLeod - Sneaky Snitch"),
    ],
)
def test_clean_title_removes_id_and_fixes_separators(file_name: str, expected: str) -> None:
    assert clean_title(file_name) == expected


def test_extract_video_id() -> None:
    assert extract_video_id("Maria [sWBi5EiqKRo].mp3") == "sWBi5EiqKRo"
    assert extract_video_id("Maria.mp3") is None


def _song(video_id: str, name: str, at: float, size: int = 100) -> LocalSong:
    return LocalSong(video_id, Path("/x") / name, size, at)


def test_plan_orders_by_download_time_and_skips_known_ids() -> None:
    songs = [
        _song(VID_B, "Segunda [BBBBBBBBBBB].mp3", at=20.0),
        _song(VID_A, "Primeira [AAAAAAAAAAA].mp3", at=10.0),
    ]
    plan = plan_export(songs, [], skip_ids={VID_B})
    assert [item.target_name for item in plan.items] == ["Primeira.mp3"]
    assert plan.skipped_ids == (VID_B,)


def test_plan_collision_is_case_insensitive_and_gets_next_free_number() -> None:
    songs = [
        _song(VID_A, "Acenda o farol [AAAAAAAAAAA].mp3", at=1.0),
        _song(VID_B, "Acenda o Farol [BBBBBBBBBBB].mp3", at=2.0),
    ]
    plan = plan_export(songs, ["Acenda o Farol (2).mp3", "Acenda o farol.mp3"])
    names = [item.target_name for item in plan.items]
    assert names == ["Acenda o farol (3).mp3", "Acenda o Farol (4).mp3"]
    assert plan.renamed == ("Acenda o farol (3).mp3", "Acenda o Farol (4).mp3")


def test_plan_never_plans_the_same_video_twice() -> None:
    songs = [
        _song(VID_A, "Mesma [AAAAAAAAAAA].mp3", at=1.0),
        _song(VID_A, "Mesma [AAAAAAAAAAA].mp3", at=2.0),
    ]
    assert len(plan_export(songs, []).items) == 1


def test_verify_counts_only_copies_with_matching_size() -> None:
    plan = plan_export([_song(VID_A, "Um [AAAAAAAAAAA].mp3", at=1.0, size=500)], [])
    good = verify_report(plan, {"Um.mp3": 500})
    bad = verify_report(plan, {"Um.mp3": 499})
    missing = verify_report(plan, {})
    assert good.copied == ("Um.mp3",) and not good.failed
    assert bad.failed == ("Um.mp3",) and not bad.copied
    assert missing.failed == ("Um.mp3",)


# ---------- manifest ----------


def test_manifest_records_per_destination_and_survives_reload(tmp_path: Path) -> None:
    manifest = ExportManifest(tmp_path / "data" / "export_manifest.json")
    assert manifest.exported_ids("I:\\Músicas Mario") == set()
    manifest.record("I:\\Músicas Mario", [(VID_A, "Um.mp3", 10)])
    manifest.record("/outra", [(VID_B, "Dois.mp3", 20)])
    reloaded = ExportManifest(tmp_path / "data" / "export_manifest.json")
    assert reloaded.exported_ids("I:\\Músicas Mario") == {VID_A}
    assert reloaded.exported_ids("/outra") == {VID_B}
    assert not (tmp_path / "data" / "export_manifest.json.tmp").exists()


def test_manifest_rejects_corrupt_content(tmp_path: Path) -> None:
    path = tmp_path / "export_manifest.json"
    path.write_text(json.dumps(["não", "é", "objeto"]), encoding="utf-8")
    with pytest.raises(ValueError):
        ExportManifest(path).exported_ids("x")


# ---------- writers ----------


def test_local_writer_copies_and_never_overwrites(tmp_path: Path) -> None:
    source = tmp_path / "src.mp3"
    source.write_bytes(b"abc")
    dest = tmp_path / "pen"
    dest.mkdir()
    (dest / "Existente.mp3").write_bytes(b"velho")
    writer = LocalFolderWriter(dest)
    item = ExportItem(VID_A, source, "Novo.mp3", 3)
    assert writer.copy([item]) == {"Novo.mp3": 3}
    assert (dest / "Novo.mp3").read_bytes() == b"abc"
    clash = ExportItem(VID_B, source, "Existente.mp3", 3)
    with pytest.raises(FileExistsError):
        writer.copy([clash])
    assert (dest / "Existente.mp3").read_bytes() == b"velho"
    assert writer.list_files() == {"Existente.mp3": 5, "Novo.mp3": 3}


def test_windows_unc_maps_wsl_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    assert (
        windows_unc(Path("/home/usuario/a b.mp3"))
        == "\\\\wsl.localhost\\Ubuntu\\home\\usuario\\a b.mp3"
    )


def test_powershell_copy_script_never_forces_overwrite_and_checks_size() -> None:
    writer = PowerShellWriter("I:\\Músicas Mario")
    script = writer._copy_script("\\\\wsl.localhost\\Ubuntu\\tmp\\copy.csv")
    assert "-Force" not in script
    assert "Test-Path -LiteralPath $target" in script
    assert "(Get-Item -LiteralPath $target).Length" in script
    assert "'I:\\Músicas Mario'" in script


def test_powershell_quotes_single_quotes_in_destination() -> None:
    writer = PowerShellWriter("I:\\Mario's")
    assert "'I:\\Mario''s'" in writer._copy_script("x.csv")


# ---------- export command (local folder, no PowerShell) ----------


def _runtime(results: Path, data: Path) -> Any:
    return types.SimpleNamespace(results_root=results, data_root=data)


def _export_args(dest: Path, *, dry_run: bool = False, include: bool = False) -> argparse.Namespace:
    return argparse.Namespace(dest=str(dest), dry_run=dry_run, include_exported=include)


def test_export_dry_run_then_copy_then_skip_on_rerun(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from noxflow.bootstrap.ai_cli import _run_export

    results = tmp_path / "NoxFlow" / "Canal" / "Audio"
    results.mkdir(parents=True)
    (results / "Uma [AAAAAAAAAAA].mp3").write_bytes(b"uma")
    (results / "Duas _ Tres [BBBBBBBBBBB].mp3").write_bytes(b"dois")
    data = tmp_path / "data"
    dest = tmp_path / "pendrive"
    runtime = _runtime(tmp_path / "NoxFlow", data)

    assert _run_export(_export_args(dest, dry_run=True), runtime) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] is True and dry["to_copy"] == 2
    assert not dest.exists()

    assert _run_export(_export_args(dest), runtime) == 0
    real = json.loads(capsys.readouterr().out)
    assert real["copied"] == 2 and real["failed"] == []
    assert sorted(p.name for p in dest.iterdir()) == ["Duas - Tres.mp3", "Uma.mp3"]
    assert ExportManifest(data / "export_manifest.json").exported_ids(str(dest)) == {VID_A, VID_B}

    assert _run_export(_export_args(dest, dry_run=True), runtime) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["to_copy"] == 0 and again["already_exported_skipped"] == 2


def test_batch_skip_exported_drops_known_videos(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from noxflow.bootstrap.ai_cli import _parser, _run_batch

    data = tmp_path / "data"
    ExportManifest(data / "export_manifest.json").record("PEN", [(VID_A, "Um.mp3", 1)])
    urls = tmp_path / "urls.txt"
    urls.write_text(
        f"https://www.youtube.com/watch?v={VID_A}\nhttps://www.youtube.com/watch?v={VID_B}\n",
        encoding="utf-8",
    )
    seen: list[str] = []

    def download(arguments: Any) -> dict[str, Any]:
        seen.append(arguments["url"])
        return {"status": "completed", "message": "ok"}

    from noxflow.ai.mcp import ToolSpec

    tools = {"download_song": ToolSpec("download_song", "x", {"type": "object"}, download)}
    args = _parser().parse_args(["batch", str(urls), "--retries", "0", "--skip-exported", "PEN"])
    assert _run_batch(args, tools, data) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["already_exported_skipped"] == 1
    assert seen == [f"https://www.youtube.com/watch?v={VID_B}"]


def test_result_sink_closes_its_file(tmp_path: Path) -> None:
    from noxflow.bootstrap.ai_cli import _ResultSink

    sink = _ResultSink(tmp_path / "r.jsonl")
    sink.write("https://x", {"status": "completed"})
    sink.close()
    sink.close()  # idempotent
    assert (
        json.loads((tmp_path / "r.jsonl").read_text(encoding="utf-8").strip())["status"]
        == "completed"
    )


# ---------- media: registry checked before yt-dlp is asked for formats ----------


class _Registry:
    def __init__(self, record: MediaArtifactRecord) -> None:
        self._record = record

    def find_media_artifact(self, key: MediaArtifactKey) -> MediaArtifactRecord:
        return self._record

    def register_media_artifact(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("duplicata não deve registrar nada")

    def update_media_artifact_state(self, *args: Any, **kwargs: Any) -> None:
        return None

    def mark_media_artifact_missing(self, key: MediaArtifactKey) -> None:
        return None

    def mark_media_artifact_invalid(self, key: MediaArtifactKey) -> None:
        return None


class _Downloader:
    def __init__(self) -> None:
        self.discoveries: list[str] = []

    def prepare(self) -> None:
        return None

    def cancel(self) -> None:
        return None

    def discover_formats(self, video_id: str) -> tuple[Any, ...]:
        self.discoveries.append(video_id)
        raise AssertionError("não deve consultar formatos para uma duplicata")


class _Storage:
    def inspect(
        self, relative_path: Path, *, expected_size: int, verifier: Any
    ) -> MediaArtifactInspection:
        return MediaArtifactInspection(MediaIntegrityState.DUPLICATE, relative_path, expected_size)

    def cleanup(self, staging: Any = None) -> None:
        return None


class _Processor:
    def reset(self) -> None:
        return None

    def cancel(self) -> None:
        return None

    def verify(self, path: Path, expectation: Any) -> Any:
        return types.SimpleNamespace(valid=True)


def test_duplicate_mp3_does_not_ask_yt_dlp_for_formats() -> None:
    from noxflow.application.media import MediaResultState, MediaService
    from noxflow.domain.media import MediaMetadata, MP3Bitrate, MP3Profile

    now = datetime.now(UTC)
    key_placeholder = MediaArtifactKey(
        video_external_id=VID_A,
        artifact_type=MediaArtifactType.AUDIO,
        profile_key="mp3:320",
        target_container="mp3",
        audio_codec="mp3",
        audio_bitrate_kbps=320,
    )
    record = MediaArtifactRecord(
        id="1",
        key=key_placeholder,
        status="completed",
        integrity="ok",
        relative_path="Canal/Audio/Um.mp3",
        size_bytes=10,
        error_code=None,
        created_at=now,
        updated_at=now,
    )
    downloader = _Downloader()
    service = MediaService(downloader, _Processor(), _Storage(), _Registry(record))  # type: ignore[arg-type]
    metadata = MediaMetadata(video_id=VID_A, title="Um", channel="Canal", duration_seconds=100)
    result = service.generate_mp3(metadata, MP3Profile(bitrate=MP3Bitrate.KBPS_320))
    assert result.state is MediaResultState.DUPLICATE
    assert downloader.discoveries == []


def test_batch_all_already_exported_is_a_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from noxflow.ai.mcp import ToolSpec
    from noxflow.bootstrap.ai_cli import _parser, _run_batch

    data = tmp_path / "data"
    ExportManifest(data / "export_manifest.json").record("PEN", [(VID_A, "Um.mp3", 1)])
    urls = tmp_path / "urls.txt"
    urls.write_text(f"https://www.youtube.com/watch?v={VID_A}\n", encoding="utf-8")
    tools = {"download_song": ToolSpec("download_song", "x", {"type": "object"}, lambda a: {})}
    args = _parser().parse_args(["batch", str(urls), "--skip-exported", "PEN"])
    assert _run_batch(args, tools, data) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0

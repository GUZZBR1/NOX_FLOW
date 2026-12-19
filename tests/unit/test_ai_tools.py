from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from noxflow.ai.mcp import ToolInputError, ToolSpec
from noxflow.ai.tools import build_tools
from noxflow.application.music import MusicService, SongDownloadResult, SongRequest, SongStatus
from noxflow.domain.errors import ValidationError
from noxflow.domain.music import RankedSong, SongCandidate

RESULTS = Path("/home/usuario/Downloads/NoxFlow")


class StubService:
    def __init__(self, result: SongDownloadResult | None = None) -> None:
        self.result = result
        self.searches: list[tuple[str, int]] = []
        self.requests: list[SongRequest] = []

    def search(self, query: str, *, limit: int = 5) -> tuple[RankedSong, ...]:
        self.searches.append((query, limit))
        candidate = SongCandidate(
            video_id="AAAAAAAAAAA",
            title="Queen - Bohemian Rhapsody (Official Video)",
            channel="Queen Official",
            duration_seconds=354.0,
            position=0,
        )
        return (RankedSong(candidate=candidate, score=88, reasons=("versão oficial",)),)

    def download(self, request: SongRequest) -> SongDownloadResult:
        self.requests.append(request)
        if self.result is not None:
            return self.result
        return SongDownloadResult(
            status=SongStatus.COMPLETED,
            message="Música baixada e verificada.",
            video_id="AAAAAAAAAAA",
            title="Queen - Bohemian Rhapsody",
            relative_path=Path("Queen Official/Audio/Queen - Bohemian Rhapsody [AAAAAAAAAAA].mp3"),
            bitrate_kbps=320,
            score=88,
            reasons=("versão oficial",),
        )


def _tools(service: StubService) -> dict[str, ToolSpec]:
    return {tool.name: tool for tool in build_tools(cast(MusicService, service), RESULTS)}


def test_tool_schemas_expose_only_the_contract_fields() -> None:
    tools = _tools(StubService())
    search_schema = tools["search_song"].input_schema
    download_schema = tools["download_song"].input_schema

    assert set(search_schema["properties"]) == {"query", "limit"}
    assert search_schema["required"] == ["query"]
    assert set(download_schema["properties"]) == {"query", "url", "bitrate", "attempts"}
    assert download_schema["properties"]["bitrate"]["enum"] == [128, 192, 256, 320]
    assert download_schema["additionalProperties"] is False
    assert tools["search_song"].annotations["readOnlyHint"] is True
    assert tools["download_song"].annotations["destructiveHint"] is False


def test_search_song_returns_ranked_payload() -> None:
    service = StubService()
    payload = _tools(service)["search_song"].handler({"query": "Queen Bohemian", "limit": 3})

    assert service.searches == [("Queen Bohemian", 3)]
    assert payload["count"] == 1
    first = cast(list[dict[str, Any]], payload["results"])[0]
    assert first["rank"] == 1
    assert first["url"] == "https://www.youtube.com/watch?v=AAAAAAAAAAA"
    assert first["reasons"] == ["versão oficial"]


def test_search_song_defaults_limit_and_rejects_bad_arguments() -> None:
    service = StubService()
    tools = _tools(service)
    tools["search_song"].handler({"query": "Tema"})
    assert service.searches == [("Tema", 5)]

    with pytest.raises(ToolInputError):
        tools["search_song"].handler({"query": "Tema", "extra": 1})
    with pytest.raises(ToolInputError):
        tools["search_song"].handler({"query": "Tema", "limit": 0})
    with pytest.raises(ToolInputError):
        tools["search_song"].handler({"query": "Tema", "limit": True})
    with pytest.raises(ToolInputError):
        tools["search_song"].handler({"query": 42})
    with pytest.raises(ToolInputError):
        tools["search_song"].handler({})


def test_download_song_returns_absolute_path_inside_results_root() -> None:
    payload = _tools(StubService())["download_song"].handler({"query": "Queen", "bitrate": 320})

    assert payload["status"] == "completed"
    assert payload["bitrate_kbps"] == 320
    assert payload["file_path"] is not None
    assert Path(payload["file_path"]).is_relative_to(RESULTS)
    assert payload["attempts"] == []


def test_download_song_passes_url_and_defaults_to_320_and_three_attempts() -> None:
    service = StubService()
    _tools(service)["download_song"].handler({"url": "https://www.youtube.com/watch?v=AAAAAAAAAAA"})

    request = service.requests[0]
    assert request.url == "https://www.youtube.com/watch?v=AAAAAAAAAAA"
    assert request.query is None
    assert request.bitrate.value == 320
    assert request.attempts == 3


def test_download_song_without_file_has_null_path() -> None:
    service = StubService(
        SongDownloadResult(status=SongStatus.FAILED, message="Nenhum resultado encontrado."),
    )
    payload = _tools(service)["download_song"].handler({"query": "inexistente"})
    assert payload["file_path"] is None
    assert payload["status"] == "failed"


@pytest.mark.parametrize(
    "arguments",
    [
        {"query": "Tema", "bitrate": 999},
        {"query": "Tema", "bitrate": "320"},
        {"query": "Tema", "bitrate": True},
        {"query": "Tema", "attempts": 0},
        {"query": "Tema", "attempts": 6},
        {"query": "Tema", "surprise": "x"},
        {"query": 5},
        {"query": "x" * 201},
    ],
)
def test_download_song_rejects_invalid_arguments_before_working(
    arguments: dict[str, Any],
) -> None:
    service = StubService()
    with pytest.raises(ToolInputError):
        _tools(service)["download_song"].handler(arguments)
    assert service.requests == []


def test_download_song_requires_exactly_one_identifier() -> None:
    service = StubService()
    with pytest.raises(ValidationError):
        _tools(service)["download_song"].handler({})
    with pytest.raises(ValidationError):
        _tools(service)["download_song"].handler(
            {"query": "Tema", "url": "https://www.youtube.com/watch?v=AAAAAAAAAAA"},
        )

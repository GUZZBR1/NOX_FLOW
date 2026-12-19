from __future__ import annotations

from pathlib import Path

import pytest

from noxflow.adapters.filesystem.paths import FixedPathProvider
from noxflow.adapters.media.ytdlp_music_search import YtDlpMusicSearch
from noxflow.application.music import SongRequest, SongStatus
from noxflow.bootstrap.music_ai import build_music_runtime

# Creative Commons (CC BY 4.0) track used so network tests never fetch commercial music.
CC_QUERY = "Kevin MacLeod Sneaky Snitch"


@pytest.mark.network
def test_real_search_returns_well_formed_candidates() -> None:
    candidates = YtDlpMusicSearch().search(CC_QUERY, limit=3)

    assert candidates
    assert all(len(candidate.video_id) == 11 for candidate in candidates)
    assert [candidate.position for candidate in candidates] == sorted(
        candidate.position for candidate in candidates
    )


@pytest.mark.network
def test_real_song_download_publishes_verified_mp3_under_results(tmp_path: Path) -> None:
    runtime = build_music_runtime(FixedPathProvider(tmp_path))
    try:
        result = runtime.service.download(SongRequest(query=CC_QUERY))
    finally:
        runtime.close()

    assert result.status in {SongStatus.COMPLETED, SongStatus.DUPLICATE}, result.message
    assert result.relative_path is not None
    final = runtime.results_root / result.relative_path
    assert final.suffix == ".mp3"
    assert final.is_file()
    assert final.resolve().is_relative_to(runtime.results_root.resolve())

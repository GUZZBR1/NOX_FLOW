from __future__ import annotations

import pytest

from noxflow.domain.errors import ValidationError
from noxflow.domain.music import (
    MAX_QUERY_CHARS,
    SongCandidate,
    normalize_query,
    rank_song_candidates,
)

VIDEO_A = "AAAAAAAAAAA"
VIDEO_B = "BBBBBBBBBBB"
VIDEO_C = "CCCCCCCCCCC"


def _candidate(
    video_id: str,
    title: str,
    *,
    channel: str | None = "Canal",
    duration: float | None = 200.0,
    position: int = 0,
) -> SongCandidate:
    return SongCandidate(
        video_id=video_id,
        title=title,
        channel=channel,
        duration_seconds=duration,
        position=position,
    )


def test_normalize_query_collapses_whitespace_and_rejects_empty_or_control_input() -> None:
    assert normalize_query("  Queen   Bohemian Rhapsody ") == "Queen Bohemian Rhapsody"
    with pytest.raises(ValidationError):
        normalize_query("   ")
    with pytest.raises(ValidationError):
        normalize_query("Queen\nBohemian")
    with pytest.raises(ValidationError):
        normalize_query("x" * (MAX_QUERY_CHARS + 1))


def test_candidate_rejects_malformed_video_id_and_negative_duration() -> None:
    with pytest.raises(ValidationError):
        _candidate("curto", "Título")
    with pytest.raises(ValidationError):
        _candidate(VIDEO_A, "Título", duration=-1)
    with pytest.raises(ValidationError):
        _candidate(VIDEO_A, "   ")
    assert _candidate(VIDEO_A, "T").watch_url == "https://www.youtube.com/watch?v=AAAAAAAAAAA"


def test_official_artist_upload_outranks_live_and_karaoke_versions() -> None:
    ranked = rank_song_candidates(
        "Queen Bohemian Rhapsody",
        (
            _candidate(
                VIDEO_A,
                "Queen - Bohemian Rhapsody (Live Aid 1985)",
                channel="Live Aid and Queen Official",
                duration=165,
                position=0,
            ),
            _candidate(
                VIDEO_B,
                "Queen \u2013 Bohemian Rhapsody (Official Video Remastered)",
                channel="Queen Official",
                duration=360,
                position=1,
            ),
            _candidate(
                VIDEO_C,
                "Bohemian Rhapsody (Karaoke Version)",
                channel="Sing Karaoke",
                duration=340,
                position=2,
            ),
        ),
    )
    assert [item.candidate.video_id for item in ranked] == [VIDEO_B, VIDEO_A, VIDEO_C]
    assert "penalidade: versão ao vivo" in ranked[1].reasons
    assert "versão oficial" in ranked[0].reasons
    assert "canal relacionado à busca" in ranked[0].reasons


def test_requested_qualifier_is_not_penalized() -> None:
    plain = _candidate(VIDEO_A, "Ao vivo em Lisboa", channel="Banda", position=0)
    asked = rank_song_candidates("Banda ao vivo em Lisboa", (plain,))[0]
    unasked = rank_song_candidates("Banda", (plain,))[0]
    assert "penalidade: versão ao vivo" not in asked.reasons
    assert "penalidade: versão ao vivo" in unasked.reasons
    assert asked.score > unasked.score


def test_topic_channel_gets_artist_bonus() -> None:
    topic = _candidate(
        VIDEO_A,
        "Song Name",
        channel="Artist - Topic",
        duration=210,
        position=3,
    )
    plain = _candidate(VIDEO_B, "Song Name", channel="Random", duration=210, position=0)
    ranked = rank_song_candidates("Song Name", (plain, topic))
    assert ranked[0].candidate.video_id == VIDEO_A
    assert "canal de artista (Topic)" in ranked[0].reasons


@pytest.mark.parametrize(
    ("duration", "expected_fragment"),
    [
        (None, "duração desconhecida"),
        (30, "muito curta"),
        (200, "duração típica"),
        (1200, "longa para uma música"),
        (7200, "mix ou gravação muito longa"),
    ],
)
def test_duration_bands_explain_their_score(duration: float | None, expected_fragment: str) -> None:
    ranked = rank_song_candidates(
        "Tema",
        (_candidate(VIDEO_A, "Tema", channel="X", duration=duration),),
    )[0]
    assert any(expected_fragment in reason for reason in ranked.reasons)


def test_ties_break_by_search_position_then_video_id() -> None:
    first = _candidate(VIDEO_B, "Tema", channel="X", duration=200, position=0)
    second = _candidate(VIDEO_A, "Tema", channel="X", duration=200, position=1)
    ranked = rank_song_candidates("Tema", (second, first))
    assert [item.candidate.video_id for item in ranked] == [VIDEO_B, VIDEO_A]


def test_accents_and_case_are_ignored_when_matching_terms() -> None:
    ranked = rank_song_candidates(
        "cancao do mar",
        (_candidate(VIDEO_A, "CANÇÃO DO MAR", channel="Artista", duration=200),),
    )[0]
    # "do" is a stopword, so only "cancao" and "mar" count as terms.
    assert "2 de 2 termos da busca encontrados" in ranked.reasons


def test_all_stopword_query_still_matches_terms() -> None:
    ranked = rank_song_candidates(
        "the of",
        (_candidate(VIDEO_A, "The Of", channel="X", duration=200),),
    )[0]
    assert "2 de 2 termos da busca encontrados" in ranked.reasons

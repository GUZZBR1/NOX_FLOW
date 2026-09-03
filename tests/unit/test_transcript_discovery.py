from __future__ import annotations

import pytest

from noxflow.domain.transcript import (
    TrackType,
    TranscriptError,
    TranscriptErrorCode,
    choose_default_track,
    choose_preferred_track,
    choose_track,
    discover_subtitle_tracks,
)

VIDEO_ID = "dQw4w9WgXcQ"


def _payload() -> dict[str, object]:
    return {
        "subtitles": {
            "pt-BR": [
                {"ext": "srt", "url": "https://srt", "name": "Português (Brasil)"},
                {"ext": "vtt", "url": "https://vtt", "name": "Português (Brasil)"},
            ],
            "en": [{"ext": "vtt", "url": "https://en", "name": "English"}],
            "live_chat": [{"ext": "json", "url": "https://chat"}],
        },
        "automatic_captions": {
            "pt-BR": [{"ext": "vtt", "url": "https://auto", "name": "Português"}],
            "ja": [{"ext": "vtt", "url": "https://ja", "name": "日本語"}],
        },
    }


def test_discovery_distinguishes_kinds_ignores_chat_and_is_deterministic() -> None:
    tracks = discover_subtitle_tracks(VIDEO_ID, _payload())
    assert [(track.language_code, track.track_type) for track in tracks] == [
        ("en", TrackType.MANUAL),
        ("ja", TrackType.AUTOMATIC),
        ("pt-BR", TrackType.MANUAL),
        ("pt-BR", TrackType.AUTOMATIC),
    ]
    assert "live_chat" not in {track.language_code for track in tracks}
    assert tracks[2].source_format == "vtt"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"subtitles": None, "automatic_captions": "bad"},
        {"subtitles": {"pt": None, "bad code": [{"ext": "vtt", "url": "x"}]}},
        {"subtitles": {"pt": [{"ext": "vtt"}, {"url": "https://x"}, 1]}},
    ],
)
def test_discovery_ignores_malformed_external_shapes(payload: dict[str, object]) -> None:
    assert discover_subtitle_tracks(VIDEO_ID, payload) == ()


def test_default_policy_prefers_portuguese_then_variant_and_manual() -> None:
    tracks = discover_subtitle_tracks(VIDEO_ID, _payload())
    chosen = choose_default_track(reversed(tracks))
    assert chosen is not None
    assert chosen.language_code == "pt-BR"
    assert chosen.track_type is TrackType.MANUAL


def test_portuguese_automatic_beats_manual_other_language() -> None:
    payload = {
        "subtitles": {"en": [{"ext": "vtt", "url": "https://en"}]},
        "automatic_captions": {"pt-BR": [{"ext": "vtt", "url": "https://pt"}]},
    }
    chosen = choose_default_track(discover_subtitle_tracks(VIDEO_ID, payload))
    assert chosen is not None
    assert (chosen.language_code, chosen.track_type) == ("pt-BR", TrackType.AUTOMATIC)


def test_no_portuguese_means_no_silent_choice() -> None:
    tracks = discover_subtitle_tracks(
        VIDEO_ID,
        {"subtitles": {"en": [{"ext": "vtt", "url": "x"}], "es": [{"ext": "vtt", "url": "y"}]}},
    )
    assert choose_default_track(tracks) is None


def test_explicit_automatic_choice_is_preserved() -> None:
    tracks = discover_subtitle_tracks(VIDEO_ID, _payload())
    automatic = next(
        track
        for track in tracks
        if track.track_type is TrackType.AUTOMATIC and track.language_code == "pt-BR"
    )
    assert choose_track(tracks, stable_key=automatic.stable_key) is automatic
    assert choose_track(tracks, language_code="pt_br", track_type=TrackType.AUTOMATIC) is automatic


def test_generic_portuguese_preference_uses_real_variant_and_prefers_brazil() -> None:
    tracks = discover_subtitle_tracks(
        VIDEO_ID,
        {
            "subtitles": {
                "pt": [{"ext": "vtt", "url": "https://pt", "name": "Português"}],
                "pt-PT": [{"ext": "vtt", "url": "https://pt-pt", "name": "Português"}],
                "pt-BR": [
                    {
                        "ext": "vtt",
                        "url": "https://pt-br",
                        "name": "Portuguese (Brazil)",
                    }
                ],
            }
        },
    )

    chosen = choose_preferred_track(
        tracks,
        language_code="pt",
        preferred_track_type=TrackType.MANUAL,
        allow_same_language_type_fallback=True,
    )

    assert (chosen.language_code, chosen.language_name) == ("pt-BR", "Portuguese (Brazil)")


def test_regional_portuguese_preference_can_fall_back_to_generic_pt() -> None:
    tracks = discover_subtitle_tracks(
        VIDEO_ID,
        {"automatic_captions": {"pt": [{"ext": "vtt", "url": "https://pt"}]}},
    )

    chosen = choose_preferred_track(
        tracks,
        language_code="pt-BR",
        preferred_track_type=TrackType.MANUAL,
        allow_same_language_type_fallback=True,
    )

    assert chosen.language_code == "pt"
    assert chosen.track_type is TrackType.AUTOMATIC


@pytest.mark.parametrize("language", ["en", "en-US", "es"])
def test_non_portuguese_preference_remains_exact(language: str) -> None:
    tracks = discover_subtitle_tracks(
        VIDEO_ID,
        {
            "subtitles": {
                "en": [{"ext": "vtt", "url": "https://en"}],
                "en-US": [{"ext": "vtt", "url": "https://en-us"}],
                "es": [{"ext": "vtt", "url": "https://es"}],
            }
        },
    )

    chosen = choose_preferred_track(
        tracks,
        language_code=language,
        preferred_track_type=TrackType.MANUAL,
        allow_same_language_type_fallback=False,
    )

    assert chosen.language_code == language


def test_explicit_choice_does_not_gain_portuguese_variant_fallback() -> None:
    tracks = discover_subtitle_tracks(VIDEO_ID, _payload())

    with pytest.raises(TranscriptError) as unavailable:
        choose_track(tracks, language_code="pt", track_type=TrackType.MANUAL)

    assert unavailable.value.code is TranscriptErrorCode.LANGUAGE_UNAVAILABLE


def test_explicit_choice_never_falls_back() -> None:
    tracks = discover_subtitle_tracks(VIDEO_ID, _payload())
    with pytest.raises(TranscriptError) as unavailable:
        choose_track(tracks, language_code="es")
    assert unavailable.value.code is TranscriptErrorCode.LANGUAGE_UNAVAILABLE
    with pytest.raises(TranscriptError) as wrong_type:
        choose_track(
            [track for track in tracks if track.track_type is TrackType.AUTOMATIC],
            language_code="ja",
            track_type=TrackType.MANUAL,
        )
    assert wrong_type.value.code is TranscriptErrorCode.TRACK_UNAVAILABLE


def test_empty_discovery_has_typed_no_subtitles_error() -> None:
    with pytest.raises(TranscriptError) as captured:
        choose_track([], language_code="pt")
    assert captured.value.code is TranscriptErrorCode.NO_SUBTITLES

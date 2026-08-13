from noxflow_probe.models import SubtitleKind
from noxflow_probe.subtitle_probe import list_subtitles


def test_distinguishes_manual_automatic_and_ignores_live_chat() -> None:
    tracks = list_subtitles(
        {
            "subtitles": {"pt-BR": [{"ext": "vtt"}], "live_chat": [{"ext": "json"}]},
            "automatic_captions": {"en": [{"ext": "vtt"}, {"ext": "srv3"}]},
        }
    )
    assert [(track.language, track.kind) for track in tracks] == [
        ("pt-BR", SubtitleKind.MANUAL),
        ("en", SubtitleKind.AUTOMATIC),
    ]

from noxflow_probe.metadata_probe import list_formats, summarize_info


def test_summarizes_relevant_metadata_and_size_estimate() -> None:
    info = {
        "id": "abc",
        "title": "Título",
        "channel": "Canal",
        "channel_id": "UC1",
        "duration": 12.5,
        "upload_date": "20260102",
        "thumbnail": "https://example.invalid/t.jpg",
        "webpage_url": "https://youtube.com/watch?v=abc",
        "live_status": "not_live",
        "license": "Creative Commons Attribution license",
        "formats": [{"filesize": 100}, {"filesize_approx": 250}],
        "subtitles": {"pt-BR": []},
        "automatic_captions": {"en": []},
    }
    result = summarize_info(info)
    assert result["id"] == "abc"
    assert result["estimated_size_bytes"] == 250
    assert result["manual_subtitle_languages"] == ["pt-BR"]
    assert result["automatic_subtitle_languages"] == ["en"]
    assert result["license"] == "Creative Commons Attribution license"


def test_lists_format_selection_fields() -> None:
    result = list_formats(
        {
            "formats": [
                {
                    "format_id": "137",
                    "height": 1080,
                    "fps": 30,
                    "vcodec": "avc1",
                    "acodec": "none",
                    "dynamic_range": "SDR",
                }
            ]
        }
    )
    assert result[0]["height"] == 1080
    assert result[0]["video_codec"] == "avc1"
    assert result[0]["hdr"] == "SDR"

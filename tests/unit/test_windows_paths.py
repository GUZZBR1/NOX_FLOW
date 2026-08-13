from pathlib import Path

from noxflow_probe.windows_paths import sanitize_filename, unique_filename


def test_replaces_windows_invalid_characters_but_preserves_unicode() -> None:
    assert sanitize_filename('Olá 😀 <teste>: "x"', extension="mp4") == "Olá 😀 _teste__ _x_.mp4"


def test_handles_empty_trailing_and_reserved_names() -> None:
    assert sanitize_filename(" ... ", extension=".mp3") == "sem-titulo.mp3"
    assert sanitize_filename("CON", extension="txt") == "_CON.txt"
    assert sanitize_filename("lpt1.log", extension="txt") == "_lpt1.log.txt"


def test_truncates_with_stable_id_and_preserves_extension() -> None:
    result = sanitize_filename(
        "a" * 300, extension=".mp4", media_id="youtube-ABC123", max_length=40
    )
    assert len(result) <= 40
    assert result.endswith("-ube-ABC123.mp4")


def test_counts_emoji_as_two_utf16_units_for_windows_limit() -> None:
    result = sanitize_filename("😀" * 200, extension=".mp4", media_id="emoji", max_length=40)
    assert len(result.encode("utf-16-le")) // 2 <= 40
    assert "😀" in result


def test_resolves_collisions_deterministically(tmp_path: Path) -> None:
    (tmp_path / "titulo.mp4").touch()
    assert unique_filename(tmp_path, "titulo.mp4", media_id="ABC") == "titulo-ABC.mp4"
    (tmp_path / "titulo-ABC.mp4").touch()
    assert unique_filename(tmp_path, "titulo.mp4", media_id="ABC") == "titulo-ABC-2.mp4"

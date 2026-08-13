from noxflow_probe.errors import map_error


def test_maps_known_errors_without_exposing_detail_in_message() -> None:
    result = map_error(RuntimeError("Video unavailable: internal extractor detail"))
    assert result.code == "unavailable"
    assert "internal" not in result.message
    assert result.technical_detail is not None


def test_maps_timeout_and_network() -> None:
    assert map_error(TimeoutError("timed out")).code == "timeout"
    assert map_error(OSError("name resolution failed")).code == "network"


def test_maps_missing_subtitle() -> None:
    result = map_error(RuntimeError("a legenda solicitada nao foi produzida"))
    assert result.code == "subtitle_unavailable"
    assert result.message == "O video nao possui a legenda solicitada."

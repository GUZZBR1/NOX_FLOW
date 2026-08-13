import io
import json
import sys

import pytest

from noxflow_probe import cli


def test_normal_error_is_structured_without_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(args: object) -> tuple[object, int]:
        raise Exception("secret technical extractor detail")

    monkeypatch.setattr(cli, "_execute", fail)
    assert cli.main(["diagnose"]) == 2
    output = capsys.readouterr()
    payload = json.loads(output.out)
    assert payload["error"]["code"] == "unexpected"
    assert "secret" not in output.out
    assert "Traceback" not in output.err


@pytest.mark.parametrize(
    ("error", "expected_code"),
    [
        (TimeoutError("timed out"), "timeout"),
        (OSError("name resolution failed"), "network"),
    ],
)
def test_deterministic_network_failures_are_mapped(
    error: Exception,
    expected_code: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail(args: object) -> tuple[object, int]:
        raise error

    monkeypatch.setattr(cli, "_execute", fail)
    assert cli.main(["diagnose"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["code"] == expected_code


def test_json_output_reconfigures_windows_style_stream_to_utf8(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buffer = io.BytesIO()
    stream = io.TextIOWrapper(buffer, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    cli._print({"title": "filme 🎬"})
    stream.flush()
    assert "filme 🎬" in buffer.getvalue().decode("utf-8")

from __future__ import annotations

import io
import json
from collections.abc import Mapping
from typing import Any

import pytest

from noxflow.ai.mcp import (
    PROTOCOL_VERSION,
    McpServer,
    ToolInputError,
    ToolSpec,
)
from noxflow.domain.errors import ValidationError


def _echo(arguments: Mapping[str, Any]) -> Mapping[str, Any]:
    return {"echo": arguments.get("text")}


def _rejects(arguments: Mapping[str, Any]) -> Mapping[str, Any]:
    raise ToolInputError("argumento ruim")


def _domain_error(arguments: Mapping[str, Any]) -> Mapping[str, Any]:
    raise ValidationError("Informe o nome da música.")


def _crashes(arguments: Mapping[str, Any]) -> Mapping[str, Any]:
    raise RuntimeError("caminho interno /home/secreto/detalhe")


def _server() -> McpServer:
    tools = (
        ToolSpec(
            name="echo",
            description="Devolve o texto.",
            input_schema={"type": "object", "properties": {"text": {"type": "string"}}},
            handler=_echo,
            annotations={"readOnlyHint": True},
        ),
        ToolSpec("rejects", "x", {"type": "object"}, _rejects),
        ToolSpec("domain", "x", {"type": "object"}, _domain_error),
        ToolSpec("crashes", "x", {"type": "object"}, _crashes),
    )
    return McpServer(tools, name="noxflow", version="9.9.9", instructions="instruções")


def _request(method: str, request_id: int | None = 1, **params: Any) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        message["id"] = request_id
    if params:
        message["params"] = params
    return message


def test_initialize_negotiates_supported_version_and_declares_tools() -> None:
    response = _server().handle(
        _request("initialize", protocolVersion="2025-03-26", capabilities={}),
    )
    assert response is not None
    result = response["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"] == {"name": "noxflow", "version": "9.9.9"}
    assert result["instructions"] == "instruções"


def test_initialize_answers_with_latest_version_for_unknown_client_version() -> None:
    response = _server().handle(_request("initialize", protocolVersion="1999-01-01"))
    assert response is not None
    assert response["result"]["protocolVersion"] == PROTOCOL_VERSION


def test_notifications_and_client_responses_get_no_answer() -> None:
    server = _server()
    assert server.handle(_request("notifications/initialized", request_id=None)) is None
    assert server.handle({"jsonrpc": "2.0", "id": 7, "result": {}}) is None
    assert server.handle(_request("notifications/cancelled", request_id=None)) is None


def test_ping_and_tools_list_describe_every_tool() -> None:
    server = _server()
    assert server.handle(_request("ping"))["result"] == {}  # type: ignore[index]
    listed = server.handle(_request("tools/list"))
    assert listed is not None
    tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
    assert set(tools) == {"echo", "rejects", "domain", "crashes"}
    assert tools["echo"]["annotations"] == {"readOnlyHint": True}
    assert "annotations" not in tools["rejects"]


def test_tool_call_returns_json_text_content() -> None:
    response = _server().handle(
        _request("tools/call", name="echo", arguments={"text": "olá"}),
    )
    assert response is not None
    result = response["result"]
    assert result["isError"] is False
    assert json.loads(result["content"][0]["text"]) == {"echo": "olá"}


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        ("rejects", "argumento ruim"),
        ("domain", "Informe o nome da música."),
    ],
)
def test_expected_tool_errors_are_reported_as_tool_results(tool: str, expected: str) -> None:
    response = _server().handle(_request("tools/call", name=tool, arguments={}))
    assert response is not None
    assert response["result"]["isError"] is True
    assert response["result"]["content"][0]["text"] == expected


def test_unexpected_tool_failure_is_generic_and_does_not_leak_details() -> None:
    response = _server().handle(_request("tools/call", name="crashes", arguments={}))
    assert response is not None
    text = response["result"]["content"][0]["text"]
    assert response["result"]["isError"] is True
    assert "secreto" not in text
    assert "Falha interna" in text


def test_protocol_level_errors_use_json_rpc_codes() -> None:
    server = _server()
    unknown_tool = server.handle(_request("tools/call", name="nao-existe", arguments={}))
    assert unknown_tool is not None
    assert unknown_tool["error"]["code"] == -32602

    unknown_method = server.handle(_request("resources/list"))
    assert unknown_method is not None
    assert unknown_method["error"]["code"] == -32601

    invalid = server.handle(["não", "é", "objeto"])
    assert invalid is not None
    assert invalid["error"]["code"] == -32600
    assert invalid["id"] is None

    bad_params = server.handle(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": "x"},
    )
    assert bad_params is not None
    assert bad_params["error"]["code"] == -32602


def test_tool_call_with_non_object_arguments_is_a_tool_error() -> None:
    response = _server().handle(_request("tools/call", name="echo", arguments=["x"]))
    assert response is not None
    assert response["result"]["isError"] is True


def test_serve_answers_every_request_and_survives_bad_lines() -> None:
    lines = "\n".join(
        [
            json.dumps(_request("initialize", protocolVersion=PROTOCOL_VERSION)),
            json.dumps(_request("notifications/initialized", request_id=None)),
            "",
            "isto não é json",
            json.dumps(_request("tools/call", request_id=2, name="echo", arguments={"text": "a"})),
            json.dumps(_request("tools/list", request_id=3)),
            json.dumps(_request("tools/call", request_id=4, name="rejects", arguments={})),
        ]
    )
    output = io.StringIO()
    _server().serve(lines.splitlines(keepends=True), output, workers=2)

    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    by_id = {response["id"]: response for response in responses}
    assert None in by_id and by_id[None]["error"]["code"] == -32700
    assert by_id[1]["result"]["serverInfo"]["name"] == "noxflow"
    assert by_id[2]["result"]["isError"] is False
    assert by_id[3]["result"]["tools"]
    assert by_id[4]["result"]["isError"] is True
    assert len(responses) == 5


def test_serve_writes_only_json_lines_to_the_protocol_stream() -> None:
    output = io.StringIO()
    _server().serve(
        [json.dumps(_request("ping", request_id=index)) + "\n" for index in range(5)],
        output,
    )
    lines = output.getvalue().splitlines()
    assert len(lines) == 5
    assert all(json.loads(line)["result"] == {} for line in lines)


def test_duplicate_tool_names_are_rejected() -> None:
    tool = ToolSpec("same", "x", {"type": "object"}, _echo)
    with pytest.raises(ValueError):
        McpServer((tool, tool), name="noxflow", version="1", instructions="")

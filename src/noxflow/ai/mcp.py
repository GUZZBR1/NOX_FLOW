"""Servidor MCP mínimo por stdio: JSON-RPC 2.0, uma mensagem por linha, sem dependências externas.

Stdout é o canal do protocolo. Nada além de mensagens JSON-RPC pode ser escrito nele; logs vão
para o arquivo configurado pelo bootstrap.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from typing import Any, NoReturn, TextIO

from noxflow.domain.errors import NoxFlowError

PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

_LOGGER = logging.getLogger(__name__)

_PARSE_ERROR = -32700
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602


class ToolInputError(ValueError):
    """Argument rejected before the tool does any work; the model sees it as a tool error."""


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    input_schema: Mapping[str, Any]
    handler: Callable[[Mapping[str, Any]], Mapping[str, Any]]
    annotations: Mapping[str, Any] = field(default_factory=dict)

    def describe(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "inputSchema": dict(self.input_schema),
        }
        if self.annotations:
            payload["annotations"] = dict(self.annotations)
        return payload


class McpServer:
    def __init__(
        self,
        tools: Iterable[ToolSpec],
        *,
        name: str,
        version: str,
        instructions: str,
    ) -> None:
        self._tools: dict[str, ToolSpec] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"ferramenta duplicada: {tool.name}")
            self._tools[tool.name] = tool
        self._name = name
        self._version = version
        self._instructions = instructions

    def handle(self, message: object) -> dict[str, Any] | None:
        """Answer one decoded JSON-RPC message; return ``None`` when no response is due."""

        if not isinstance(message, dict):
            return _error(None, _INVALID_REQUEST, "Requisição inválida.")
        method = message.get("method")
        if method is None:
            # Responses from the client to server-initiated requests are not used here.
            return None
        request_id = message.get("id")
        if not isinstance(method, str):
            return (
                _error(request_id, _INVALID_REQUEST, "Método inválido.")
                if "id" in message
                else None
            )
        if "id" not in message:
            # Notifications such as notifications/initialized need no answer.
            return None
        params = message.get("params") or {}
        if not isinstance(params, dict):
            return _error(request_id, _INVALID_PARAMS, "params deve ser um objeto.")
        if method == "initialize":
            return _ok(request_id, self._initialize(params))
        if method == "ping":
            return _ok(request_id, {})
        if method == "tools/list":
            return _ok(request_id, {"tools": [tool.describe() for tool in self._tools.values()]})
        if method == "tools/call":
            return self._call(request_id, params)
        return _error(request_id, _METHOD_NOT_FOUND, f"Método não suportado: {method}")

    def serve(self, lines: Iterable[str], output: TextIO, *, workers: int = 2) -> None:
        """Read requests until EOF. Tool calls run on a small pool so a long download never
        blocks a search; responses may therefore arrive out of order, as JSON-RPC allows."""

        write_lock = threading.Lock()

        def send(response: dict[str, Any] | None) -> None:
            if response is None:
                return
            text = json.dumps(response, ensure_ascii=False, separators=(",", ":"), default=str)
            with write_lock:
                output.write(text + "\n")
                output.flush()

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="noxflow-ai") as pool:
            for raw in lines:
                line = raw.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line, parse_constant=_reject_constant)
                except (json.JSONDecodeError, ValueError):
                    send(_error(None, _PARSE_ERROR, "JSON inválido."))
                    continue
                if _is_tool_call(message):
                    pool.submit(partial(_respond, self, message, send))
                else:
                    send(self.handle(message))

    def _initialize(self, params: Mapping[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        version = (
            requested
            if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
            else PROTOCOL_VERSION
        )
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": self._name, "version": self._version},
            "instructions": self._instructions,
        }

    def _call(self, request_id: object, params: Mapping[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or name not in self._tools:
            return _error(request_id, _INVALID_PARAMS, f"Ferramenta desconhecida: {name}")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _ok(request_id, _tool_error("Os argumentos devem ser um objeto."))
        tool = self._tools[name]
        try:
            payload = tool.handler(arguments)
        except ToolInputError as error:
            return _ok(request_id, _tool_error(str(error)))
        except NoxFlowError as error:
            message = getattr(error, "user_message", None) or str(error)
            return _ok(request_id, _tool_error(message))
        except Exception:
            _LOGGER.exception("Falha inesperada na ferramenta %s", name)
            return _ok(
                request_id,
                _tool_error("Falha interna ao executar a ferramenta. Consulte os logs do NoxFlow."),
            )
        text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
        return _ok(request_id, {"content": [{"type": "text", "text": text}], "isError": False})


def _respond(
    server: McpServer,
    message: Mapping[str, Any],
    send: Callable[[dict[str, Any] | None], None],
) -> None:
    try:
        send(server.handle(message))
    except Exception:
        _LOGGER.exception("Falha ao responder a requisição MCP")


def _is_tool_call(message: object) -> bool:
    return isinstance(message, dict) and message.get("method") == "tools/call" and "id" in message


def _reject_constant(value: str) -> NoReturn:
    raise ValueError(f"constante JSON não permitida: {value}")


def _ok(request_id: object, result: Mapping[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": dict(result)}


def _error(request_id: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_error(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}

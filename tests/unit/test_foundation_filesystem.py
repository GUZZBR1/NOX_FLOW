from __future__ import annotations

import logging
from pathlib import Path

import pytest

from noxflow.adapters.filesystem.config_store import JsonConfigurationStore
from noxflow.adapters.filesystem.logging import configure_logging, sanitize_text
from noxflow.adapters.filesystem.paths import FixedPathProvider, QtPathProvider
from noxflow.config.models import AppConfig, LogLevel
from noxflow.domain.errors import ConfigurationError


def test_fixed_paths_are_unicode_and_idempotent(tmp_path: Path) -> None:
    root = tmp_path / "usuário com espaço"
    provider = FixedPathProvider(root)
    first = provider.resolve()
    second = provider.resolve()
    assert first == second
    assert all(path.is_dir() for path in first.directories())
    assert first.database.parent.is_dir()


def test_qstandardpaths_resolves_every_platform_category(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested: list[str] = []

    def fake_standard(location: object, label: str) -> Path:
        del location
        requested.append(label)
        return tmp_path / label

    monkeypatch.setattr(QtPathProvider, "_standard", staticmethod(fake_standard))
    paths = QtPathProvider().resolve()
    assert requested == ["dados", "configuração", "cache", "temporários", "downloads"]
    assert paths.temporary == tmp_path / "temporários" / "NoxFlow"
    assert paths.results == tmp_path / "downloads" / "NoxFlow"


def test_unavailable_directory_fails_with_typed_message(tmp_path: Path) -> None:
    blocked = tmp_path / "arquivo"
    blocked.write_text("não é diretório", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="diretórios"):
        FixedPathProvider(blocked).resolve()


def test_missing_config_uses_safe_default(tmp_path: Path) -> None:
    assert JsonConfigurationStore().load(tmp_path / "ausente.json") == AppConfig()


def test_config_round_trip_is_atomic_and_utf8(tmp_path: Path) -> None:
    path = tmp_path / "configuração" / "config.json"
    store = JsonConfigurationStore()
    store.save(path, AppConfig(LogLevel.DEBUG))
    assert store.load(path).log_level is LogLevel.DEBUG
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.parametrize("content", ["{", "[]", '{"unknown": true}', '{"log_level":"LOUD"}'])
def test_invalid_config_fails_clearly(tmp_path: Path, content: str) -> None:
    path = tmp_path / "config.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigurationError, match="inválido"):
        JsonConfigurationStore().load(path)


def test_config_io_failures_are_typed(tmp_path: Path) -> None:
    blocked = tmp_path / "arquivo"
    blocked.write_text("não é diretório", encoding="utf-8")
    store = JsonConfigurationStore()
    with pytest.raises(ConfigurationError, match="gravar"):
        store.save(blocked / "config.json", AppConfig())
    with pytest.raises(ConfigurationError, match="inválido"):
        store.load(blocked / "config.json")


def test_rotating_utf8_log_sanitizes_sensitive_text(tmp_path: Path) -> None:
    log_path = configure_logging(tmp_path, "INFO")
    logging.getLogger("test").info(
        "url=https://example.invalid/private?token=secret password=hunter2 /home/alice/file"
    )
    text = log_path.read_text(encoding="utf-8")
    assert "example.invalid" not in text
    assert "hunter2" not in text
    assert "/home/alice" not in text
    assert "[URL omitida]" in text
    assert sanitize_text("cookie=abc") == "cookie=[REDACTED]"
    headers = sanitize_text("Authorization: Bearer TOPSECRET\nCookie: session=ABC")
    assert "TOPSECRET" not in headers
    assert "session=ABC" not in headers


def test_log_rotation_is_bounded(tmp_path: Path) -> None:
    configure_logging(tmp_path, "INFO")
    logger = logging.getLogger("rotation")
    logger.info("x" * 700_000)
    logger.info("y" * 700_000)
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert (tmp_path / "noxflow.log").stat().st_size <= 1_000_000
    assert (tmp_path / "noxflow.log.1").is_file()
    assert not (tmp_path / "noxflow.log.4").exists()

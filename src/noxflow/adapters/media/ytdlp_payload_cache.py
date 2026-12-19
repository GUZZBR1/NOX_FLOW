"""Process-scoped cache that lets one yt-dlp metadata call serve two adapters."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

_DEFAULT_TTL_SECONDS = 300.0


class YtDlpPayloadCache:
    """Hold the last yt-dlp metadata payload per video until one consumer takes it.

    The URL download path reads the same video's metadata twice within seconds: once for
    title/channel (video analyzer) and once for formats (media downloader). The first reader
    stores the decoded payload and the second takes it instead of starting another yt-dlp
    process. Entries are single-use and expire, so any later request reads fresh data.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = _DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds deve ser positivo")
        self._ttl = ttl_seconds
        self._clock = clock
        self._entries: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def put(self, video_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._purge_expired()
            self._entries[video_id] = (self._clock(), payload)

    def take(self, video_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._purge_expired()
            entry = self._entries.pop(video_id, None)
        return None if entry is None else entry[1]

    def _purge_expired(self) -> None:
        now = self._clock()
        expired = [
            key for key, (stored_at, _) in self._entries.items() if now - stored_at > self._ttl
        ]
        for key in expired:
            del self._entries[key]

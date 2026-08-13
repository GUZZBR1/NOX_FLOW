from __future__ import annotations

from typing import Protocol

from noxflow.domain.video import VideoMetadata, VideoUrl


class VideoAnalysisPort(Protocol):
    def prepare(self) -> None: ...
    def extract(self, url: VideoUrl) -> VideoMetadata: ...
    def cancel(self) -> None: ...

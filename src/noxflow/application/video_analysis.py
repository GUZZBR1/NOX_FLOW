from __future__ import annotations

from noxflow.domain.video import VideoMetadata, VideoUrl
from noxflow.ports.video import VideoAnalysisPort


class VideoAnalysis:
    def __init__(self, analyzer: VideoAnalysisPort) -> None:
        self._analyzer = analyzer

    def prepare(self) -> None:
        self._analyzer.prepare()

    def analyze(self, url: str) -> VideoMetadata:
        return self._analyzer.extract(VideoUrl.parse(url))

    def cancel(self) -> None:
        self._analyzer.cancel()

from noxflow.application.video_analysis import VideoAnalysis
from noxflow.domain.video import VideoMetadata, VideoUrl


class FakeAnalyzer:
    def __init__(self) -> None:
        self.prepared = False
        self.cancelled = False
        self.received: VideoUrl | None = None

    def prepare(self) -> None:
        self.prepared = True

    def extract(self, url: VideoUrl) -> VideoMetadata:
        self.received = url
        return VideoMetadata(url.video_id, "Example")

    def cancel(self) -> None:
        self.cancelled = True


def test_use_case_parses_url_and_delegates() -> None:
    fake = FakeAnalyzer()
    use_case = VideoAnalysis(fake)
    use_case.prepare()
    result = use_case.analyze("https://youtu.be/abcdefghijk")
    assert result.video_id == "abcdefghijk"
    assert fake.received == VideoUrl("abcdefghijk")
    use_case.cancel()
    assert fake.prepared
    assert fake.cancelled

from enum import StrEnum


class SourceType(StrEnum):
    VIDEO = "video"
    PLAYLIST = "playlist"
    CHANNEL = "channel"


class AnalysisStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ArtifactType(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"
    SUBTITLE = "subtitle"
    THUMBNAIL = "thumbnail"


class SubtitleType(StrEnum):
    MANUAL = "manual"
    AUTOMATIC = "automatic"


class MediaStrategy(StrEnum):
    PROGRESSIVE = "progressive"
    ADAPTIVE = "adaptive"


class DiagnosticStatus(StrEnum):
    APPROVED = "approved"
    WARNING = "warning"
    ERROR = "error"

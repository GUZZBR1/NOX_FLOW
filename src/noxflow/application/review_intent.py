"""Immutable review snapshot and queue-only command mapping for composed downloads."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date
from enum import Enum
from typing import Final

from noxflow.application.transcripts import BatchTranscriptPolicy
from noxflow.domain.errors import ValidationError
from noxflow.domain.media import MediaFormat, MediaMetadata, MP3Profile, VideoOutputPlan
from noxflow.domain.queue import ArtifactKind
from noxflow.domain.source import SourceItem, SourceKind, SourceRef
from noxflow.domain.transcript import SubtitleTrack, TranscriptFormat
from noxflow.domain.video import Availability

REVIEW_INTENT_VERSION: Final = 1


@dataclass(frozen=True, slots=True)
class ProcessedArtifact:
    """An artifact already known to the review, without bypassing queue deduplication."""

    kind: ArtifactKind
    identity: str
    relative_path: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.kind, ArtifactKind):
            raise ValidationError("tipo de artefato processado inválido")
        if not self.identity.strip():
            raise ValidationError("identidade de artefato processado vazia")
        if self.relative_path is not None and not self.relative_path.strip():
            raise ValidationError("caminho de artefato processado vazio")


@dataclass(frozen=True, slots=True)
class TranscriptOutput:
    """One exact track and every output format explicitly chosen for it."""

    track: SubtitleTrack
    formats: tuple[TranscriptFormat, ...]
    estimated_size_bytes: int | None = None

    def __post_init__(self) -> None:
        raw_formats = tuple(self.formats)
        if not raw_formats or any(not isinstance(item, TranscriptFormat) for item in raw_formats):
            raise ValidationError("formatos de legenda inválidos")
        formats = tuple(dict.fromkeys(raw_formats))
        object.__setattr__(self, "formats", formats)
        if self.estimated_size_bytes is not None and self.estimated_size_bytes <= 0:
            raise ValidationError("estimativa de tamanho de legenda inválida")


@dataclass(frozen=True, slots=True)
class ReviewItem:
    """All explicit output choices for one selected video."""

    metadata: MediaMetadata
    availability: Availability = Availability.UNKNOWN
    video_plan: VideoOutputPlan | None = None
    video_formats: tuple[MediaFormat, ...] = ()
    mp3_profile: MP3Profile | None = None
    transcript_outputs: tuple[TranscriptOutput, ...] = ()
    transcript_policies: tuple[BatchTranscriptPolicy, ...] = ()
    transcode_confirmed: bool = False
    mp3_estimated_size_bytes: int | None = None
    processed_artifacts: tuple[ProcessedArtifact, ...] = ()
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.metadata, MediaMetadata):
            raise ValidationError("metadados de item inválidos")
        if not isinstance(self.availability, Availability):
            raise ValidationError("disponibilidade de item inválida")
        if self.video_plan is not None and not isinstance(self.video_plan, VideoOutputPlan):
            raise ValidationError("plano de vídeo inválido")
        if self.mp3_profile is not None and not isinstance(self.mp3_profile, MP3Profile):
            raise ValidationError("perfil MP3 inválido")
        video_formats = tuple(self.video_formats)
        transcript_outputs = tuple(self.transcript_outputs)
        transcript_policies = tuple(dict.fromkeys(self.transcript_policies))
        processed_artifacts = tuple(self.processed_artifacts)
        if any(not isinstance(item, MediaFormat) for item in video_formats):
            raise ValidationError("formatos de vídeo inválidos")
        if any(not isinstance(item, TranscriptOutput) for item in transcript_outputs):
            raise ValidationError("saídas de legenda inválidas")
        if any(not isinstance(item, BatchTranscriptPolicy) for item in transcript_policies):
            raise ValidationError("políticas de legenda inválidas")
        if any(not isinstance(item, ProcessedArtifact) for item in processed_artifacts):
            raise ValidationError("artefatos processados inválidos")
        if self.video_plan is not None:
            format_ids = {item.format_id for item in video_formats}
            referenced = {self.video_plan.video_format_id}
            if self.video_plan.audio_format_id is not None:
                referenced.add(self.video_plan.audio_format_id)
            if not referenced <= format_ids:
                raise ValidationError("plano de vídeo possui formatos referenciados ausentes")
        track_keys = tuple(output.track.stable_key for output in transcript_outputs)
        if len(track_keys) != len(set(track_keys)):
            raise ValidationError("faixa de legenda duplicada")
        artifact_identities = tuple(item.identity for item in processed_artifacts)
        if len(artifact_identities) != len(set(artifact_identities)):
            raise ValidationError("artefato processado duplicado")
        object.__setattr__(self, "video_formats", video_formats)
        object.__setattr__(self, "transcript_outputs", transcript_outputs)
        object.__setattr__(self, "transcript_policies", transcript_policies)
        object.__setattr__(self, "processed_artifacts", processed_artifacts)
        object.__setattr__(self, "warnings", _normalized_warnings(self.warnings))
        if self.mp3_estimated_size_bytes is not None and self.mp3_estimated_size_bytes <= 0:
            raise ValidationError("estimativa de tamanho MP3 inválida")
        for output in self.transcript_outputs:
            if output.track.video_id != self.metadata.video_id:
                raise ValidationError("faixa de legenda pertence a outro vídeo")
        if not self.has_output:
            raise ValidationError("item de revisão sem saída escolhida")

    @property
    def has_output(self) -> bool:
        return any(
            (
                self.video_plan is not None,
                self.mp3_profile is not None,
                bool(self.transcript_outputs),
                bool(self.transcript_policies),
            )
        )

    @property
    def is_available(self) -> bool:
        return self.availability not in {
            Availability.PRIVATE,
            Availability.UNAVAILABLE,
            Availability.PREMIUM_ONLY,
            Availability.SUBSCRIBER_ONLY,
            Availability.NEEDS_AUTH,
        }

    @property
    def estimated_size_bytes(self) -> int | None:
        """Known artifact total, or ``None`` when any chosen size is unknown."""
        sizes: list[int] = []
        if self.video_plan is not None:
            if self.video_plan.estimated_size_bytes is None:
                return None
            sizes.append(self.video_plan.estimated_size_bytes)
        if self.mp3_profile is not None:
            if self.mp3_estimated_size_bytes is None:
                return None
            sizes.append(self.mp3_estimated_size_bytes)
        for output in self.transcript_outputs:
            if output.estimated_size_bytes is None:
                return None
            sizes.append(output.estimated_size_bytes)
        if self.transcript_policies:
            return None
        return sum(sizes) if sizes else 0


@dataclass(frozen=True, slots=True)
class ReviewIntent:
    """Versioned, immutable snapshot of the user's complete review decision."""

    source: SourceRef
    items: tuple[ReviewItem, ...]
    warnings: tuple[str, ...] = ()
    version: int = REVIEW_INTENT_VERSION

    def __post_init__(self) -> None:
        items = tuple(self.items)
        if not isinstance(self.source, SourceRef):
            raise ValidationError("origem da intenção de revisão inválida")
        if self.version != REVIEW_INTENT_VERSION:
            raise ValidationError("versão da intenção de revisão não suportada")
        if not items:
            raise ValidationError("intenção de revisão sem vídeos")
        if any(not isinstance(item, ReviewItem) for item in items):
            raise ValidationError("itens da intenção de revisão inválidos")
        ids = tuple(item.metadata.video_id for item in items)
        if len(ids) != len(set(ids)):
            raise ValidationError("intenção de revisão contém vídeo duplicado")
        if self.source.kind is SourceKind.VIDEO and (
            len(items) != 1 or items[0].metadata.video_id != self.source.external_id
        ):
            raise ValidationError("origem de vídeo não corresponde ao item revisado")
        object.__setattr__(self, "items", items)
        object.__setattr__(self, "warnings", _normalized_warnings(self.warnings))

    @property
    def estimated_size_bytes(self) -> int | None:
        sizes = tuple(item.estimated_size_bytes for item in self.items if item.is_available)
        if any(size is None for size in sizes):
            return None
        return sum(size for size in sizes if size is not None)

    def to_snapshot_json(self) -> str:
        """Serialize exact choices canonically for review/audit boundaries."""
        payload = {
            "version": self.version,
            "source": _source_payload(self.source),
            "items": [_item_payload(item) for item in self.items],
            "warnings": list(self.warnings),
        }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


@dataclass(frozen=True, slots=True)
class EnqueueMediaCommand:
    metadata: MediaMetadata
    video_plan: VideoOutputPlan | None
    mp3_profile: MP3Profile | None
    transcode_confirmed: bool
    formats: tuple[MediaFormat, ...]

    @property
    def task_count(self) -> int:
        return int(self.video_plan is not None) + int(self.mp3_profile is not None)


@dataclass(frozen=True, slots=True)
class EnqueueTranscriptCommand:
    video_id: str
    title: str
    track: SubtitleTrack
    output_format: TranscriptFormat


@dataclass(frozen=True, slots=True)
class EnqueueTranscriptBatchCommand:
    items: tuple[SourceItem, ...]
    policy: BatchTranscriptPolicy


type EnqueueCommand = EnqueueMediaCommand | EnqueueTranscriptCommand | EnqueueTranscriptBatchCommand


@dataclass(frozen=True, slots=True)
class ReviewEnqueuePlan:
    """Queue commands plus the exact counts displayed in review."""

    snapshot_json: str
    commands: tuple[EnqueueCommand, ...]
    skipped_video_ids: tuple[str, ...]

    @property
    def job_count(self) -> int:
        return len(self.commands)

    @property
    def task_count(self) -> int:
        return sum(
            command.task_count if isinstance(command, EnqueueMediaCommand) else 1
            for command in self.commands
        )


class ReviewIntentMapper:
    """Translate a frozen review into commands; never execute external work."""

    def to_enqueue_plan(self, intent: ReviewIntent) -> ReviewEnqueuePlan:
        commands: list[EnqueueCommand] = []
        skipped: list[str] = []
        for item in intent.items:
            if not item.is_available:
                skipped.append(item.metadata.video_id)
                continue
            if (
                item.video_plan is not None
                and item.video_plan.needs_video_transcode
                and not item.transcode_confirmed
            ):
                raise ValidationError("transcode de vídeo exige confirmação explícita")
            if item.video_plan is not None or item.mp3_profile is not None:
                commands.append(
                    EnqueueMediaCommand(
                        metadata=item.metadata,
                        video_plan=item.video_plan,
                        mp3_profile=item.mp3_profile,
                        transcode_confirmed=item.transcode_confirmed,
                        formats=item.video_formats,
                    )
                )
            for output in item.transcript_outputs:
                commands.extend(
                    EnqueueTranscriptCommand(
                        video_id=item.metadata.video_id,
                        title=item.metadata.title,
                        track=output.track,
                        output_format=output_format,
                    )
                    for output_format in output.formats
                )
            source_item = _source_item(item)
            commands.extend(
                EnqueueTranscriptBatchCommand(items=(source_item,), policy=policy)
                for policy in item.transcript_policies
            )
        return ReviewEnqueuePlan(intent.to_snapshot_json(), tuple(commands), tuple(skipped))


def single_media_intent(
    metadata: MediaMetadata,
    video_plan: VideoOutputPlan | None,
    mp3_profile: MP3Profile | None,
    transcode_confirmed: bool,
    formats: tuple[MediaFormat, ...],
) -> ReviewIntent:
    """Freeze one individual media choice at the presentation/application boundary."""
    return ReviewIntent(
        _video_source(metadata.video_id, metadata.title, metadata.source_url),
        (
            ReviewItem(
                metadata,
                video_plan=video_plan,
                video_formats=formats,
                mp3_profile=mp3_profile,
                transcode_confirmed=transcode_confirmed,
            ),
        ),
    )


def single_transcript_intent(
    video_id: str,
    title: str,
    track: SubtitleTrack,
    output_format: TranscriptFormat,
) -> ReviewIntent:
    """Freeze one exact subtitle choice without reading widget state downstream."""
    source = _video_source(video_id, title, None)
    return ReviewIntent(
        source,
        (
            ReviewItem(
                MediaMetadata(video_id, title, source_url=source.canonical_url),
                transcript_outputs=(TranscriptOutput(track, (output_format,)),),
            ),
        ),
    )


def individual_combined_intent(
    metadata: MediaMetadata,
    *,
    video_plan: VideoOutputPlan | None = None,
    video_formats: tuple[MediaFormat, ...] = (),
    mp3_profile: MP3Profile | None = None,
    transcode_confirmed: bool = False,
    transcript_outputs: tuple[TranscriptOutput, ...] = (),
) -> ReviewIntent:
    """Freeze one video's subtitle, video and audio choices together as a single job.

    Unlike :func:`single_media_intent`/:func:`single_transcript_intent`, which each
    freeze one output kind in isolation, this combines whichever of the three the
    user selected in the unified output chooser into one ``ReviewItem`` so they
    reach the queue as one reviewed job instead of several independent ones.
    """
    return ReviewIntent(
        _video_source(metadata.video_id, metadata.title, metadata.source_url),
        (
            ReviewItem(
                metadata,
                video_plan=video_plan,
                video_formats=video_formats,
                mp3_profile=mp3_profile,
                transcode_confirmed=transcode_confirmed,
                transcript_outputs=transcript_outputs,
            ),
        ),
    )


def _video_source(video_id: str, title: str, source_url: str | None) -> SourceRef:
    return SourceRef(
        SourceKind.VIDEO,
        video_id,
        source_url or f"https://www.youtube.com/watch?v={video_id}",
        title,
    )


def _source_item(item: ReviewItem) -> SourceItem:
    return SourceItem(
        video_id=item.metadata.video_id,
        title=item.metadata.title,
        duration_seconds=item.metadata.duration_seconds,
        availability=item.availability,
        url=item.metadata.source_url,
    )


def _normalized_warnings(warnings: tuple[str, ...]) -> tuple[str, ...]:
    normalized = tuple(dict.fromkeys(item.strip() for item in warnings if item.strip()))
    return tuple(sorted(normalized))


def _source_payload(source: SourceRef) -> dict[str, object]:
    return {
        "kind": source.kind.value,
        "external_id": source.external_id,
        "canonical_url": source.canonical_url,
        "title": source.title,
    }


def _item_payload(item: ReviewItem) -> dict[str, object]:
    return {
        "metadata": _json_value(asdict(item.metadata)),
        "availability": item.availability.value,
        "video_plan": _json_value(asdict(item.video_plan)) if item.video_plan else None,
        "video_formats": [_json_value(asdict(value)) for value in item.video_formats],
        "mp3_profile": _json_value(asdict(item.mp3_profile)) if item.mp3_profile else None,
        "transcript_outputs": [
            {
                "track": _json_value(asdict(output.track)),
                "formats": [value.value for value in output.formats],
                "estimated_size_bytes": output.estimated_size_bytes,
            }
            for output in item.transcript_outputs
        ],
        "transcript_policies": [_json_value(asdict(policy)) for policy in item.transcript_policies],
        "transcode_confirmed": item.transcode_confirmed,
        "mp3_estimated_size_bytes": item.mp3_estimated_size_bytes,
        "processed_artifacts": [
            {
                "kind": artifact.kind.value,
                "identity": artifact.identity,
                "relative_path": artifact.relative_path,
            }
            for artifact in item.processed_artifacts
        ],
        "warnings": list(item.warnings),
    }


def _json_value(value: object) -> object:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value

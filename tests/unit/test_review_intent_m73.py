from __future__ import annotations

import json
from dataclasses import FrozenInstanceError

import pytest

from noxflow.application.review_intent import (
    EnqueueMediaCommand,
    EnqueueTranscriptBatchCommand,
    EnqueueTranscriptCommand,
    ProcessedArtifact,
    ReviewIntent,
    ReviewIntentMapper,
    ReviewItem,
    TranscriptOutput,
)
from noxflow.application.transcripts import (
    BatchLanguageMode,
    BatchTranscriptPolicy,
)
from noxflow.domain.errors import ValidationError
from noxflow.domain.media import (
    MediaFormat,
    MediaMetadata,
    MP3Bitrate,
    MP3Profile,
    VideoOutputPlan,
    VideoProfile,
)
from noxflow.domain.queue import ArtifactKind
from noxflow.domain.source import SourceKind, SourceRef
from noxflow.domain.transcript import SubtitleTrack, TrackType, TranscriptFormat
from noxflow.domain.video import Availability

VIDEO_ID = "abcdefghijk"


def source() -> SourceRef:
    return SourceRef(
        SourceKind.VIDEO,
        VIDEO_ID,
        f"https://www.youtube.com/watch?v={VIDEO_ID}",
        "Origem",
    )


def metadata(video_id: str = VIDEO_ID, title: str = "Vídeo") -> MediaMetadata:
    return MediaMetadata(
        video_id,
        title,
        source_url=f"https://www.youtube.com/watch?v={video_id}",
        duration_seconds=90,
    )


def video_plan(*, transcode: bool = False, size: int | None = 2_000) -> VideoOutputPlan:
    return VideoOutputPlan(
        profile=VideoProfile.RESOLUTION,
        target_height=1080,
        video_format_id="137",
        audio_format_id="140",
        output_container="mp4",
        needs_merge=True,
        needs_remux=False,
        needs_video_transcode=transcode,
        estimated_size_bytes=size,
        estimated_size_is_exact=size is not None,
        warnings=("transcode",) if transcode else (),
    )


def formats() -> tuple[MediaFormat, ...]:
    return (
        MediaFormat("137", "mp4", height=1080, video_codec="avc1", filesize=1_500),
        MediaFormat("140", "m4a", audio_codec="mp4a", filesize=500),
    )


def track(language: str = "pt-BR", track_type: TrackType = TrackType.MANUAL) -> SubtitleTrack:
    return SubtitleTrack(
        VIDEO_ID,
        language,
        language,
        track_type,
        "vtt",
        f"https://example.invalid/{language}/{track_type.value}.vtt",
    )


def intent(item: ReviewItem) -> ReviewIntent:
    return ReviewIntent(source(), (item,))


@pytest.mark.parametrize(
    ("video", "mp3", "transcripts", "expected_jobs", "expected_tasks"),
    (
        (True, False, False, 1, 1),
        (False, True, False, 1, 1),
        (False, False, True, 1, 1),
        (True, True, False, 1, 2),
        (True, False, True, 2, 2),
        (False, True, True, 2, 2),
        (True, True, True, 2, 3),
    ),
)
def test_required_output_combinations_map_only_to_enqueue_commands(
    video: bool,
    mp3: bool,
    transcripts: bool,
    expected_jobs: int,
    expected_tasks: int,
) -> None:
    item = ReviewItem(
        metadata(),
        video_plan=video_plan() if video else None,
        video_formats=formats() if video else (),
        mp3_profile=MP3Profile() if mp3 else None,
        mp3_estimated_size_bytes=500 if mp3 else None,
        transcript_outputs=(TranscriptOutput(track(), (TranscriptFormat.SRT,)),)
        if transcripts
        else (),
    )

    plan = ReviewIntentMapper().to_enqueue_plan(intent(item))

    assert plan.job_count == expected_jobs
    assert plan.task_count == expected_tasks
    assert all(
        isinstance(
            command,
            (EnqueueMediaCommand, EnqueueTranscriptCommand, EnqueueTranscriptBatchCommand),
        )
        for command in plan.commands
    )


def test_multiple_tracks_and_formats_expand_to_exact_transcript_commands() -> None:
    outputs = (
        TranscriptOutput(track("pt-BR"), (TranscriptFormat.TXT, TranscriptFormat.MARKDOWN)),
        TranscriptOutput(
            track("en", TrackType.AUTOMATIC),
            (TranscriptFormat.SRT, TranscriptFormat.VTT, TranscriptFormat.JSON),
        ),
    )

    plan = ReviewIntentMapper().to_enqueue_plan(
        intent(ReviewItem(metadata(), transcript_outputs=outputs))
    )

    commands = tuple(
        command for command in plan.commands if isinstance(command, EnqueueTranscriptCommand)
    )
    assert len(commands) == 5
    assert {(command.track.language_code, command.output_format) for command in commands} == {
        ("pt-BR", TranscriptFormat.TXT),
        ("pt-BR", TranscriptFormat.MARKDOWN),
        ("en", TranscriptFormat.SRT),
        ("en", TranscriptFormat.VTT),
        ("en", TranscriptFormat.JSON),
    }


def test_all_languages_remains_a_deterministic_existing_batch_policy() -> None:
    policy = BatchTranscriptPolicy(
        TranscriptFormat.JSON,
        preferred_track_type=TrackType.MANUAL,
        language_mode=BatchLanguageMode.ALL,
    )

    plan = ReviewIntentMapper().to_enqueue_plan(
        intent(ReviewItem(metadata(), transcript_policies=(policy,)))
    )

    assert len(plan.commands) == 1
    command = plan.commands[0]
    assert isinstance(command, EnqueueTranscriptBatchCommand)
    assert command == EnqueueTranscriptBatchCommand(items=command.items, policy=policy)
    assert command.items[0].video_id == VIDEO_ID
    assert command.policy.language_mode is BatchLanguageMode.ALL


def test_pt_preference_can_snapshot_resolved_pt_br_without_weakening_explicit_choice() -> None:
    selected = track("pt-BR", TrackType.AUTOMATIC)
    output = TranscriptOutput(selected, (TranscriptFormat.VTT,))

    plan = ReviewIntentMapper().to_enqueue_plan(
        intent(ReviewItem(metadata(), transcript_outputs=(output,)))
    )

    command = plan.commands[0]
    assert isinstance(command, EnqueueTranscriptCommand)
    assert command.track.stable_key == (VIDEO_ID, "pt-br", TrackType.AUTOMATIC)


def test_unavailable_output_is_reviewed_but_not_enqueued() -> None:
    item = ReviewItem(metadata(), availability=Availability.PRIVATE, mp3_profile=MP3Profile())

    plan = ReviewIntentMapper().to_enqueue_plan(intent(item))

    assert plan.commands == ()
    assert plan.skipped_video_ids == (VIDEO_ID,)


def test_unknown_size_propagates_to_composed_review() -> None:
    review = intent(
        ReviewItem(
            metadata(),
            video_plan=video_plan(size=None),
            video_formats=formats(),
            mp3_profile=MP3Profile(),
            mp3_estimated_size_bytes=500,
        )
    )

    assert review.items[0].estimated_size_bytes is None
    assert review.estimated_size_bytes is None

    transcript_review = intent(
        ReviewItem(
            metadata(),
            transcript_outputs=(TranscriptOutput(track(), (TranscriptFormat.TXT,)),),
        )
    )
    assert transcript_review.estimated_size_bytes is None


def test_transcode_requires_explicit_confirmation_at_enqueue_boundary() -> None:
    review = intent(
        ReviewItem(metadata(), video_plan=video_plan(transcode=True), video_formats=formats())
    )

    with pytest.raises(ValidationError, match="confirmação explícita"):
        ReviewIntentMapper().to_enqueue_plan(review)

    confirmed = ReviewIntent(
        review.source,
        (
            ReviewItem(
                metadata(),
                video_plan=video_plan(transcode=True),
                video_formats=formats(),
                transcode_confirmed=True,
            ),
        ),
    )
    command = ReviewIntentMapper().to_enqueue_plan(confirmed).commands[0]
    assert isinstance(command, EnqueueMediaCommand)
    assert command.transcode_confirmed is True


def test_processed_duplicate_is_snapshotted_but_left_for_queue_deduplication() -> None:
    processed = ProcessedArtifact(
        ArtifactKind.AUDIO,
        f"{VIDEO_ID}:audio:mp3:192",
        "audio/video.mp3",
    )
    review = intent(
        ReviewItem(metadata(), mp3_profile=MP3Profile(), processed_artifacts=(processed,))
    )

    plan = ReviewIntentMapper().to_enqueue_plan(review)

    assert plan.job_count == 1
    assert isinstance(plan.commands[0], EnqueueMediaCommand)
    assert json.loads(plan.snapshot_json)["items"][0]["processed_artifacts"][0] == {
        "identity": f"{VIDEO_ID}:audio:mp3:192",
        "kind": "audio",
        "relative_path": "audio/video.mp3",
    }


def test_partial_batch_skips_only_unavailable_items() -> None:
    second_id = "lmnopqrstuv"
    review = ReviewIntent(
        SourceRef(SourceKind.PLAYLIST, "PL123", "https://www.youtube.com/playlist?list=PL123"),
        (
            ReviewItem(metadata(), mp3_profile=MP3Profile()),
            ReviewItem(
                metadata(second_id, "Privado"),
                availability=Availability.UNAVAILABLE,
                mp3_profile=MP3Profile(),
            ),
        ),
    )

    plan = ReviewIntentMapper().to_enqueue_plan(review)

    assert plan.job_count == 1
    assert plan.skipped_video_ids == (second_id,)


def test_snapshot_is_deterministic_immutable_and_detached_from_input_controls() -> None:
    warnings = ["  segundo ", "primeiro", "primeiro"]
    output_formats = [TranscriptFormat.SRT, TranscriptFormat.TXT]
    item = ReviewItem(
        metadata(),
        mp3_profile=MP3Profile(MP3Bitrate.KBPS_256, False, True),
        transcript_outputs=(TranscriptOutput(track(), tuple(output_formats)),),
        warnings=tuple(warnings),
    )
    review = ReviewIntent(source(), (item,), warnings=("global",))
    before = review.to_snapshot_json()

    warnings.clear()
    output_formats.clear()

    assert review.to_snapshot_json() == before
    assert before == ReviewIntentMapper().to_enqueue_plan(review).snapshot_json
    assert json.loads(before)["items"][0]["mp3_profile"]["bitrate"] == 256
    with pytest.raises(FrozenInstanceError):
        review.version = 2  # type: ignore[misc]


def test_exact_job_and_task_counts_include_media_grouping_and_transcripts() -> None:
    policy = BatchTranscriptPolicy(
        TranscriptFormat.JSON,
        language_mode=BatchLanguageMode.ALL,
    )
    review = intent(
        ReviewItem(
            metadata(),
            video_plan=video_plan(),
            video_formats=formats(),
            mp3_profile=MP3Profile(),
            transcript_outputs=(
                TranscriptOutput(track(), (TranscriptFormat.SRT, TranscriptFormat.VTT)),
            ),
            transcript_policies=(policy,),
        )
    )

    plan = ReviewIntentMapper().to_enqueue_plan(review)

    assert plan.job_count == 4
    assert plan.task_count == 5
    assert tuple(type(command) for command in plan.commands) == (
        EnqueueMediaCommand,
        EnqueueTranscriptCommand,
        EnqueueTranscriptCommand,
        EnqueueTranscriptBatchCommand,
    )


def test_video_plan_requires_every_referenced_format_in_frozen_snapshot() -> None:
    with pytest.raises(ValidationError, match="formatos referenciados"):
        ReviewItem(metadata(), video_plan=video_plan(), video_formats=(formats()[0],))


def test_duplicate_track_choices_are_rejected_before_mapping() -> None:
    output = TranscriptOutput(track(), (TranscriptFormat.SRT,))
    with pytest.raises(ValidationError, match="faixa de legenda duplicada"):
        ReviewItem(metadata(), transcript_outputs=(output, output))


def test_duplicate_batch_policies_are_canonicalized_once() -> None:
    policy = BatchTranscriptPolicy(TranscriptFormat.JSON, language_mode=BatchLanguageMode.ALL)
    review = intent(ReviewItem(metadata(), transcript_policies=(policy, policy)))

    plan = ReviewIntentMapper().to_enqueue_plan(review)

    assert len(plan.commands) == 1


def test_video_source_must_match_its_single_review_item() -> None:
    with pytest.raises(ValidationError, match="não corresponde"):
        ReviewIntent(source(), (ReviewItem(metadata("lmnopqrstuv"), mp3_profile=MP3Profile()),))

"""pytest-qt tests for the unified Legenda/Vídeo/Áudio output chooser.

These cover exactly the behaviors the M4/M5-tab merge introduced: the
Tudo/Legenda/Vídeo/Áudio checkbox synchronization, and that one combined
enqueue action reaches the queue with everything selected together instead
of through separate flows — one ``ReviewIntent`` for a single analyzed
video, and both batch operations for a playlist/channel selection.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from noxflow.application.format_planner import FormatPlanner
from noxflow.application.review_intent import ReviewIntent
from noxflow.application.transcripts import BatchTranscriptPolicy
from noxflow.domain.media import MediaFormat, MP3Profile, VideoProfileRequest
from noxflow.domain.source import SourceItem
from noxflow.domain.transcript import SubtitleTrack, TrackType
from noxflow.domain.video import VideoMetadata
from noxflow.presentation import output_selector as output_selector_module
from noxflow.presentation.output_selector import OutputSelector

VIDEO_A = "aaaaaaaaaaa"
VIDEO_B = "bbbbbbbbbbb"

FORMATS = (
    MediaFormat(
        "137",
        "mp4",
        height=1080,
        fps=60,
        video_codec="h264",
        filesize=250 * 1024 * 1024,
    ),
    MediaFormat("140", "m4a", audio_codec="aac", filesize=10 * 1024 * 1024),
)


@pytest.fixture(autouse=True)
def _auto_confirm_review(monkeypatch: Any) -> None:
    monkeypatch.setattr(output_selector_module, "confirm_review", lambda *args, **kwargs: True)


def _click(qtbot: QtBot, widget: QWidget) -> None:
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]


def _track() -> SubtitleTrack:
    return SubtitleTrack(
        VIDEO_A,
        "pt-BR",
        "Português (Brasil)",
        TrackType.MANUAL,
        "vtt",
        f"https://www.youtube.com/watch?v={VIDEO_A}",
    )


def _selector(**kwargs: object) -> OutputSelector:
    defaults: dict[str, object] = {
        "transcript_discover": lambda _video_id, _title: (_track(),),
        "media_discover_formats": lambda _video_id: FORMATS,
        "media_plan_video": FormatPlanner().plan,
    }
    defaults.update(kwargs)
    return OutputSelector(**defaults)  # type: ignore[arg-type]


def test_tudo_checks_all_three_and_any_uncheck_unchecks_tudo(qtbot: QtBot) -> None:
    selector = _selector()
    qtbot.addWidget(selector)

    selector.all_checkbox.setChecked(True)
    assert selector.subtitle_checkbox.isChecked()
    assert selector.video_checkbox.isChecked()
    assert selector.audio_checkbox.isChecked()

    selector.video_checkbox.setChecked(False)
    assert not selector.all_checkbox.isChecked()

    selector.video_checkbox.setChecked(True)
    assert selector.all_checkbox.isChecked()


def test_checking_all_three_individually_checks_tudo(qtbot: QtBot) -> None:
    selector = _selector()
    qtbot.addWidget(selector)

    selector.subtitle_checkbox.setChecked(True)
    assert not selector.all_checkbox.isChecked()
    selector.video_checkbox.setChecked(True)
    assert not selector.all_checkbox.isChecked()
    selector.audio_checkbox.setChecked(True)

    assert selector.all_checkbox.isChecked()


def test_unchecking_tudo_unchecks_all_three(qtbot: QtBot) -> None:
    selector = _selector()
    qtbot.addWidget(selector)
    selector.all_checkbox.setChecked(True)

    selector.all_checkbox.setChecked(False)

    assert not selector.subtitle_checkbox.isChecked()
    assert not selector.video_checkbox.isChecked()
    assert not selector.audio_checkbox.isChecked()


def test_config_groups_are_revealed_only_while_their_checkbox_is_checked(qtbot: QtBot) -> None:
    selector = _selector()
    qtbot.addWidget(selector)
    selector.show()
    qtbot.waitExposed(selector)
    assert not selector.subtitle_group.isVisible()
    assert not selector.media_group.isVisible()

    selector.subtitle_checkbox.setChecked(True)
    assert selector.subtitle_group.isVisible()
    assert not selector.media_group.isVisible()

    selector.audio_checkbox.setChecked(True)
    assert selector.media_group.isVisible()

    selector.audio_checkbox.setChecked(False)
    assert not selector.media_group.isVisible()


def test_enqueue_disabled_until_a_checkbox_is_checked(qtbot: QtBot) -> None:
    selector = _selector(enqueue_review=lambda _review: None)
    qtbot.addWidget(selector)
    selector.set_video(VideoMetadata(VIDEO_A, "Título", duration_seconds=30))

    assert not selector.enqueue_button.isEnabled()

    selector.subtitle_checkbox.setChecked(True)

    assert selector.enqueue_button.isEnabled()


def test_individual_combined_enqueue_freezes_one_review_with_every_selected_output(
    qtbot: QtBot,
) -> None:
    reviews: list[ReviewIntent] = []
    selector = _selector(enqueue_review=lambda review: reviews.append(review))
    qtbot.addWidget(selector)
    selector.set_video(VideoMetadata(VIDEO_A, "Título", duration_seconds=30))

    selector.all_checkbox.setChecked(True)
    _click(qtbot, selector.transcript_panel.discover_button)
    qtbot.waitUntil(lambda: bool(selector.transcript_panel.current_subtitle_choice()))
    _click(qtbot, selector.media_panel.discover_button)
    qtbot.waitUntil(lambda: selector.media_panel.current_video_plan() is not None)

    _click(qtbot, selector.enqueue_button)

    qtbot.waitUntil(lambda: bool(reviews))
    assert len(reviews) == 1
    item = reviews[0].items[0]
    assert item.transcript_outputs and item.transcript_outputs[0].track == _track()
    assert item.video_plan is not None
    assert item.mp3_profile is not None
    assert reviews[0].source.external_id == VIDEO_A


def test_individual_enqueue_requires_at_least_one_output(qtbot: QtBot) -> None:
    reviews: list[ReviewIntent] = []
    selector = _selector(enqueue_review=lambda review: reviews.append(review))
    qtbot.addWidget(selector)
    selector.set_video(VideoMetadata(VIDEO_A, "Título", duration_seconds=30))

    selector.enqueue_current()

    assert reviews == []
    assert "Escolha ao menos uma saída" in selector.status_label.text()


def test_bulk_combined_enqueue_calls_both_batch_operations_once(qtbot: QtBot) -> None:
    items = (SourceItem(VIDEO_A, "A", position=0), SourceItem(VIDEO_B, "B", position=1))
    transcript_calls: list[tuple[tuple[SourceItem, ...], BatchTranscriptPolicy]] = []
    media_calls: list[
        tuple[tuple[SourceItem, ...], VideoProfileRequest | None, MP3Profile | None, bool]
    ] = []

    def enqueue_transcript_batch(
        selected: Sequence[SourceItem], policy: BatchTranscriptPolicy
    ) -> None:
        transcript_calls.append((tuple(selected), policy))

    def enqueue_media_batch(
        selected: Sequence[SourceItem],
        request: VideoProfileRequest | None,
        mp3: MP3Profile | None,
        confirmed: bool,
    ) -> None:
        media_calls.append((tuple(selected), request, mp3, confirmed))

    selector = _selector(
        selected_items=lambda: items,
        enqueue_transcript_batch=enqueue_transcript_batch,
        enqueue_media_batch=enqueue_media_batch,
    )
    qtbot.addWidget(selector)
    # Audio only: avoids the video-transcode confirmation dialog, which is
    # covered separately and would otherwise block this test on a real
    # QMessageBox.
    selector.subtitle_checkbox.setChecked(True)
    selector.audio_checkbox.setChecked(True)

    _click(qtbot, selector.enqueue_button)

    qtbot.waitUntil(lambda: bool(transcript_calls) and bool(media_calls))
    assert transcript_calls[0][0] == items
    assert media_calls[0][0] == items
    assert media_calls[0][1] is None  # video not requested
    assert media_calls[0][2] is not None  # mp3 requested
    qtbot.waitUntil(lambda: not selector.is_busy())
    assert "2 Job(s)" in selector.status_label.text()


def test_bulk_enqueue_skips_media_batch_when_only_subtitle_is_selected(qtbot: QtBot) -> None:
    items = (SourceItem(VIDEO_A, "A"),)
    media_calls: list[object] = []
    selector = _selector(
        selected_items=lambda: items,
        enqueue_transcript_batch=lambda *_args: None,
        enqueue_media_batch=lambda *args: media_calls.append(args),
    )
    qtbot.addWidget(selector)
    selector.subtitle_checkbox.setChecked(True)

    _click(qtbot, selector.enqueue_button)

    qtbot.waitUntil(lambda: not selector.is_busy())
    assert media_calls == []

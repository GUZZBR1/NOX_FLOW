from __future__ import annotations

import threading
from collections.abc import Sequence
from concurrent.futures import Future
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget
from pytestqt.qtbot import QtBot

from noxflow.application.format_planner import FormatPlanner
from noxflow.application.review_intent import ReviewIntent
from noxflow.domain.media import (
    MediaFormat,
    MediaMetadata,
    MP3Bitrate,
    MP3Profile,
    VideoOutputPlan,
    VideoProfileRequest,
)
from noxflow.domain.source import SourceItem
from noxflow.domain.video import VideoMetadata
from noxflow.presentation import media_panel as media_panel_module
from noxflow.presentation.media_panel import MediaPanel, MediaPanelState

# Every enqueue action now opens a blocking review confirmation first (see
# ``noxflow.presentation.review_dialog``). Tests below exercise submission
# behavior, not the confirmation dialog itself, so auto-accept it here; the
# gate is verified explicitly in ``test_enqueue_is_gated_by_review_confirmation``.


@pytest.fixture(autouse=True)
def _auto_confirm_review(monkeypatch: Any) -> None:
    monkeypatch.setattr(media_panel_module, "confirm_review", lambda *args, **kwargs: True)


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


def click(qtbot: QtBot, widget: QWidget) -> None:
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]


def panel(**kwargs: object) -> MediaPanel:
    return MediaPanel(
        discover_formats=kwargs.get("discover_formats", lambda video_id: FORMATS),  # type: ignore[arg-type]
        plan_video=kwargs.get("plan_video", FormatPlanner().plan),  # type: ignore[arg-type]
        cancel=kwargs.get("cancel", lambda: None),  # type: ignore[arg-type]
        prepare=kwargs.get("prepare", lambda: None),  # type: ignore[arg-type]
        selected_items=kwargs.get("selected_items", lambda: ()),  # type: ignore[arg-type]
        enqueue_media=kwargs.get("enqueue_media"),  # type: ignore[arg-type]
        enqueue_media_batch=kwargs.get("enqueue_media_batch"),  # type: ignore[arg-type]
        enqueue_review=kwargs.get("enqueue_review"),  # type: ignore[arg-type]
    )


def set_video(value: MediaPanel) -> None:
    value.set_video(VideoMetadata("abcdefghijk", "Título", duration_seconds=30))


def test_media_options_default_to_mp3_192_and_cover_on(qtbot: QtBot) -> None:
    widget = panel()
    qtbot.addWidget(widget)

    assert widget.bitrate_combo.currentData() is MP3Bitrate.KBPS_192
    assert widget.cover_checkbox.isChecked()
    assert widget.video_checkbox.isChecked()


def test_m72_media_uses_queue_as_single_primary_action(qtbot: QtBot) -> None:
    widget = panel(
        selected_items=lambda: (
            SourceItem("aaaaaaaaaaa", "A", position=0),
            SourceItem("bbbbbbbbbbb", "B", position=1),
        ),
        enqueue_media_batch=lambda *_args: None,
    )
    qtbot.addWidget(widget)
    widget._apply_controls()

    assert widget.enqueue_button.property("primary") is True
    assert widget.enqueue_button.text() == "Adicionar 2 itens à fila"
    assert widget.enqueue_button.isEnabled()
    assert not hasattr(widget, "start_button")
    assert not hasattr(widget, "batch_button")
    assert not hasattr(widget, "start_individual")
    assert not hasattr(widget, "start_batch")
    assert not hasattr(widget, "enqueue_batch_button")
    assert not widget.cancel_button.isVisible()


def test_mp3_options_are_disabled_while_mp3_is_not_selected(qtbot: QtBot) -> None:
    widget = panel()
    qtbot.addWidget(widget)

    assert not widget.mp3_checkbox.isChecked()
    assert not widget.bitrate_combo.isEnabled()
    assert not widget.cover_checkbox.isEnabled()


def test_mp3_options_are_enabled_immediately_when_mp3_is_selected(qtbot: QtBot) -> None:
    widget = panel()
    qtbot.addWidget(widget)

    widget.mp3_checkbox.setChecked(True)

    assert widget.bitrate_combo.isEnabled()
    assert widget.cover_checkbox.isEnabled()


def test_mp3_toggle_preserves_bitrate_and_cover_choices(qtbot: QtBot) -> None:
    widget = panel()
    qtbot.addWidget(widget)
    widget.mp3_checkbox.setChecked(True)
    widget.bitrate_combo.setCurrentIndex(widget.bitrate_combo.findData(MP3Bitrate.KBPS_320))
    widget.cover_checkbox.setChecked(False)

    widget.mp3_checkbox.setChecked(False)

    assert not widget.bitrate_combo.isEnabled()
    assert not widget.cover_checkbox.isEnabled()
    assert widget.bitrate_combo.currentData() is MP3Bitrate.KBPS_320
    assert not widget.cover_checkbox.isChecked()

    widget.mp3_checkbox.setChecked(True)

    assert widget.bitrate_combo.isEnabled()
    assert widget.cover_checkbox.isEnabled()
    assert widget.bitrate_combo.currentData() is MP3Bitrate.KBPS_320
    assert not widget.cover_checkbox.isChecked()


def test_latest_video_context_replaces_busy_discovery_result(qtbot: QtBot) -> None:
    started = threading.Event()
    release = threading.Event()

    def discover(_video_id: str) -> tuple[MediaFormat, ...]:
        started.set()
        release.wait(2)
        return FORMATS

    widget = panel(discover_formats=discover, cancel=release.set)
    qtbot.addWidget(widget)
    set_video(widget)
    widget.start_discovery()
    assert started.wait(1)

    widget.set_video(VideoMetadata("bbbbbbbbbbb", "Novo", duration_seconds=10))
    qtbot.waitUntil(lambda: not widget.is_busy(), timeout=2_000)

    assert widget._video is not None and widget._video.video_id == "bbbbbbbbbbb"
    assert widget._formats == ()
    assert "Novo" in widget.video_label.text()


def test_individual_media_is_persisted_to_queue_only_after_explicit_action(
    qtbot: QtBot,
) -> None:
    enqueued: list[tuple[MediaMetadata, VideoOutputPlan | None, MP3Profile | None, bool]] = []

    def enqueue(
        media: MediaMetadata,
        video: VideoOutputPlan | None,
        mp3: MP3Profile | None,
        confirmed: bool,
    ) -> None:
        enqueued.append((media, video, mp3, confirmed))

    widget = panel(enqueue_media=enqueue)
    qtbot.addWidget(widget)
    set_video(widget)
    assert enqueued == []

    click(qtbot, widget.discover_button)
    qtbot.waitUntil(lambda: widget.state is MediaPanelState.READY)
    qtbot.waitUntil(lambda: widget._thread is None)
    click(qtbot, widget.enqueue_button)

    qtbot.waitUntil(lambda: len(enqueued) == 1)
    assert len(enqueued) == 1
    metadata, selected_plan, mp3, confirmed = enqueued[0]
    assert metadata.video_id == "abcdefghijk"
    assert selected_plan is not None and selected_plan.video_format_id == "137"
    assert mp3 is None
    assert confirmed
    assert "persistido" in widget.status_label.text()


def test_selected_media_batch_enqueues_one_job_per_item_asynchronously(
    qtbot: QtBot, monkeypatch: Any
) -> None:
    items = (
        SourceItem("aaaaaaaaaaa", "A", position=0),
        SourceItem("bbbbbbbbbbb", "B", position=1),
    )
    enqueued: list[
        tuple[tuple[SourceItem, ...], VideoProfileRequest | None, MP3Profile | None, bool]
    ] = []

    def enqueue_batch(
        selected: Sequence[SourceItem],
        request: VideoProfileRequest | None,
        mp3: MP3Profile | None,
        confirmed: bool,
    ) -> None:
        enqueued.append((tuple(selected), request, mp3, confirmed))

    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    widget = panel(
        selected_items=lambda: items,
        enqueue_media_batch=enqueue_batch,
    )
    qtbot.addWidget(widget)

    click(qtbot, widget.enqueue_button)

    qtbot.waitUntil(lambda: len(enqueued) == 1)
    assert len(enqueued) == 1
    assert enqueued[0][0] == items
    assert enqueued[0][1] is not None
    assert enqueued[0][2] is None
    assert enqueued[0][3]
    assert widget._thread is None
    assert "2 Job(s)" in widget.status_label.text()


def test_enqueue_future_failure_is_reported_without_blocking_gui(qtbot: QtBot) -> None:
    future: Future[object] = Future()
    widget = panel(
        enqueue_media_batch=lambda *_args: future,
        selected_items=lambda: (SourceItem("aaaaaaaaaaa", "A", position=0),),
    )
    qtbot.addWidget(widget)
    widget.video_checkbox.setChecked(False)
    widget.mp3_checkbox.setChecked(True)
    click(qtbot, widget.enqueue_button)
    assert widget._submission.running
    widget.setWindowTitle("GUI responsiva")
    assert widget.windowTitle() == "GUI responsiva"
    future.set_exception(RuntimeError("falha controlada"))
    qtbot.waitUntil(lambda: not widget._submission.running)
    assert "Não foi possível" in widget.status_label.text()


def test_close_during_enqueue_waits_asynchronously(qtbot: QtBot) -> None:
    release = threading.Event()

    def enqueue(*_args: object) -> object:
        release.wait(2)
        return object()

    widget = panel(
        enqueue_media_batch=enqueue,
        selected_items=lambda: (SourceItem("aaaaaaaaaaa", "A", position=0),),
    )
    qtbot.addWidget(widget)
    widget.video_checkbox.setChecked(False)
    widget.mp3_checkbox.setChecked(True)
    widget.show()
    click(qtbot, widget.enqueue_button)
    qtbot.waitUntil(lambda: widget._submission.running)
    widget.close()
    assert widget.isVisible()
    release.set()
    qtbot.waitUntil(lambda: not widget.isVisible())


def test_format_discovery_runs_off_the_qt_thread(qtbot: QtBot) -> None:
    threads: list[int] = []

    def discover(video_id: str) -> tuple[MediaFormat, ...]:
        threads.append(threading.get_ident())
        return FORMATS

    widget = panel(discover_formats=discover)
    qtbot.addWidget(widget)
    set_video(widget)

    click(qtbot, widget.discover_button)

    qtbot.waitUntil(lambda: widget.state is MediaPanelState.READY)
    qtbot.waitUntil(lambda: widget._thread is None)
    assert threads[0] != threading.get_ident()


def test_real_option_label_shows_resolution_fps_codec_container_and_estimate(
    qtbot: QtBot,
) -> None:
    widget = panel()
    qtbot.addWidget(widget)
    set_video(widget)

    click(qtbot, widget.discover_button)

    qtbot.waitUntil(lambda: widget.state is MediaPanelState.READY)
    qtbot.waitUntil(lambda: widget._thread is None)
    label = " ".join(
        widget.profile_combo.itemText(index) for index in range(widget.profile_combo.count())
    )
    assert "1080p" in label
    assert "60 FPS" in label
    assert "H.264" in label
    assert "MP4" in label
    assert "estimado" in label


def test_320_kbps_selection_shows_source_quality_warning(qtbot: QtBot) -> None:
    widget = panel()
    qtbot.addWidget(widget)
    widget.mp3_checkbox.setChecked(True)
    widget.bitrate_combo.setCurrentIndex(widget.bitrate_combo.findData(MP3Bitrate.KBPS_320))

    assert "não melhora" in widget.warning_label.text()


def test_mp3_only_selection_is_submitted_to_queue(qtbot: QtBot) -> None:
    calls: list[tuple[MediaMetadata, VideoOutputPlan | None, MP3Profile | None, bool]] = []
    widget = panel(enqueue_media=lambda *args: calls.append(args))
    qtbot.addWidget(widget)
    set_video(widget)
    widget.video_checkbox.setChecked(False)
    widget.mp3_checkbox.setChecked(True)
    widget.bitrate_combo.setCurrentIndex(widget.bitrate_combo.findData(MP3Bitrate.KBPS_256))
    widget.cover_checkbox.setChecked(False)

    click(qtbot, widget.enqueue_button)

    qtbot.waitUntil(lambda: bool(calls))
    assert calls[0][1] is None
    assert calls[0][2] == MP3Profile(MP3Bitrate.KBPS_256, embed_thumbnail=False)


def test_m3_ten_thousand_items_remain_lazy_until_batch_start(qtbot: QtBot) -> None:
    discoveries: list[str] = []
    selected = tuple(SourceItem(f"v{index:010d}", f"Video {index}") for index in range(10_000))

    def discover(video_id: str) -> tuple[MediaFormat, ...]:
        discoveries.append(video_id)
        return FORMATS

    widget = panel(
        selected_items=lambda: selected,
        discover_formats=discover,
    )
    qtbot.addWidget(widget)

    widget.show()
    qtbot.wait(10)

    assert discoveries == []
    assert widget.findChildren(QWidget) and len(widget.findChildren(QWidget)) < 100


def test_enqueue_is_gated_by_review_confirmation(qtbot: QtBot, monkeypatch: Any) -> None:
    calls: list[object] = []
    widget = panel(enqueue_media=lambda *args: calls.append(args))
    qtbot.addWidget(widget)
    set_video(widget)
    widget.video_checkbox.setChecked(False)
    widget.mp3_checkbox.setChecked(True)

    monkeypatch.setattr(media_panel_module, "confirm_review", lambda *a, **kw: False)
    click(qtbot, widget.enqueue_button)
    qtbot.wait(50)
    assert calls == []

    monkeypatch.setattr(media_panel_module, "confirm_review", lambda *a, **kw: True)
    click(qtbot, widget.enqueue_button)
    qtbot.waitUntil(lambda: bool(calls))
    assert len(calls) == 1


def test_individual_media_freezes_review_intent_before_enqueue(qtbot: QtBot) -> None:
    reviews: list[ReviewIntent] = []
    widget = panel(enqueue_review=lambda review: reviews.append(review))
    qtbot.addWidget(widget)
    set_video(widget)
    widget.start_discovery()
    qtbot.waitUntil(lambda: widget.state is MediaPanelState.READY)

    widget.enqueue_individual()
    qtbot.waitUntil(lambda: bool(reviews))

    assert reviews[0].items[0].video_plan is not None
    assert reviews[0].items[0].video_formats
    assert reviews[0].source.external_id == "abcdefghijk"

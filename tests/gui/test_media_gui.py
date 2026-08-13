from __future__ import annotations

import threading
import time
from collections.abc import Sequence
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget
from pytestqt.qtbot import QtBot

from noxflow.application.format_planner import FormatPlanner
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
from noxflow.presentation.media_panel import MediaPanel, MediaPanelState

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
        generate_video=kwargs.get(
            "generate_video", lambda metadata, plan, confirmed: Path("video.mp4")
        ),  # type: ignore[arg-type]
        generate_mp3=kwargs.get("generate_mp3", lambda metadata, profile: Path("audio.mp3")),  # type: ignore[arg-type]
        cancel=kwargs.get("cancel", lambda: None),  # type: ignore[arg-type]
        prepare=kwargs.get("prepare", lambda: None),  # type: ignore[arg-type]
        selected_items=kwargs.get("selected_items", lambda: ()),  # type: ignore[arg-type]
        enqueue_media=kwargs.get("enqueue_media"),  # type: ignore[arg-type]
        enqueue_media_batch=kwargs.get("enqueue_media_batch"),  # type: ignore[arg-type]
    )


def set_video(value: MediaPanel) -> None:
    value.set_video(VideoMetadata("abcdefghijk", "Título", duration_seconds=30))


def test_media_options_default_to_mp3_192_and_cover_on(qtbot: QtBot) -> None:
    widget = panel()
    qtbot.addWidget(widget)

    assert widget.bitrate_combo.currentData() is MP3Bitrate.KBPS_192
    assert widget.cover_checkbox.isChecked()
    assert widget.video_checkbox.isChecked()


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

    click(qtbot, widget.enqueue_batch_button)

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
    click(qtbot, widget.enqueue_batch_button)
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
    click(qtbot, widget.enqueue_batch_button)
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


def test_mp3_generation_passes_selected_bitrate_and_cover_setting(qtbot: QtBot) -> None:
    profiles: list[MP3Profile] = []

    def generate(metadata: MediaMetadata, profile: MP3Profile) -> Path:
        profiles.append(profile)
        return Path("audio.mp3")

    widget = panel(generate_mp3=generate)
    qtbot.addWidget(widget)
    set_video(widget)
    widget.video_checkbox.setChecked(False)
    widget.mp3_checkbox.setChecked(True)
    widget.bitrate_combo.setCurrentIndex(widget.bitrate_combo.findData(MP3Bitrate.KBPS_256))
    widget.cover_checkbox.setChecked(False)

    click(qtbot, widget.start_button)

    qtbot.waitUntil(lambda: widget.state is MediaPanelState.COMPLETED)
    assert profiles == [MP3Profile(MP3Bitrate.KBPS_256, embed_thumbnail=False)]


def test_transcode_requires_visible_confirmation_before_generation(
    qtbot: QtBot, monkeypatch: Any
) -> None:
    formats = (
        MediaFormat("vp9", "webm", height=1080, video_codec="vp9"),
        MediaFormat("aac", "m4a", audio_codec="aac"),
    )
    confirmations: list[bool] = []

    def generate(metadata: MediaMetadata, plan: VideoOutputPlan, confirmed: bool) -> Path:
        confirmations.append(confirmed)
        return Path("video.mp4")

    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    widget = panel(discover_formats=lambda video_id: formats, generate_video=generate)
    qtbot.addWidget(widget)
    set_video(widget)
    click(qtbot, widget.discover_button)
    qtbot.waitUntil(lambda: widget.state is MediaPanelState.READY)

    click(qtbot, widget.start_button)

    qtbot.waitUntil(lambda: widget.state is MediaPanelState.COMPLETED)
    assert confirmations == [True]


def test_cancellation_is_responsive_and_ignores_late_callback(qtbot: QtBot) -> None:
    release = threading.Event()
    cancellations: list[bool] = []

    def generate(metadata: MediaMetadata, profile: MP3Profile) -> Path:
        release.wait(timeout=2)
        return Path("late.mp3")

    def cancel() -> None:
        cancellations.append(True)
        release.set()

    widget = panel(generate_mp3=generate, cancel=cancel)
    qtbot.addWidget(widget)
    set_video(widget)
    widget.video_checkbox.setChecked(False)
    widget.mp3_checkbox.setChecked(True)
    click(qtbot, widget.start_button)
    qtbot.waitUntil(lambda: widget.state is MediaPanelState.PROCESSING)

    started = time.monotonic()
    click(qtbot, widget.cancel_button)

    assert time.monotonic() - started < 0.25
    qtbot.waitUntil(lambda: widget.state is MediaPanelState.CANCELLED)
    assert cancellations == [True]
    assert "late.mp3" not in widget.results.toPlainText()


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


def test_typed_result_error_is_shown_instead_of_object_repr(qtbot: QtBot) -> None:
    from noxflow.domain.media import MediaError, MediaErrorCode

    failure = SimpleNamespace(
        relative_path=None,
        error=MediaError(MediaErrorCode.DOWNLOAD_FAILED, "Falha externa controlada."),
    )
    widget = panel(generate_mp3=lambda metadata, profile: failure)
    qtbot.addWidget(widget)
    set_video(widget)
    widget.video_checkbox.setChecked(False)
    widget.mp3_checkbox.setChecked(True)

    click(qtbot, widget.start_button)

    qtbot.waitUntil(lambda: widget.state is MediaPanelState.COMPLETED)
    assert "Falha externa controlada." in widget.results.toPlainText()

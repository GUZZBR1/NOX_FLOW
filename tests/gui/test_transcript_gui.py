from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from noxflow.application.source_analysis import SourceAnalysis
from noxflow.application.transcripts import (
    BatchTranscriptPolicy,
    TranscriptResult,
    TranscriptResultState,
    TranscriptService,
)
from noxflow.domain.selection import SelectionModel
from noxflow.domain.source import SourceItem, SourceRef
from noxflow.domain.transcript import SubtitleTrack, TrackType, TranscriptFormat
from noxflow.presentation.main_window import MainWindow
from noxflow.presentation.transcript_panel import TranscriptPanel, TranscriptPanelState

VIDEO_A = "aaaaaaaaaaa"
VIDEO_B = "bbbbbbbbbbb"


def _track(language: str = "pt-BR", kind: TrackType = TrackType.MANUAL) -> SubtitleTrack:
    return SubtitleTrack(
        VIDEO_A,
        language,
        "Português (Brasil)" if language == "pt-BR" else "English",
        kind,
        "vtt",
        f"https://www.youtube.com/watch?v={VIDEO_A}",
    )


def _click(qtbot: QtBot, widget: QWidget) -> None:
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]


def test_panel_exposes_all_formats_and_four_explicit_batch_track_policies(
    qtbot: QtBot,
) -> None:
    panel = TranscriptPanel(discover=lambda _video, _title: (), generate=lambda *_args: None)
    qtbot.addWidget(panel)

    assert [
        TranscriptFormat(panel.format_combo.itemData(index))
        for index in range(panel.format_combo.count())
    ] == [
        TranscriptFormat.TXT,
        TranscriptFormat.MARKDOWN,
        TranscriptFormat.SRT,
        TranscriptFormat.VTT,
        TranscriptFormat.JSON,
    ]
    assert [
        panel.batch_track_policy.itemData(index)
        for index in range(panel.batch_track_policy.count())
    ] == [
        (TrackType.MANUAL, True),
        (TrackType.MANUAL, False),
        (TrackType.AUTOMATIC, True),
        (TrackType.AUTOMATIC, False),
    ]
    assert "vazio" in panel.batch_language_input.placeholderText()


def test_transcript_is_enqueued_only_after_explicit_user_action(qtbot: QtBot) -> None:
    enqueued: list[tuple[str, str, SubtitleTrack, TranscriptFormat]] = []

    def enqueue(
        video_id: str,
        title: str,
        track: SubtitleTrack,
        output_format: TranscriptFormat,
    ) -> None:
        enqueued.append((video_id, title, track, output_format))

    panel = TranscriptPanel(
        discover=lambda _video, _title: (_track(),),
        generate=lambda *_args: None,
        enqueue_transcript=enqueue,
    )
    qtbot.addWidget(panel)
    panel.set_video_context(VIDEO_A, "Título")
    assert enqueued == []
    _click(qtbot, panel.discover_button)
    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)

    _click(qtbot, panel.enqueue_button)

    qtbot.waitUntil(lambda: len(enqueued) == 1)
    assert enqueued == [(VIDEO_A, "Título", _track(), TranscriptFormat.TXT)]
    assert "persistido" in panel.status_label.text()


def test_selected_transcript_batch_is_enqueued_asynchronously(qtbot: QtBot) -> None:
    items = (
        SourceItem(VIDEO_A, "A", position=0),
        SourceItem(VIDEO_B, "B", position=1),
    )
    enqueued: list[tuple[tuple[SourceItem, ...], BatchTranscriptPolicy]] = []

    def enqueue_batch(selected: Sequence[SourceItem], policy: BatchTranscriptPolicy) -> None:
        enqueued.append((tuple(selected), policy))

    panel = TranscriptPanel(
        discover=lambda _video, _title: (),
        generate=lambda *_args: None,
        selected_items=lambda: items,
        enqueue_transcript_batch=enqueue_batch,
    )
    qtbot.addWidget(panel)

    _click(qtbot, panel.enqueue_batch_button)

    qtbot.waitUntil(lambda: len(enqueued) == 1)
    assert len(enqueued) == 1
    assert enqueued[0][0] == items
    assert enqueued[0][1] == BatchTranscriptPolicy(
        TranscriptFormat.TXT, None, TrackType.MANUAL, True
    )
    assert panel._thread is None
    assert "2 Job(s)" in panel.status_label.text()


def test_discovery_runs_off_ui_thread_and_prefers_portuguese_manual(
    qtbot: QtBot,
) -> None:
    threads: list[int] = []
    tracks = (_track(kind=TrackType.AUTOMATIC), _track())

    def discover(video_id: str, title: str) -> tuple[SubtitleTrack, ...]:
        assert (video_id, title) == (VIDEO_A, "Título")
        threads.append(threading.get_ident())
        return tracks

    panel = TranscriptPanel(discover=discover, generate=lambda *_args: None)
    qtbot.addWidget(panel)
    panel.set_video_context(VIDEO_A, "Título")

    _click(qtbot, panel.discover_button)

    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)
    qtbot.waitUntil(lambda: panel._thread is None)
    assert threads == [threads[0]] and threads[0] != threading.get_ident()
    assert panel.track_combo.count() == 2
    assert "automática" in panel.track_combo.itemText(0)
    assert "manual" in panel.track_combo.itemText(1)
    assert panel.track_combo.currentData() == tracks[1]
    assert panel.generate_button.isEnabled()


def test_absent_portuguese_requires_explicit_track_choice(qtbot: QtBot) -> None:
    english = _track(language="en")
    panel = TranscriptPanel(
        discover=lambda _video, _title: (english,), generate=lambda *_args: None
    )
    qtbot.addWidget(panel)
    panel.set_video_context(VIDEO_A, "Title")

    _click(qtbot, panel.discover_button)

    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)
    qtbot.waitUntil(lambda: panel._thread is None)
    assert panel.track_combo.currentIndex() == -1
    assert not panel.generate_button.isEnabled()
    panel.track_combo.setCurrentIndex(0)
    assert panel.generate_button.isEnabled()


def test_explicit_automatic_track_and_format_are_sent_to_generation(
    qtbot: QtBot,
) -> None:
    manual = _track()
    automatic = _track(kind=TrackType.AUTOMATIC)
    calls: list[tuple[str, str, SubtitleTrack, TranscriptFormat]] = []

    def generate(
        video_id: str,
        title: str,
        track: SubtitleTrack,
        output_format: TranscriptFormat,
    ) -> TranscriptResult:
        calls.append((video_id, title, track, output_format))
        return TranscriptResult(
            video_id,
            title,
            TranscriptResultState.COMPLETED,
            track,
            output_format,
            Path("Transcricoes/pt-BR/result.json"),
        )

    panel = TranscriptPanel(
        discover=lambda _video, _title: (manual, automatic),
        generate=generate,
    )
    qtbot.addWidget(panel)
    panel.set_video_context(VIDEO_A, "Título")
    _click(qtbot, panel.discover_button)
    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)
    qtbot.waitUntil(lambda: panel._thread is None)
    panel.track_combo.setCurrentIndex(1)
    panel.format_combo.setCurrentIndex(4)

    _click(qtbot, panel.generate_button)

    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.COMPLETED)
    assert calls == [(VIDEO_A, "Título", automatic, TranscriptFormat.JSON)]
    assert "result.json" in panel.results.toPlainText()


def test_batch_passes_m3_selection_and_explicit_language_type_policy(
    qtbot: QtBot,
) -> None:
    selected = (SourceItem(VIDEO_A, "A"), SourceItem(VIDEO_B, "B"))
    calls: list[
        tuple[
            tuple[tuple[str, str], ...],
            BatchTranscriptPolicy,
        ]
    ] = []

    def generate_batch(
        videos: Sequence[tuple[str, str]],
        policy: BatchTranscriptPolicy,
        on_result: Callable[[TranscriptResult, int, int], None],
    ) -> tuple[TranscriptResult, ...]:
        calls.append((tuple(videos), policy))
        results = tuple(
            TranscriptResult(
                video_id,
                title,
                TranscriptResultState.COMPLETED,
                format=policy.format,
                relative_path=Path(f"Transcricoes/en/{video_id}.vtt"),
            )
            for video_id, title in videos
        )
        for index, result in enumerate(results, start=1):
            on_result(result, index, len(results))
        return results

    panel = TranscriptPanel(
        discover=lambda _video, _title: (),
        generate=lambda *_args: None,
        generate_batch=generate_batch,
        selected_items=lambda: selected,
    )
    qtbot.addWidget(panel)
    panel.batch_language_input.setText(" en ")
    panel.batch_track_policy.setCurrentIndex(3)
    panel.format_combo.setCurrentIndex(3)

    _click(qtbot, panel.batch_button)

    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.COMPLETED)
    videos, policy = calls[0]
    assert videos == ((VIDEO_A, "A"), (VIDEO_B, "B"))
    assert policy == BatchTranscriptPolicy(
        TranscriptFormat.VTT,
        language_code="en",
        preferred_track_type=TrackType.AUTOMATIC,
        allow_same_language_type_fallback=False,
    )
    assert panel.progress.value() == 2
    assert "A:" in panel.results.toPlainText() and "B:" in panel.results.toPlainText()


def test_batch_without_selection_fails_locally_without_starting_worker(
    qtbot: QtBot,
) -> None:
    panel = TranscriptPanel(
        discover=lambda _video, _title: (),
        generate=lambda *_args: None,
        selected_items=lambda: (),
    )
    qtbot.addWidget(panel)

    _click(qtbot, panel.batch_button)

    assert panel.state is TranscriptPanelState.FAILED
    assert "Não há vídeos selecionados" in panel.status_label.text()
    assert panel._thread is None


def test_cancel_discards_late_discovery_and_allows_new_operation(qtbot: QtBot) -> None:
    release = threading.Event()
    cancels: list[int] = []
    completed: list[object] = []

    def discover(_video: str, _title: str) -> tuple[SubtitleTrack, ...]:
        release.wait(2)
        return (_track(),)

    def cancel() -> None:
        cancels.append(1)
        release.set()

    panel = TranscriptPanel(discover=discover, generate=lambda *_args: None, cancel=cancel)
    panel.discovery_completed.connect(completed.append)
    qtbot.addWidget(panel)
    panel.set_video_context(VIDEO_A, "Título")
    _click(qtbot, panel.discover_button)
    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.DISCOVERING)

    _click(qtbot, panel.cancel_button)
    panel.cancel_operation()

    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.CANCELLED)
    assert cancels == [1]
    assert completed == []
    panel.clear_operation()
    assert panel.state is TranscriptPanelState.IDLE
    assert panel.discover_button.isEnabled()


def test_close_while_generating_is_responsive_and_suppresses_late_completion(
    qtbot: QtBot,
) -> None:
    release = threading.Event()
    completed: list[object] = []

    def discover(_video: str, _title: str) -> tuple[SubtitleTrack, ...]:
        return (_track(),)

    def generate(*_args: object) -> TranscriptResult:
        release.wait(2)
        return TranscriptResult(VIDEO_A, "Título", TranscriptResultState.COMPLETED)

    panel = TranscriptPanel(discover=discover, generate=generate, cancel=release.set)
    panel.generation_completed.connect(completed.append)
    qtbot.addWidget(panel)
    panel.show()
    panel.set_video_context(VIDEO_A, "Título")
    _click(qtbot, panel.discover_button)
    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)
    qtbot.waitUntil(lambda: panel._thread is None)
    _click(qtbot, panel.generate_button)
    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.GENERATING)

    started = time.monotonic()
    panel.close()

    assert time.monotonic() - started < 0.2
    assert release.is_set()
    qtbot.waitUntil(lambda: panel._thread is None)
    qtbot.waitUntil(lambda: not panel.isVisible())
    assert completed == []


class EmptySourcePort:
    def prepare(self) -> None:
        pass

    def cancel(self) -> None:
        pass

    def analyze(
        self,
        source: SourceRef,
        *,
        on_item: Callable[[SourceItem], None],
        is_cancelled: Callable[[], bool],
    ) -> None:
        del source, on_item, is_cancelled


class FakeTranscriptFacade:
    def __init__(self) -> None:
        self.batch_calls: list[tuple[tuple[tuple[str, str], ...], BatchTranscriptPolicy]] = []

    def prepare(self) -> None:
        pass

    def cancel(self) -> None:
        pass

    def discover(self, video_id: str, title: str) -> object:
        del video_id, title
        return SimpleNamespace(tracks=(_track(),))

    def generate(
        self,
        track: SubtitleTrack,
        title: str,
        output_format: TranscriptFormat,
    ) -> TranscriptResult:
        return TranscriptResult(
            track.video_id,
            title,
            TranscriptResultState.COMPLETED,
            track,
            output_format,
        )

    def generate_batch(
        self,
        videos: tuple[tuple[str, str], ...],
        policy: BatchTranscriptPolicy,
        *,
        on_result: Callable[[TranscriptResult, int, int], None] | None = None,
    ) -> tuple[TranscriptResult, ...]:
        self.batch_calls.append((tuple(videos), policy))
        results = tuple(
            TranscriptResult(video_id, title, TranscriptResultState.COMPLETED)
            for video_id, title in videos
        )
        if on_result is not None:
            for index, result in enumerate(results, start=1):
                on_result(result, index, len(results))
        return results


def test_main_window_wires_selected_m3_items_to_transcript_batch(qtbot: QtBot) -> None:
    selection = SelectionModel()
    source = SourceAnalysis(EmptySourcePort())
    facade = FakeTranscriptFacade()
    window = MainWindow(
        lambda: cast(Any, None),
        lambda: None,
        source_analysis=source,
        selection_model=selection,
        transcripts=cast(TranscriptService, facade),
    )
    qtbot.addWidget(window)
    assert window.source_analysis is not None
    assert window.transcript_panel is not None
    items = (SourceItem(VIDEO_A, "A"), SourceItem(VIDEO_B, "B"))
    window.source_analysis._table_model.append_items(items)
    selection.set_selected(VIDEO_B, True)

    _click(qtbot, window.transcript_panel.batch_button)

    qtbot.waitUntil(lambda: bool(facade.batch_calls))
    qtbot.waitUntil(
        lambda: window.transcript_panel is not None and not window.transcript_panel._is_running()
    )
    assert facade.batch_calls[0][0] == ((VIDEO_B, "B"),)

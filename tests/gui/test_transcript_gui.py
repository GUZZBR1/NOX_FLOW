from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from types import SimpleNamespace
from typing import Any, cast

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from noxflow.application.review_intent import ReviewIntent
from noxflow.application.source_analysis import SourceAnalysis
from noxflow.application.transcripts import BatchTranscriptPolicy, TranscriptService
from noxflow.domain.selection import SelectionModel
from noxflow.domain.source import SourceItem, SourceRef
from noxflow.domain.transcript import SubtitleTrack, TrackType, TranscriptFormat
from noxflow.presentation import output_selector as output_selector_module
from noxflow.presentation import transcript_panel as transcript_panel_module
from noxflow.presentation.main_window import MainWindow
from noxflow.presentation.transcript_panel import TranscriptPanel, TranscriptPanelState

# Every enqueue action now opens a blocking review confirmation first (see
# ``noxflow.presentation.review_dialog``). Tests below exercise submission
# behavior, not the confirmation dialog itself, so auto-accept it here; the
# gate is verified explicitly in ``test_enqueue_is_gated_by_review_confirmation``.


@pytest.fixture(autouse=True)
def _auto_confirm_review(monkeypatch: Any) -> None:
    monkeypatch.setattr(transcript_panel_module, "confirm_review", lambda *args, **kwargs: True)
    monkeypatch.setattr(output_selector_module, "confirm_review", lambda *args, **kwargs: True)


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
    panel = TranscriptPanel(discover=lambda _video, _title: ())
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


def test_m72_exposes_clear_labels_dynamic_languages_and_one_primary_action(
    qtbot: QtBot,
) -> None:
    panel = TranscriptPanel(
        discover=lambda _video, _title: (_track(), _track(language="en")),
        enqueue_transcript=lambda *_args: None,
    )
    qtbot.addWidget(panel)
    panel.set_video_context(VIDEO_A, "Título")

    _click(qtbot, panel.discover_button)
    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)

    assert panel.track_combo.accessibleName() == "Idioma e faixa de legenda disponível"
    assert panel.language_combo.accessibleName() == "Idioma da legenda"
    assert panel.language_combo.findData("pt-BR") >= 0
    assert panel.language_combo.findData("en") >= 0
    assert panel.language_combo.findData("__all__") >= 0
    assert panel.enqueue_button.property("primary") is True
    assert panel.enqueue_button.text() == "Adicionar à fila"
    assert not hasattr(panel, "generate_button")
    assert not hasattr(panel, "batch_button")
    assert not hasattr(panel, "start_generation")
    assert not hasattr(panel, "start_batch")
    assert not hasattr(panel, "enqueue_batch_button")
    assert not panel.cancel_button.isVisible()


def test_m72_preserves_configured_batch_language_during_individual_discovery(
    qtbot: QtBot,
) -> None:
    panel = TranscriptPanel(discover=lambda _video, _title: (_track(),))
    qtbot.addWidget(panel)
    panel.batch_language_input.setText("en")
    panel.set_video_context(VIDEO_A, "Título")

    _click(qtbot, panel.discover_button)
    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)

    assert panel.language_combo.currentData() == "en"
    assert "indisponível neste vídeo" in panel.language_combo.currentText()


def test_m72_primary_action_uses_current_selection_and_all_languages(qtbot: QtBot) -> None:
    selected = (SourceItem(VIDEO_A, "A"), SourceItem(VIDEO_B, "B"))
    calls: list[tuple[tuple[SourceItem, ...], BatchTranscriptPolicy]] = []
    panel = TranscriptPanel(
        discover=lambda _video, _title: (),
        selected_items=lambda: selected,
        enqueue_transcript_batch=lambda items, policy: calls.append((tuple(items), policy)),
    )
    qtbot.addWidget(panel)
    panel.language_combo.setCurrentIndex(panel.language_combo.findData("__all__"))
    panel._apply_controls()

    assert panel.enqueue_button.text() == "Adicionar 2 itens à fila"
    assert panel.enqueue_button.isEnabled()
    _click(qtbot, panel.enqueue_button)

    qtbot.waitUntil(lambda: bool(calls))
    assert calls[0][0] == selected
    assert calls[0][1].language_mode.value == "all"


def test_latest_video_context_replaces_busy_transcript_discovery(qtbot: QtBot) -> None:
    started = threading.Event()
    release = threading.Event()

    def discover(_video_id: str, _title: str) -> tuple[SubtitleTrack, ...]:
        started.set()
        release.wait(2)
        return (_track(),)

    panel = TranscriptPanel(discover=discover, cancel=release.set)
    qtbot.addWidget(panel)
    panel.set_video_context(VIDEO_A, "Antigo")
    panel.start_discovery()
    assert started.wait(1)

    panel.set_video_context(VIDEO_B, "Novo")
    qtbot.waitUntil(lambda: not panel.is_busy(), timeout=2_000)

    assert panel._video == (VIDEO_B, "Novo")
    assert panel._tracks == ()
    assert "Novo" in panel.video_label.text()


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
        selected_items=lambda: items,
        enqueue_transcript_batch=enqueue_batch,
    )
    qtbot.addWidget(panel)

    _click(qtbot, panel.enqueue_button)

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

    panel = TranscriptPanel(discover=discover)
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


def test_absent_portuguese_requires_explicit_track_choice(qtbot: QtBot) -> None:
    english = _track(language="en")
    panel = TranscriptPanel(discover=lambda _video, _title: (english,))
    qtbot.addWidget(panel)
    panel.set_video_context(VIDEO_A, "Title")

    _click(qtbot, panel.discover_button)

    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)
    qtbot.waitUntil(lambda: panel._thread is None)
    assert panel.track_combo.currentIndex() == -1
    panel.track_combo.setCurrentIndex(0)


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

    panel = TranscriptPanel(discover=discover, cancel=cancel)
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
    def prepare(self) -> None:
        pass

    def cancel(self) -> None:
        pass

    def discover(self, video_id: str, title: str) -> object:
        del video_id, title
        return SimpleNamespace(tracks=(_track(),))


def test_main_window_wires_selected_m3_items_to_transcript_batch(qtbot: QtBot) -> None:
    selection = SelectionModel()
    source = SourceAnalysis(EmptySourcePort())
    facade = FakeTranscriptFacade()
    batch_calls: list[tuple[tuple[SourceItem, ...], BatchTranscriptPolicy]] = []
    window = MainWindow(
        lambda: cast(Any, None),
        lambda: None,
        source_analysis=source,
        selection_model=selection,
        transcripts=cast(TranscriptService, facade),
        enqueue_transcript_batch=lambda items, policy: batch_calls.append((tuple(items), policy)),
    )
    qtbot.addWidget(window)
    assert window.source_analysis is not None
    selector = window.source_analysis.output_selector
    assert selector is not None
    items = (SourceItem(VIDEO_A, "A"), SourceItem(VIDEO_B, "B"))
    window.source_analysis._table_model.append_items(items)
    selection.set_selected(VIDEO_B, True)
    selector.subtitle_checkbox.setChecked(True)

    _click(qtbot, selector.enqueue_button)

    qtbot.waitUntil(lambda: bool(batch_calls))
    qtbot.waitUntil(lambda: not selector.is_busy())
    assert batch_calls[0][0] == (SourceItem(VIDEO_B, "B"),)


def test_enqueue_is_gated_by_review_confirmation(qtbot: QtBot, monkeypatch: Any) -> None:
    enqueued: list[object] = []
    panel = TranscriptPanel(
        discover=lambda _video, _title: (_track(),),
        enqueue_transcript=lambda *args: enqueued.append(args),
    )
    qtbot.addWidget(panel)
    panel.set_video_context(VIDEO_A, "Título")
    _click(qtbot, panel.discover_button)
    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)

    monkeypatch.setattr(transcript_panel_module, "confirm_review", lambda *a, **kw: False)
    _click(qtbot, panel.enqueue_button)
    qtbot.wait(50)
    assert enqueued == []

    monkeypatch.setattr(transcript_panel_module, "confirm_review", lambda *a, **kw: True)
    _click(qtbot, panel.enqueue_button)
    qtbot.waitUntil(lambda: bool(enqueued))
    assert len(enqueued) == 1


def test_individual_transcript_freezes_review_intent_before_enqueue(qtbot: QtBot) -> None:
    reviews: list[ReviewIntent] = []
    panel = TranscriptPanel(
        discover=lambda _video, _title: (_track(),),
        enqueue_review=lambda review: reviews.append(review),
    )
    qtbot.addWidget(panel)
    panel.set_video_context(VIDEO_A, "Título")
    panel.start_discovery()
    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)

    panel.enqueue_individual()
    qtbot.waitUntil(lambda: bool(reviews))

    assert reviews[0].items[0].transcript_outputs[0].track == _track()
    assert reviews[0].source.external_id == VIDEO_A

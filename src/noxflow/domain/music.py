"""Regras puras do módulo de música pedido por agentes de IA.

Nada aqui conhece yt-dlp, FFmpeg, SQLite ou Qt. O ranking é determinístico: o mesmo conjunto de
candidatos e a mesma busca produzem sempre a mesma ordem, com motivos explícitos para cada nota.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

from noxflow.domain.errors import NoxFlowError, ValidationError

MAX_QUERY_CHARS = 200
MAX_SEARCH_RESULTS = 25
MAX_ATTEMPTS = 5
MAX_TITLE_CHARS = 300
MAX_CHANNEL_CHARS = 200

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$", re.ASCII)
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_SEPARATORS = re.compile(r"[\W_]+")

_STOPWORDS = frozenset(
    {
        "a",
        "as",
        "da",
        "das",
        "de",
        "do",
        "dos",
        "e",
        "em",
        "feat",
        "ft",
        "o",
        "os",
        "por",
        "the",
        "um",
        "uma",
        "of",
        "and",
    }
)

# (phrases, penalty, label). A phrase only penalizes when the user did not ask for it.
_PENALTIES: tuple[tuple[tuple[str, ...], int, str], ...] = (
    (("ao vivo", "live"), 15, "versão ao vivo"),
    (("karaoke",), 20, "karaokê"),
    (("cover",), 15, "cover"),
    (("tutorial", "reaction", "reacao", "reagindo"), 25, "tutorial ou reação"),
    (("instrumental",), 10, "instrumental"),
    (("remix", "mashup"), 10, "remix ou mashup"),
    (
        ("slowed", "reverb", "sped up", "nightcore", "8d", "bass boosted"),
        10,
        "edição alterada",
    ),
)

_OFFICIAL_PHRASES = (
    "official audio",
    "audio oficial",
    "official video",
    "video oficial",
    "official music video",
)


class MusicSearchErrorCode(StrEnum):
    TOOL_MISSING = "tool_missing"
    NETWORK = "network"
    TIMEOUT = "timeout"
    PROCESS_FAILED = "process_failed"
    INVALID_RESPONSE = "invalid_response"
    OUTPUT_LIMIT = "output_limit"


class MusicSearchError(NoxFlowError):
    def __init__(
        self,
        code: MusicSearchErrorCode,
        user_message: str,
        *,
        technical_detail: str | None = None,
    ) -> None:
        super().__init__(user_message)
        self.code = code
        self.user_message = user_message
        self.technical_detail = technical_detail


@dataclass(frozen=True, slots=True)
class SongCandidate:
    """One video returned by a text search, before any media is downloaded."""

    video_id: str
    title: str
    channel: str | None
    duration_seconds: float | None
    position: int

    def __post_init__(self) -> None:
        if not _VIDEO_ID.fullmatch(self.video_id):
            raise ValidationError("ID de vídeo inválido na busca.")
        if not self.title.strip() or len(self.title) > MAX_TITLE_CHARS:
            raise ValidationError("Título inválido na busca.")
        if self.channel is not None and len(self.channel) > MAX_CHANNEL_CHARS:
            raise ValidationError("Canal inválido na busca.")
        if self.duration_seconds is not None and (
            isinstance(self.duration_seconds, bool)
            or not isfinite(self.duration_seconds)
            or self.duration_seconds < 0
        ):
            raise ValidationError("Duração inválida na busca.")
        if isinstance(self.position, bool) or self.position < 0:
            raise ValidationError("Posição inválida na busca.")

    @property
    def watch_url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


@dataclass(frozen=True, slots=True)
class RankedSong:
    candidate: SongCandidate
    score: int
    reasons: tuple[str, ...]


def normalize_query(raw: str) -> str:
    """Return a single-spaced query, rejecting control characters and empty or huge input."""

    if not isinstance(raw, str):
        raise ValidationError("Informe o nome da música em texto.")
    if _CONTROL_CHARS.search(raw):
        raise ValidationError("A busca contém caracteres de controle.")
    collapsed = " ".join(raw.split())
    if not collapsed:
        raise ValidationError("Informe o nome da música.")
    if len(collapsed) > MAX_QUERY_CHARS:
        raise ValidationError(f"A busca excede {MAX_QUERY_CHARS} caracteres.")
    return collapsed


def rank_song_candidates(
    query: str,
    candidates: Iterable[SongCandidate],
) -> tuple[RankedSong, ...]:
    """Order candidates for a song request, best first, with deterministic tie-breaks."""

    normalized_query = _normalized(normalize_query(query))
    terms = _significant_terms(normalized_query)
    padded_query = f" {normalized_query} "
    ranked = tuple(_score(candidate, terms, padded_query) for candidate in candidates)
    return tuple(
        sorted(
            ranked,
            key=lambda item: (-item.score, item.candidate.position, item.candidate.video_id),
        )
    )


def _score(candidate: SongCandidate, terms: tuple[str, ...], padded_query: str) -> RankedSong:
    title = _normalized(candidate.title)
    channel = _normalized(candidate.channel or "")
    padded_title = f" {title} "
    title_words = frozenset(title.split())
    channel_words = frozenset(channel.split())
    reasons: list[str] = []
    score = 0

    if terms:
        matched = sum(1 for term in terms if term in title_words or term in channel_words)
        score += (60 * matched) // len(terms)
        reasons.append(f"{matched} de {len(terms)} termos da busca encontrados")
        if channel_words.intersection(terms):
            score += 10
            reasons.append("canal relacionado à busca")

    if channel.endswith(" topic") or channel == "topic":
        score += 20
        reasons.append("canal de artista (Topic)")
    elif "vevo" in channel:
        score += 10
        reasons.append("canal VEVO")

    if _requested_absent_phrase(padded_title, padded_query, _OFFICIAL_PHRASES):
        score += 8
        reasons.append("versão oficial")

    for phrases, penalty, label in _PENALTIES:
        if _requested_absent_phrase(padded_title, padded_query, phrases):
            score -= penalty
            reasons.append(f"penalidade: {label}")

    score, reasons = _duration_adjustment(candidate.duration_seconds, score, reasons)
    return RankedSong(candidate=candidate, score=score, reasons=tuple(reasons))


def _duration_adjustment(
    seconds: float | None,
    score: int,
    reasons: list[str],
) -> tuple[int, list[str]]:
    if seconds is None:
        reasons.append("duração desconhecida")
        return score - 10, reasons
    if seconds < 60:
        reasons.append("muito curta para uma música")
        return score - 40, reasons
    if seconds <= 600:
        reasons.append("duração típica de música")
        return score + 10, reasons
    if seconds <= 900:
        return score, reasons
    if seconds <= 1800:
        reasons.append("longa para uma música")
        return score - 20, reasons
    reasons.append("mix ou gravação muito longa")
    return score - 50, reasons


def _requested_absent_phrase(
    padded_title: str,
    padded_query: str,
    phrases: tuple[str, ...],
) -> bool:
    return any(
        f" {phrase} " in padded_title and f" {phrase} " not in padded_query for phrase in phrases
    )


def _significant_terms(normalized_query: str) -> tuple[str, ...]:
    words = tuple(normalized_query.split())
    significant = tuple(word for word in words if word not in _STOPWORDS)
    chosen = significant or words
    return tuple(dict.fromkeys(chosen))


def _normalized(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return _SEPARATORS.sub(" ", without_marks.casefold()).strip()

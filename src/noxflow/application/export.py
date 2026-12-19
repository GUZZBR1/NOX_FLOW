"""Exportação de músicas baixadas para uma pasta de destino (ex.: pendrive).

O planejamento é puro: nomes, colisões e ordem são decididos aqui, sem I/O. A escrita fica atrás
da porta `ExportWriterPort`, para que o mesmo plano valha para pasta local e para um pendrive
acessado pelo Windows.

Regras:
- nome final = título limpo + `.mp3`, sem o `[ID]` do YouTube;
- `_` solto vira separador ` - `, espaços repetidos são colapsados;
- colisão de nome é comparada sem diferenciar maiúsculas (FAT32/NTFS) e recebe ` (n)`;
- nada existente é sobrescrito;
- a ordem segue a data de download (mais antigo primeiro), que é a ordem de cópia;
- IDs já exportados para o destino são pulados, a menos que `skip_ids` seja vazio.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

_ID_SUFFIX = re.compile(r"\s*\[([A-Za-z0-9_-]{11})\]\.mp3$")


@dataclass(frozen=True, slots=True)
class LocalSong:
    video_id: str
    path: Path
    size: int
    downloaded_at: float


@dataclass(frozen=True, slots=True)
class ExportItem:
    video_id: str
    source: Path
    target_name: str
    size: int


@dataclass(frozen=True, slots=True)
class ExportPlan:
    items: tuple[ExportItem, ...]
    skipped_ids: tuple[str, ...] = ()
    renamed: tuple[str, ...] = field(default=())


class ExportWriterPort(Protocol):
    def list_files(self) -> dict[str, int]:
        """Return existing file names in the destination mapped to their sizes."""

    def copy(self, items: Sequence[ExportItem]) -> dict[str, int]:
        """Copy without overwriting; return the destination size per copied file name."""


@dataclass(frozen=True, slots=True)
class ExportReport:
    planned: int
    copied: tuple[str, ...]
    failed: tuple[str, ...]
    skipped_ids: tuple[str, ...]
    renamed: tuple[str, ...]


def clean_title(file_name: str) -> str:
    """Return the human title of a downloaded file, without the YouTube id."""

    stem = _ID_SUFFIX.sub("", file_name)
    if stem == file_name and file_name.endswith(".mp3"):
        stem = file_name[:-4]
    # NoxFlow turns ":" into "_", so "Título: Sub" arrives as "Título_ Sub".
    title = re.sub(r"\s*_\s+", " - ", stem)
    title = re.sub(r"_\s*$", "", title)
    title = re.sub(r"\s+", " ", title).strip()
    return re.sub(r"\s*-\s*-\s*", "-", title)


def extract_video_id(file_name: str) -> str | None:
    match = _ID_SUFFIX.search(file_name)
    return match.group(1) if match else None


def plan_export(
    songs: Iterable[LocalSong],
    existing_names: Iterable[str],
    *,
    skip_ids: Iterable[str] = (),
) -> ExportPlan:
    taken = {name.casefold() for name in existing_names}
    skip = set(skip_ids)
    items: list[ExportItem] = []
    skipped: list[str] = []
    renamed: list[str] = []
    seen_ids: set[str] = set()
    for song in sorted(songs, key=lambda s: (s.downloaded_at, s.path.name)):
        if song.video_id in skip:
            skipped.append(song.video_id)
            continue
        if song.video_id in seen_ids:
            continue
        seen_ids.add(song.video_id)
        base = clean_title(song.path.name)
        target = f"{base}.mp3"
        if target.casefold() in taken:
            number = 2
            while f"{base} ({number}).mp3".casefold() in taken:
                number += 1
            target = f"{base} ({number}).mp3"
            renamed.append(target)
        taken.add(target.casefold())
        items.append(ExportItem(song.video_id, song.path, target, song.size))
    return ExportPlan(tuple(items), tuple(skipped), tuple(renamed))


def scan_local(root: Path) -> list[LocalSong]:
    """Find downloaded MP3s (named with a YouTube id) under the NoxFlow results folder."""

    songs: list[LocalSong] = []
    if not root.is_dir():
        return songs
    for path in root.rglob("*.mp3"):
        if path.is_symlink() or not path.is_file():
            continue
        video_id = extract_video_id(path.name)
        if video_id is None:
            continue
        stat = path.stat()
        songs.append(LocalSong(video_id, path, stat.st_size, stat.st_mtime))
    return songs


def verify_report(plan: ExportPlan, sizes_after: dict[str, int]) -> ExportReport:
    """Compare the copies against the plan: a copy counts only if its size matches the source."""

    copied: list[str] = []
    failed: list[str] = []
    for item in plan.items:
        got = sizes_after.get(item.target_name)
        if got is not None and got == item.size:
            copied.append(item.target_name)
        else:
            failed.append(item.target_name)
    return ExportReport(
        planned=len(plan.items),
        copied=tuple(copied),
        failed=tuple(failed),
        skipped_ids=plan.skipped_ids,
        renamed=plan.renamed,
    )

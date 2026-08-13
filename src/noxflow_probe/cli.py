from __future__ import annotations

import argparse
import io
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from noxflow_probe.diagnostics import collect_diagnostics
from noxflow_probe.errors import map_error
from noxflow_probe.media_probe import download_mp3, download_video
from noxflow_probe.metadata_probe import extract_info, list_formats, summarize_info
from noxflow_probe.subtitle_probe import download_subtitle, list_subtitles
from noxflow_probe.url_classifier import classify_url, confirm_kind
from noxflow_probe.validation import validate_file


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NoxFlow V1 - ferramenta temporaria da Etapa 0")
    parser.add_argument("--debug", action="store_true", help="mostra detalhes tecnicos de erros")
    parser.add_argument(
        "--output", type=Path, default=Path("test-results"), help="diretorio controlado de saida"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("diagnose", help="diagnostica o ambiente")
    classify = sub.add_parser("classify", help="classifica uma URL")
    classify.add_argument("url")
    classify.add_argument(
        "--confirm", action="store_true", help="confirma casos ambiguos via yt-dlp"
    )
    inspect = sub.add_parser("inspect", help="inspeciona metadados sem baixar midia")
    inspect.add_argument("url")
    inspect.add_argument("--flat", action="store_true", help="analise superficial de colecoes")
    inspect.add_argument("--max-items", type=int, default=20)
    formats = sub.add_parser("formats", help="lista formatos")
    formats.add_argument("url")
    subtitles = sub.add_parser("subtitles", help="lista legendas")
    subtitles.add_argument("url")
    sub_download = sub.add_parser("subtitle-download", help="baixa uma legenda existente")
    sub_download.add_argument("url")
    sub_download.add_argument("language")
    sub_download.add_argument("--automatic", action="store_true")
    sub_download.add_argument("--format", default="vtt")
    video = sub.add_parser("video", help="baixa video com audio, retomando .part quando possivel")
    video.add_argument("url")
    video.add_argument("--max-height", type=int, default=1080)
    video.add_argument("--selection", choices=("best", "progressive", "separate"), default="best")
    video.add_argument("--limit-rate-kib", type=int)
    mp3 = sub.add_parser("mp3", help="gera MP3 e incorpora metadados/capa")
    mp3.add_argument("url")
    mp3.add_argument("--bitrate", type=int, choices=(128, 192, 256, 320), required=True)
    validate = sub.add_parser("validate", help="valida arquivo de forma estruturada")
    validate.add_argument("media_type", choices=("video", "mp3", "subtitle"))
    validate.add_argument("path", type=Path)
    battery = sub.add_parser("battery", help="executa inspecoes controladas de uma URL")
    battery.add_argument("url")
    battery.add_argument("--max-items", type=int, default=5)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result, exit_code = _execute(args)
    except KeyboardInterrupt as error:
        mapped = map_error(error)
        _print({"ok": False, "error": asdict(mapped)})
        return 130
    except Exception as error:
        mapped = map_error(error)
        payload: dict[str, Any] = {
            "ok": False,
            "error": {"code": mapped.code, "message": mapped.message},
        }
        if args.debug:
            payload["error"]["technical_detail"] = mapped.technical_detail
        _print(payload)
        return 2
    _print(result)
    return exit_code


def _execute(args: argparse.Namespace) -> tuple[object, int]:
    output = args.output
    if args.command == "diagnose":
        diagnostics = collect_diagnostics(output)
        return diagnostics, 0 if diagnostics["ok"] else 2
    if args.command == "classify":
        classification = classify_url(args.url)
        if args.confirm and classification.needs_confirmation:
            classification = confirm_kind(extract_info(args.url, flat=True), classification)
        exit_code = 0 if classification.kind.value not in {"invalid", "unsupported"} else 2
        return asdict(classification), exit_code
    if args.command == "inspect":
        return summarize_info(
            extract_info(args.url, flat=args.flat, playlist_end=args.max_items)
        ), 0
    if args.command == "formats":
        return list_formats(extract_info(args.url)), 0
    if args.command == "subtitles":
        return [asdict(track) for track in list_subtitles(extract_info(args.url))], 0
    if args.command == "subtitle-download":
        paths = download_subtitle(
            args.url, output, args.language, automatic=args.automatic, subtitle_format=args.format
        )
        return {"created": [str(path) for path in paths]}, 0
    if args.command == "video":
        paths = download_video(
            args.url,
            output,
            max_height=args.max_height,
            selection=args.selection,
            limit_rate_kib=args.limit_rate_kib,
        )
        return {"created": [str(path) for path in paths]}, 0
    if args.command == "mp3":
        paths = download_mp3(args.url, output, args.bitrate)
        return {"created": [str(path) for path in paths]}, 0
    if args.command == "validate":
        validation = validate_file(args.path, args.media_type)
        return validation.to_dict(), 0 if validation.valid else 3
    if args.command == "battery":
        info = extract_info(args.url, flat=True, playlist_end=args.max_items)
        return {
            "classification": asdict(confirm_kind(info, classify_url(args.url))),
            "metadata": summarize_info(info),
        }, 0
    raise ValueError(f"comando desconhecido: {args.command}")


def _print(value: object) -> None:
    if isinstance(sys.stdout, io.TextIOWrapper) and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    sys.exit(main())

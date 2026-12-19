#!/usr/bin/env bash
# Baixa um vídeo ou uma playlist do YouTube como MP3 (192 kbps) e, se informado, exporta.
#
# Uso:
#   scripts/baixar.sh <link> [DESTINO] [--limite N] [--workers N] [--bitrate N]
#
#   <link>      vídeo ou playlist (qualquer link com list=... é tratado como playlist)
#   DESTINO     pasta de destino, ex.: "I:\Músicas Mario" (pendrive) ou um caminho local.
#               Sem DESTINO, só baixa para a pasta padrão (~/Music/NoxFlow).
#   --limite N  só as N primeiras músicas da playlist (útil para testar)
#   --workers N downloads em paralelo (1 a 4, padrão 3)
#   --bitrate N 128, 192, 256 ou 320 (padrão 192)
#
# Pula o que já foi exportado para o DESTINO. Não sobrescreve nada no destino.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN="$ROOT/.venv/bin"
LINK=""
DEST=""
LIMIT=0
WORKERS=3
BITRATE=192

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "${BASH_SOURCE[0]}"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --limite) LIMIT="$2"; shift 2 ;;
    --workers) WORKERS="$2"; shift 2 ;;
    --bitrate) BITRATE="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *)
      if [[ -z "$LINK" ]]; then LINK="$1"; else DEST="$1"; fi
      shift ;;
  esac
done

if [[ -z "$LINK" ]]; then usage; exit 2; fi
if [[ ! -x "$BIN/noxflow-ai" ]]; then
  echo "Ambiente não encontrado. Rode antes: uv sync --extra dev" >&2
  exit 2
fi

STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/noxflow/lotes"
mkdir -p "$STATE_DIR"
STAMP="$(date +%Y%m%d-%H%M%S)"
RESULTS="$STATE_DIR/$STAMP.jsonl"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

rc=0
if [[ "$LINK" == *"list="* ]]; then
  echo "Lendo a playlist..."
  "$BIN/yt-dlp" --ignore-config --no-plugin-dirs --no-cache-dir --no-js-runtimes \
    --no-remote-components --flat-playlist --skip-download --dump-single-json \
    --quiet --no-warnings "$LINK" > "$WORK/playlist.json"
  "$BIN/python" - "$WORK/playlist.json" "$LIMIT" > "$WORK/urls.txt" <<'PYEOF'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
limit = int(sys.argv[2])
ids = [e["id"] for e in data.get("entries", []) if e and e.get("id")]
if limit > 0:
    ids = ids[:limit]
for vid in dict.fromkeys(ids):
    print(f"https://www.youtube.com/watch?v={vid}")
PYEOF
  count="$(grep -c . "$WORK/urls.txt" || true)"
  echo "Playlist: $count vídeo(s). Baixando em $BITRATE kbps com $WORKERS workers..."
  batch_args=("$WORK/urls.txt" --bitrate "$BITRATE" --workers "$WORKERS" --results "$RESULTS")
  if [[ -n "$DEST" ]]; then batch_args+=(--skip-exported "$DEST"); fi
  set +e
  "$BIN/noxflow-ai" batch "${batch_args[@]}" > "$WORK/resumo.json"
  rc=$?
  set -e
  cat "$WORK/resumo.json"
else
  echo "Baixando $LINK em $BITRATE kbps..."
  set +e
  "$BIN/noxflow-ai" download --url "$LINK" --bitrate "$BITRATE" > "$WORK/resumo.json"
  rc=$?
  set -e
  cat "$WORK/resumo.json"
fi

if [[ -n "$DEST" ]]; then
  echo "Exportando para: $DEST"
  "$BIN/noxflow-ai" export --dest "$DEST"
fi

echo "Registro do lote: $RESULTS"
exit "$rc"

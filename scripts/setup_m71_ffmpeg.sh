#!/usr/bin/env bash
set -euo pipefail

# Controlled Linux test tools for M5/M7.1. The archive is not shipped with NoxFlow.
# Source: BtbN Linux builds linked from https://ffmpeg.org/download.html
readonly ARCHIVE_URL="https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-08-12-13-15/ffmpeg-N-126086-ge5ecfe8970-linux64-gpl.tar.xz"
readonly ARCHIVE_SHA256="cf55934e9faa1969bff4c3fc1e1352707c9c9384e4d7986388830a8c8a726913"
readonly TARGET_DIR="/tmp/noxflow-ffmpeg"

if [[ "$(uname -s)" != "Linux" || "$(uname -m)" != "x86_64" ]]; then
    echo "Este setup controlado exige Linux x86_64." >&2
    exit 2
fi

download_dir="$(mktemp -d /tmp/noxflow-ffmpeg-setup.XXXXXX)"
trap 'rm -rf -- "$download_dir"' EXIT
archive="$download_dir/ffmpeg.tar.xz"
extract_dir="$download_dir/extracted"

curl --fail --location --retry 3 --output "$archive" "$ARCHIVE_URL"
printf '%s  %s\n' "$ARCHIVE_SHA256" "$archive" | sha256sum --check --status
mkdir -p "$extract_dir" "$TARGET_DIR"
tar -xJf "$archive" -C "$extract_dir" --strip-components=1
install -m 0755 "$extract_dir/bin/ffmpeg" "$extract_dir/bin/ffprobe" "$TARGET_DIR/"

"$TARGET_DIR/ffmpeg" -version | sed -n '1p'
"$TARGET_DIR/ffprobe" -version | sed -n '1p'
echo "FFmpeg controlado pronto em $TARGET_DIR."

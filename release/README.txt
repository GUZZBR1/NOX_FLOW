NoxFlow 1.0.0rc1 - Windows x64

This is a local release candidate, not the final V1 and not a public release.

Start the application with NoxFlow.exe. The package includes the Python runtime
and the frozen yt-dlp helper. FFmpeg and ffprobe are not included: install them
separately and make both commands available on PATH for video merge, MP3, and
media validation.

Documentation:
  docs\USER_GUIDE.md

Licensing and third-party notices:
  LICENSE
  THIRD_PARTY_NOTICES.md
  licenses\

Build identity:
  VERSION.txt
  BUILD_MANIFEST.json (beside the final release artifacts)

The application is unsigned. Verify SHA256SUMS.txt before installation and do
not disable Windows security protections.

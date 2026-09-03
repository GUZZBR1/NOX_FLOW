"""Console entry point for the yt-dlp subprocess bundled with NoxFlow."""

from __future__ import annotations

import sys

from yt_dlp import main

if __name__ == "__main__":
    # Existing adapters call ``sys.executable -m yt_dlp ...``. The helper is
    # already yt-dlp, so consume the Python interpreter compatibility prefix.
    if sys.argv[1:3] == ["-m", "yt_dlp"]:
        del sys.argv[1:3]
    raise SystemExit(main())

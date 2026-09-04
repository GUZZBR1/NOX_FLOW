"""Build-time frozen runtime probe; this executable is not distributed."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from noxflow.adapters.filesystem.paths import FixedPathProvider
from noxflow.bootstrap.container import build_foundation


def main() -> int:
    if len(sys.argv) != 2:
        return 2
    root = Path(sys.argv[1]).resolve()
    foundation = build_foundation(FixedPathProvider(root))
    try:
        diagnostic = foundation.database.diagnose()
        print(
            json.dumps(
                {
                    "database": str(foundation.paths.database),
                    "available": diagnostic.available,
                    "revision": diagnostic.revision,
                },
                ensure_ascii=False,
            )
        )
        return (
            0
            if diagnostic.available and diagnostic.revision == "0005_queue_technical_detail"
            else 1
        )
    finally:
        foundation.close()


if __name__ == "__main__":
    raise SystemExit(main())

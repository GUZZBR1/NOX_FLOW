"""Frozen Windows entry point for NoxFlow."""

from __future__ import annotations


def main() -> int:
    from noxflow.bootstrap.gui import main as gui_main

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(main())

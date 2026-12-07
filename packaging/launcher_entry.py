# SPDX-License-Identifier: GPL-3.0-or-later
"""Thin PyInstaller entrypoint for standalone Windows IdleCrews.exe."""

from __future__ import annotations

import os
import sys


def _ensure_stdio() -> None:
    """Prevent AttributeError on sys.stdout/stderr.write when running console=False GUI EXE."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


if __name__ == "__main__":
    _ensure_stdio()
    from idlecrews.__main__ import main

    raise SystemExit(main())

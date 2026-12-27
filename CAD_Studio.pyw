"""Windowless entry point for CAD Agent Studio desktop app (launched via pythonw.exe)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _init_stdio() -> None:
    """Guarantee valid UTF-8 stdin/stdout/stderr before importing marimo/uvicorn."""
    if sys.stdin is None:
        sys.stdin = open(os.devnull, "r", encoding="utf-8")
    if sys.__stdin__ is None:
        sys.__stdin__ = sys.stdin
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        runs_dir = ROOT / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        stream = open(runs_dir / "desktop.log", "a", encoding="utf-8", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream
    if sys.__stdout__ is None:
        sys.__stdout__ = sys.stdout
    if sys.__stderr__ is None:
        sys.__stderr__ = sys.stderr


_init_stdio()

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from cadagent.desktop import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())

"""Windowless entry point for CAD Agent Studio desktop app (launched via pythonw.exe)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from cadagent.desktop import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())

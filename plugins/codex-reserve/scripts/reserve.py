#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "src"))

from codex_reserve.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())

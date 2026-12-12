"""Reusable helper script for running a deterministic Parallel Universe trial."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from parallel_universe.engine import run_demo
from parallel_universe.policy import SandboxPolicy


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pu-helper-") as tmp:
        p = Path(tmp)
        result = run_demo(p / "src", p / "state", SandboxPolicy(), seed=42, cleanup=True)
        print(json.dumps(result["comparisons"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Compatibility entry point for Community host-software benchmarking."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
from software_benchmark import main, run

if __name__ == "__main__":
    raise SystemExit(main())

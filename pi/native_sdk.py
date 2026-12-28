"""Where a native wheel keeps the C and C++ files of the V8.5 runtime.

    python -m pulsebridge.native_sdk     # the paths as JSON

Compile with ``-I include``, link with ``library``, and see docs/V85_A6_CPP_SDK.md.
"""
import json
from pathlib import Path

from ._capture_native import EngineUnavailable
from ._runtime_native import LIBRARY

_HERE = Path(__file__).resolve().parent


def paths():
    """Return include, library and program, or raise EngineUnavailable: the pure package has none."""
    found = dict(include=_HERE / 'include', library=LIBRARY, program=_HERE / 'pulsebridge-runtime')
    if not all(path.exists() for path in found.values()):
        raise EngineUnavailable('not_installed')
    return found


if __name__ == '__main__':
    try:
        print(json.dumps({name: str(path) for name, path in paths().items()}))
    except EngineUnavailable as error:
        raise SystemExit(f'This installation has no native runtime: {error}') from None

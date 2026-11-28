"""Enumerate serial candidates; enumeration does not prove protocol identity."""
from dataclasses import asdict
import json
import sys

from pulsebridge import Client


def main() -> int:
    try:
        print(json.dumps([asdict(device) for device in Client.devices()]))
        return 0
    except OSError as error:
        print("Device discovery failed: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

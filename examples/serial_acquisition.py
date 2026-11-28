"""Connect to an explicitly selected physical serial device (hardware required)."""
import argparse
from dataclasses import asdict
import json
import sys

from pulsebridge import Client, ClientConfig, PulseBridgeError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="Linux /dev/ttyUSB0 or /dev/serial/by-id/...")
    parser.add_argument("--board-profile", required=True, type=int, choices=range(1, 6))
    args = parser.parse_args()
    try:
        with Client(ClientConfig(port=args.port, board_profile=args.board_profile)) as client:
            sample = client.read_sample(timeout=2)
            print(json.dumps({"sample": asdict(sample), "metrics": asdict(client.metrics())}))
        return 0
    except (PulseBridgeError, OSError) as error:
        print("Connection failed: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

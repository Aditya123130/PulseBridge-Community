"""Run: python simulated_acquisition.py --samples 3 (Linux PTY simulation)."""
import argparse
from dataclasses import asdict
import json
import sys

from pulsebridge import Client, ClientConfig, PulseBridgeError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.samples <= 100:
        parser.error("--samples must be 1..100")
    try:
        with Client(ClientConfig(backend="simulator", boot_wait=0)) as client:
            rows = [asdict(client.read_sample(timeout=2)) for _ in range(args.samples)]
            report = {"samples": rows, "metrics": asdict(client.metrics()),
                      "status": asdict(client.status)}
        print(json.dumps(report))
        return 0
    except PulseBridgeError as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

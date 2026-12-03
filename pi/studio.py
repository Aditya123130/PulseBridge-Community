"""Explicit local engineering Studio launcher; python -m pulsebridge.studio."""

import argparse, getpass, time
from pathlib import Path
import sys
from . import Client, ClientConfig
from .studio_broker import StudioBroker
from .studio_http import make_server, StudioServer
from .studio_models import StudioError


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Trusted loopback-only Community engineering Studio (development)."
    )
    parser.add_argument(
        "--capture-root",
        type=Path,
        required=True,
        help="Existing operator-approved capture directory; no browser paths.",
    )
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument(
        "--backend", choices=["simulator", "serial"], default="simulator"
    )
    parser.add_argument("--serial-port", default="auto")
    args = parser.parse_args(argv)
    token = getpass.getpass(
        "Operator token (32–256 URL-safe characters, kept in memory): "
    )
    client = Client(
        ClientConfig(backend=args.backend, port=args.serial_port, boot_wait=0)
    )
    broker = None
    server = None
    try:
        broker = StudioBroker(client, args.capture_root)
        server = make_server(broker, token, args.port)
        client.open()
        print(
            f"Studio: {server.base_url} — {args.backend} source; physical qualification not implied."
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    except (StudioError, ValueError, OSError):
        print(
            "Studio startup failed; check the local directory, token, port and backend.",
            file=sys.stderr,
        )
        return 2
    finally:
        if server is not None:
            server.server_close()
            while isinstance(server.cleanup_result, dict) and server.cleanup_result.get(
                "incomplete"
            ):
                print(
                    "Cleanup remains owned; waiting for cooperative filesystem work. No success is claimed.",
                    file=sys.stderr,
                )
                time.sleep(0.1)
                server.server_close()
        elif broker is not None:
            broker.shutdown()
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())

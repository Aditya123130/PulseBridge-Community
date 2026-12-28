"""Explicit local engineering Studio launcher; python -m pulsebridge.studio."""

import argparse, getpass, time
from pathlib import Path
import sys
from .errors import PulseBridgeError
from .protocol import PROFILES
from .studio_broker import StudioBroker
from .studio_http import make_server, StudioServer
from .studio_models import StudioError
from .studio_runtime import StudioRuntime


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
    parser.add_argument(
        "--engine",
        choices=["python", "native"],
        default="python",
        help="Session engine at the start. An engine that is not installed is refused, never replaced.",
    )
    parser.add_argument("--profile", choices=list(PROFILES), help="Default: compat, or fast with --engine native.")
    parser.add_argument("--rate", type=float, help="Requests per second, 0 to 2000. Default: that of the profile.")
    parser.add_argument(
        "--no-connect", action="store_true", help="Start without a session; connect from the page."
    )
    args = parser.parse_args(argv)
    token = getpass.getpass(
        "Operator token (32–256 URL-safe characters, kept in memory): "
    )
    broker = None
    runtime = None
    server = None
    try:
        runtime = StudioRuntime(
            args.capture_root,
            launch=dict(
                backend=args.backend,
                port=args.serial_port,
                engine=args.engine,
                profile=args.profile or ("fast" if args.engine == "native" else "compat"),
                rate=args.rate,
            ),
        )
        client = None if args.no_connect else runtime.configuration({})
        broker = StudioBroker(None, args.capture_root, runtime=runtime)
        server = make_server(broker, token, args.port)
        if client is not None:
            runtime.connect(client)
        runtime.start()
        print(
            f"Studio: {server.base_url} — {args.backend} source; physical qualification not implied."
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    except (StudioError, PulseBridgeError, ValueError, OSError):
        print(
            "Studio startup failed; check the local directory, token, port, backend and engine.",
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
        elif runtime is not None:
            runtime.close()


if __name__ == "__main__":
    raise SystemExit(main())

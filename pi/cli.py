"""Installed CLI; hardware and software fixtures are explicitly separated."""
import argparse
import json
import sys
import threading

from .version import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version="PulseBridge Community " + __version__)
    parser.add_argument("command", choices=["run", "doctor", "simulate", "benchmark", "config", "devices", "metrics", "events", "capture", "replay", "fault", "diagnostics", "compare", "evidence", "studio"])
    parser.add_argument("options", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    remaining = args.options
    if args.command in ("metrics", "events", "capture", "replay", "fault", "diagnostics", "compare", "evidence", "studio"):
        from .research_cli import main as research
        return research(args.command, remaining)
    if args.command == "config":
        return configuration_command(remaining)
    if args.command == "devices":
        device_parser = argparse.ArgumentParser(prog="pulsebridge devices", description="List serial candidates as JSON without opening them.")
        device_parser.parse_args(remaining)
        from serial.tools import list_ports
        try:
            found = [dict(device=port.device, description=port.description, hwid=port.hwid)
                     for port in list_ports.comports()]
        except OSError as exc:
            print("Discovery error: " + str(exc), file=sys.stderr)
            return 1
        print(json.dumps(found, sort_keys=True))
        return 0
    if args.command == "doctor":
        from .doctor import main as doctor
        return doctor(remaining)
    if args.command == "benchmark":
        from .software_benchmark import main as benchmark
        return benchmark(remaining)
    from .app import main as application
    if args.command == "run":
        return application(remaining)
    from .simulator import ProtocolSimulator
    fixture = ProtocolSimulator(threading.Event())
    try:
        # These final options cannot be overridden with a real port/protocol.
        return application(remaining + ["--port", fixture.start(), "--protocol", "3",
                                        "--board-profile", "1"], software_fixture=True)
    finally:
        fixture.close()


def configuration_command(argv: list[str]) -> int:
    """Print validated effective SDK settings as a single JSON object."""
    from .config import ClientConfig
    from .errors import ConfigurationError
    parser = argparse.ArgumentParser(prog="pulsebridge config")
    parser.add_argument("--config", help="JSON configuration file")
    for name in ("backend", "port", "profile"):
        parser.add_argument("--" + name, default=argparse.SUPPRESS)
    parser.add_argument("--board-profile", type=int, default=argparse.SUPPRESS)
    for name in ("timeout", "rate", "warmup_rate", "threshold", "boot_wait"):
        parser.add_argument("--" + name.replace("_", "-"), type=float, default=argparse.SUPPRESS)
    parsed = vars(parser.parse_args(argv))
    config_file = parsed.pop("config", None)
    try:
        config = ClientConfig.from_sources(config_file, overrides=parsed)
    except ConfigurationError as exc:
        print("Configuration error: " + str(exc), file=sys.stderr)
        return 2
    print(json.dumps(config.as_dict(), sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

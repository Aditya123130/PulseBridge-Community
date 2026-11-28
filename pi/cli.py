"""Installed CLI; hardware and software fixtures are explicitly separated."""
import argparse
import threading

from .version import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version="PulseBridge Community " + __version__)
    parser.add_argument("command", choices=["run", "doctor", "simulate", "benchmark"])
    parser.add_argument("options", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    remaining = args.options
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


if __name__ == "__main__":
    raise SystemExit(main())

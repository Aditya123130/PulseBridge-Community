#!/usr/bin/env python3
"""PulseBridge: one command runs real hardware reception and a local dashboard."""
import argparse
import json
from pathlib import Path
import signal
import sys
import threading
import time
from datetime import datetime, timezone

try:
    import serial
except ImportError:
    raise SystemExit("Missing pySerial. On the Pi run: sudo apt-get install python3-serial")

if __package__:
    from .engine import Analyzer, State
else:
    from engine import Analyzer, State
if __package__:
    from .protocol import BASE_BAUD, PROFILES
else:
    from protocol import BASE_BAUD, PROFILES
if __package__:
    from .transport import SerialWorker, health_loop, ports
else:
    from transport import SerialWorker, health_loop, ports

if __package__:
    from .version import __version__
else:
    from version import __version__

if __package__:
    from .http_server import DashboardServer as ThreadingHTTPServer, LimitedRequestHandler, SnapshotCache
else:
    from http_server import DashboardServer as ThreadingHTTPServer, LimitedRequestHandler, SnapshotCache

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"


def handler_for(state):
    cache = SnapshotCache(state.snapshot)
    class Handler(LimitedRequestHandler):
        def do_GET(self):
            route = self.path.split("?", 1)[0]
            try:
                if route in ("/api/state", "/api/export"):
                    data = cache.get()
                    mime = "application/json; charset=utf-8"
                elif route in ("/", "/index.html", "/app.js", "/style.css"):
                    name = "index.html" if route == "/" else route[1:]
                    data = (STATIC / name).read_bytes()
                    mime = {"html": "text/html", "js": "application/javascript", "css": "text/css"}[name.split(".")[-1]]
                    mime += "; charset=utf-8"
                elif route == "/favicon.ico":
                    self.send_response(204)
                    self.end_headers()
                    return
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
                if route == "/api/export":
                    self.send_header("Content-Disposition", 'attachment; filename="pulsebridge-snapshot.json"')
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
            except (OSError, ValueError, TypeError):
                self.send_error(503, "Dashboard snapshot unavailable")

        def log_message(self, format: str, *args: object):
            pass
    return Handler


class RunConfig(argparse.Namespace):
    """Parsed CLI configuration; rates and baud are normalized before return."""
    port: str
    protocol: str
    board_profile: int | None
    profile: str
    baud: int
    rate: float
    warmup_rate: float
    threshold: float
    timeout: float
    boot_wait: float
    history: Path | None
    host: str
    device_seed: int
    http_port: int
    out: Path
    seconds: float
    quiet: bool
    terminal: str
    log: str
    target_us: float
    list_ports: bool
    run_dir: Path
    data_plane: str
    adopt_analyzer: bool


def arguments(argv: list[str] | None = None) -> RunConfig:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="auto", help="auto, /dev/ttyUSB0, or /dev/serial/by-id/...")
    parser.add_argument("--protocol",choices=["3","legacy1","legacy2"],default="3")
    parser.add_argument("--board-profile",type=int,choices=range(1,6))
    parser.add_argument("--profile", choices=["compat", "demo", "fast", "turbo"], default="compat",
                        help="compat: ASCII v3/115200; demo: binary 460800/100Hz; fast: binary 460800/unpaced; turbo: 921600/experimental")
    parser.add_argument("--baud", type=int, choices=[115200, 460800, 921600], default=None)
    parser.add_argument("--rate", type=float, default=None, help="target signals/sec; 0 = no deliberate pacing")
    parser.add_argument("--warmup-rate", type=float, default=None, help="startup target; 0 = no deliberate pacing")
    parser.add_argument("--threshold", type=float, default=2.0, help="absolute z-score threshold (0.5..10)")
    parser.add_argument("--timeout", type=float, default=.25, help="response timeout seconds (0.05..2)")
    parser.add_argument("--boot-wait", type=float, default=1.8, help="wait after serial open, seconds (0..5)")
    parser.add_argument("--history", type=Path, help="optional sourced historical movement CSV; no implicit fallback")
    parser.add_argument("--host", default="127.0.0.1", help="localhost default; 0.0.0.0 only for an explicitly trusted LAN")
    parser.add_argument("--device-seed", type=int, default=0, help="uint32 demo seed; 0 uses device entropy")
    parser.add_argument("--http-port", type=int, default=8080)
    parser.add_argument("--out", type=Path, default=Path.cwd() / "runs")
    parser.add_argument("--seconds", type=float, default=0, help="0 runs until Ctrl+C")
    parser.add_argument("--quiet", action="store_true", help="suppress per-signal terminal lines")
    parser.add_argument("--terminal", choices=["tape", "summary", "all"], default="tape",
                        help="tape: max 10 printed rows/s; summary: 1/s; all: every row subject to bounded output queue")
    parser.add_argument("--log", choices=["sampled", "all", "off"], default="sampled",
                        help="raw evidence: max 10 rows/s, all accepted rows, or none; full-run metrics always retained")
    parser.add_argument("--target-us", type=float, default=9000, help="display latency budget, never changes measurements")
    parser.add_argument("--data-plane", choices=["auto", "python", "native"], default="auto",
                        help="protocol 3 parsing and analysis; auto uses the native library when it is installed")
    parser.add_argument("--list-ports", action="store_true")
    args = parser.parse_args(argv, namespace=RunConfig())
    defaults = PROFILES[args.profile]
    for name, value in zip(("baud", "rate", "warmup_rate"), defaults):
        if getattr(args, name) is None: setattr(args, name, value)
    if args.protocol=="legacy1" and args.profile!="compat":parser.error("legacy1 requires compat")
    if args.protocol=="legacy2" and args.profile=="compat":parser.error("legacy2 requires binary profile")
    if args.baud != defaults[0]:
        parser.error('Use the matching profile: compat=115200, demo/fast=460800, turbo=921600')
    if not 0 <= args.device_seed <= 0xFFFFFFFF: parser.error('--device-seed must be uint32')
    for name, lo, hi in [("rate", 0, 2000), ("warmup_rate", 0, 2000), ("threshold", .5, 10),
                         ("target_us", 1, 1_000_000),
                         ("timeout", .05, 2), ("boot_wait", 0, 5), ("http_port", 1, 65535), ("seconds", 0, 86400)]:
        if not lo <= getattr(args, name) <= hi:
            parser.error(f"--{name.replace('_', '-')} must be between {lo} and {hi}")
    return args


def main(argv=None, software_fixture=False):
    args = arguments(argv)
    if args.list_ports:
        found = ports()
        print(json.dumps(found, indent=2) if found else "No serial ports detected")
        return 0
    if args.protocol=="3" and not args.board_profile:raise SystemExit("--board-profile 1..5 required")
    try:
        analyzer = Analyzer(args.threshold, args.history)
        args.run_dir = args.out / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        args.run_dir.mkdir(parents=True, exist_ok=False)
    except (OSError, ValueError) as exc:
        print("Startup error:", exc, file=sys.stderr)
        return 2
    state = State(args.rate, args.threshold)
    if software_fixture:
        state.connection_kind = "software_fixture"
    stop = threading.Event()
    try:
        server = ThreadingHTTPServer((args.host, args.http_port), handler_for(state))
    except OSError as exc:
        print(f"Dashboard could not bind: {exc}. Try --http-port 8081", file=sys.stderr)
        return 2
    server.daemon_threads = True
    try:
        args.adopt_analyzer = True  # validated above; the worker may move its windows to the native data plane
        worker = SerialWorker(state, args, stop, analyzer)
    except OSError as exc:
        server.server_close()
        print("Cannot open run log:", exc, file=sys.stderr)
        return 2
    except ValueError as exc:  # ConfigurationError: --data-plane native is unavailable here
        server.server_close()
        print("Startup error:", exc, file=sys.stderr)
        return 2
    signal_requested = False
    def request_stop(*_):
        nonlocal signal_requested
        signal_requested = True
    dashboard_thread = threading.Thread(target=server.serve_forever, daemon=True, name="dashboard")
    health_thread = threading.Thread(target=health_loop, args=(state, stop), daemon=True, name="pi-health")
    dashboard_started = health_started = worker_started = False
    previous_signals = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    exit_code = 0
    try:
        signal.signal(signal.SIGINT, request_stop)
        signal.signal(signal.SIGTERM, request_stop)
        dashboard_thread.start()
        dashboard_started = True
        health_thread.start()
        health_started = True
        print(f"PulseBridge Community {__version__} | "+("SOFTWARE FIXTURE" if software_fixture else "physical ESP32 input")+" | SYNTHETIC demo movements")
        print(f"Profile: {args.profile} | baud: {args.baud} | steady rate: {args.rate or 'UNPACED'} | logs: {args.log}")
        print(f"Terminal: {args.terminal}; readable display sampling never changes acquisition counters")
        print("Latency = Pi request-to-decision, including outbound request; display/logging excluded")
        print("History = " + analyzer.source + "; rolling 128 values per symbol")
        print(f"Dashboard: http://localhost:{args.http_port} or http://<PI-IP>:{args.http_port}")
        print(f"Run evidence: {args.run_dir}\nCtrl+C stops cleanly. No hardware = no generated rows.", flush=True)
        worker.start()
        worker_started = True
        started = time.monotonic()
        while not stop.wait(.2):
            if signal_requested:
                break
            if args.seconds and time.monotonic() - started >= args.seconds:
                stop.set()
            if not worker.is_alive():
                print("Receiver exited. See last error in run summary.", file=sys.stderr)
                exit_code = 1
                stop.set()
    finally:
        # Classify acquisition before intentional shutdown/drain ages the last row.
        final_acquisition_status = state.snapshot()["status"]
        stop.set()
        if worker_started:
            worker.join(timeout=6)
        else:
            worker.close_outputs()
        if not state.total or worker.is_alive() or final_acquisition_status not in ("CONNECTED", "SIMULATED"):
            exit_code = 1
        state.status("STOPPED", "Application stopped; all displayed data is historical")
        if dashboard_started:
            server.shutdown()
        server.server_close()
        if dashboard_started:
            dashboard_thread.join(timeout=2)
        if health_started:
            health_thread.join(timeout=3)
        for sig, previous in previous_signals.items():
            signal.signal(sig, previous)
        try:
            (args.run_dir / "summary.json").write_text(json.dumps(dict(state.snapshot(include_health_history=True), final_acquisition_status=final_acquisition_status, exit_code=exit_code), indent=2, allow_nan=False))
        except OSError as exc:
            print("Could not save summary:", exc, file=sys.stderr)
        try:
            print("Stopped. Run logs, history, and summary:", args.run_dir)
        except (BrokenPipeError, OSError):
            pass
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

"""Real serial I/O only. No replay, random fallback, loop:// or network source."""
import glob
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import binascii
import queue
import secrets
import select
import stat
import subprocess
import threading
import time
import sys
import inspect
from typing import Callable, TYPE_CHECKING

if TYPE_CHECKING:
    from .adapters import Transport
    from .session import SampleBuffer
    from .observability import ObservationStore

import serial
from serial.tools import list_ports
if __package__:
    from .engine import State, Analyzer, Lines, BinaryFrames, PacketError, parse_response, request_packet, binary_request
else:
    from engine import State, Analyzer, Lines, BinaryFrames, PacketError, parse_response, request_packet, binary_request
if __package__:
    from ._interrupt import Event, Guard, Thread
    from .protocol import BASE_BAUD, MAX_READ, IDLE_SECONDS, RECOVERY_SECONDS, handshake, parse_ack
else:
    from _interrupt import Event, Guard, Thread
    from protocol import BASE_BAUD, MAX_READ, IDLE_SECONDS, RECOVERY_SECONDS, handshake, parse_ack


if __package__:
    from .protocol import SYMBOLS as _SYMBOLS, VERSION as _VERSION
    from . import dataplane_selection as _dataplane_selection  # noqa: F401  captures the reference Analyzer.process at import
else:
    from protocol import SYMBOLS as _SYMBOLS, VERSION as _VERSION
_NO_ADAPTER = object()  # sentinel: nothing confirmed yet
_FEED_ERRORS = (None, 'format_errors', 'crc_errors', 'parser_overflows')
_DECISIONS = ('WARMUP', 'STAY', 'BUY', 'SELL')


def _analysis_dict(v):
    """Analyzer.process's mapping from the native (n, decision, has_mean, has_std, has_z, valid, mean, std, z)."""
    return {"history_n": v[0], "mean_pct": v[6] if v[2] else None, "std_pct": v[7] if v[3] else None,
            "z": v[8] if v[4] else None, "decision": _DECISIONS[v[1]], "stats_valid": bool(v[5])}


class _ResponseTimeouts(serial.SerialException):
    """A timeout recovery trigger, not an additional transport IO failure."""


class EvidenceHandler(RotatingFileHandler):
    state: State
    def handleError(self, record):
        self.failed = True
        self.state.log_warning = "Evidence log write failed; check free space and SD card"


def ports():
    return [dict(device=p.device, description=p.description, hwid=p.hwid)
            for p in list_ports.comports()]


def choose_port(requested):
    if requested != "auto":
        if not requested.startswith("/dev/"):
            raise ValueError("Use a real Linux /dev/ serial port, not a URL or replay file")
        if not stat.S_ISCHR(os.stat(requested).st_mode):
            raise ValueError("Selected path is not a character device")
        return requested
    discovered = [p["device"] for p in ports()
                  if p["device"].startswith(("/dev/ttyUSB", "/dev/ttyACM"))]
    # Deduplicate symlinks to one physical character device; prefer by-id names.
    candidates = {}
    for path in sorted(glob.glob('/dev/serial/by-id/*')) + discovered:
        real = os.path.realpath(path)
        if real.startswith(('/dev/ttyUSB', '/dev/ttyACM')):
            candidates.setdefault(real, path)
    if not candidates:
        raise FileNotFoundError("No USB serial device. Connect the ESP32 with a DATA cable.")
    if len(candidates) > 1:
        raise ValueError("Several USB serial ports found; select --port explicitly: " + ", ".join(candidates.values()))
    return next(iter(candidates.values()))


def open_connection(port, timeout, base_baud=BASE_BAUD):
    connection = None
    try:
        connection = serial.Serial(port=None, baudrate=base_baud, timeout=0,
                                   write_timeout=timeout, exclusive=True)
        connection.dtr = connection.rts = False
        connection.port = port
        connection.open()
        return connection
    except (OSError, serial.SerialException) as original:
        if connection is not None:
            try:
                connection.close()
            except Exception as cleanup:
                setattr(original, "cleanup_errors", (cleanup,))
                setattr(original, "pending_cleanup", (connection,))
        raise



class SerialWorker(Thread):
    def __init__(self, state, args, stop, analyzer=None):
        super().__init__(daemon=True, name="esp32-receiver")
        self.state, self.args, self.stop = state, args, stop
        self.adapter_factory: Callable[[], Transport] | None = None
        self.sample_buffer: SampleBuffer | None = None
        self.observations: ObservationStore | None = None
        self.observed_source_kind: str | None = None
        self.ready = Event()
        self.failure = None
        self.cleanup_errors = []
        self.pending_cleanup = []
        self.analyzer = analyzer or Analyzer(args.threshold, args.history)
        # A supplied analyzer is used as is unless args.adopt_analyzer lets the worker
        # adopt it (V8.5). The four-argument constructor is unchanged.
        self._select_data_plane(getattr(args, "data_plane", "auto"), getattr(args, "protocol", "3"),
                                analyzer is not None and getattr(args, "adopt_analyzer", False) is not True)
        self.state.history_source = self.analyzer.source
        self.state.history = {s: len(w) for s, w in self.analyzer.windows.items()}
        self.state.baud = args.baud
        self.protocol = getattr(args,"protocol","3")
        if __package__:
            from . import protocol as v3, legacy
        else:
            import protocol as v3
            import legacy
        self.wire = v3 if self.protocol=="3" else legacy
        self.base_baud = 230400 if self.protocol=="legacy2" else 115200
        self.idle_seconds = IDLE_SECONDS if self.protocol=="3" else 1.5 if self.protocol=="legacy2" else float("inf")
        self.binary = getattr(args, "profile", "compat") != "compat"
        self.state.profile = getattr(args, "profile", "compat")
        self.state.protocol = ("Binary " if self.binary else "ASCII ") + self.protocol
        self.state.log_mode = getattr(args, "log", "sampled")
        self.state.target_us = getattr(args, "target_us", 9000)
        self.nonce = secrets.randbits(32)
        self.request_id = 0
        self.partial_bytes = 0  # Of unfinished replies, discarded at a reset; Python parsers only.
        self.validated_ns = None  # T1 of the last accepted reply; see runtime_observation.
        if __package__:
            from .runtime_observation import STAGE_SAMPLING, EpochLedger, StageTimes, session_totals
            self.epochs = EpochLedger(lambda: session_totals(state))
            self.stage_times = StageTimes(getattr(args, "stage_sampling", STAGE_SAMPLING))
        else:
            self.epochs = self.stage_times = None
        self.boot = self.sequence = None
        self.expected_boot = None
        self.last_exchange = None
        self.state.stale_seconds = max(1.5, 2 / args.rate) if args.rate > 0 else 1.5
        self.event_queue = queue.Queue(512)
        self.event_file = (args.run_dir / 'events.jsonl').open('x', encoding='utf-8')
        self.console_ok = not args.quiet
        self.last_notice = None
        self.last_notice_time = 0
        self.lines = self.wire.Lines()
        self.frames = self.wire.BinaryFrames()
        self.output_queue = queue.Queue(maxsize=4096)
        self.output_done = Event()
        self.output_thread = None
        self.output_close_lock = Guard()
        self.outputs_closed = False
        self.last_print = self.last_log = 0
        # V8.5 A4-F7: not from getLogger, which keeps every name, and so one logger per run
        # directory, until the process ends. This one is freed with its worker.
        self.logger = logging.Logger("pulsebridge.run." + args.run_dir.name)
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False
        try:
            handler = EvidenceHandler(args.run_dir / "signals.jsonl", maxBytes=5_000_000,
                                      backupCount=3, encoding="utf-8")
        except Exception:
            self.event_file.close()
            raise
        handler.state = state
        handler.setFormatter(logging.Formatter("%(message)s"))
        self.logger.addHandler(handler)
        self.log_handler = handler
        with self.state.lock:
            self.state.event_sink = self.enqueue_event

    def enqueue_event(self, kind, message, count=1, printing=False):
        observations = self.observations
        if observations is not None:
            metric = {"timeouts": "timeouts", "crc_errors": "integrity_failures",
                      "format_errors": "decode_failures", "stale_replies": "stale_replies"}.get(kind)
            if metric:
                observations.increment(metric, count)
        try:
            self.event_queue.put_nowait(dict(t_ns=time.perf_counter_ns(), kind=kind,
                                            message=str(message)[:1000], count=count, printing=printing))
        except queue.Full:
            self.state.event_dropped += 1

    def _observe_transport_failure(self, *, timeout=False):
        if self.observations is not None:
            if not timeout:
                self.observations.increment("transport_failures")
            self.observations.event("transport_failure", component="transport",
                                   severity="warning", reason="timeout" if timeout else "io_error")

    def _select_data_plane(self, choice, protocol, supplied=False):
        """Choose once, before any byte is read; a session never switches (V8.5 M10).

        The native data plane reproduces only the reference Analyzer, so an analyzer the
        caller supplied, subclassed or patched keeps the Python data plane.
        """
        self._native = None
        if __package__:
            from .dataplane_selection import select, custom_analyzer
            library, reason = select(choice, protocol, getattr(self.args, "profile", "compat") != "compat")
            if library is not None:
                reason = "supplied_analyzer" if supplied else custom_analyzer(self.analyzer)
                if reason is not None:
                    library = None
                    if choice == "native":
                        from .errors import ConfigurationError
                        raise ConfigurationError("native data plane cannot use this analyzer: " + reason)
        else:
            if choice == "native":
                raise ValueError("native data plane needs the installed package")
            library, reason = None, None if choice == "python" else "not_installed"
        if library is not None:
            from ._dataplane_native import NativeAnalyzer, NativeBinaryPath
            self.analyzer = NativeAnalyzer(library, source=self.analyzer)
            self._native = NativeBinaryPath(self.analyzer)
        self.data_plane = "native" if self._native is not None else "python"
        self.data_plane_fallback = reason
        self.state.data_plane = self.data_plane
        self.state.data_plane_fallback = reason

    def _reset_parsers(self):
        for parser in (self.frames, self.lines):
            self.partial_bytes += len(getattr(parser, "buffer", b""))
        self.frames, self.lines = self.wire.BinaryFrames(), self.wire.Lines()
        if self._native is not None:
            self._native.reset()

    def _native_chunk(self, chunk, start_ns, written_ns, received_ns, read_total_ns, parser_started_ns):
        """The binary branch of exchange() with the native data plane.

        Side effects match the Python branch call for call, in the same order:
        feed errors by kind in first-occurrence order, then each rejected frame,
        then the accepted frame's sequence accounting. Stage timestamps are the
        native ones, on the clock of time.perf_counter_ns.
        """
        native = self._native
        assert native is not None  # only called when the native data plane was selected
        fields, codes = native.feed(chunk, self.nonce, self.request_id, self.expected_boot,
                                          self.boot, self.sequence)
        if fields[1]:
            counts = (0, fields[5], fields[6], fields[7])
            for kind in fields[2:2 + fields[1]]:
                self.state.error(_FEED_ERRORS[kind], "Binary framing/CRC rejection", counts[kind])
        observations = self.observations
        if observations is not None:
            observations.timing("parser", max(0, fields[26] - parser_started_ns))
        for code in codes:
            if code == 1:
                self.state.error("stale_replies", "Discarded response for a different request")
            elif code == 2:
                self.state.error('stale_replies', 'Boot identity differs from handshake; re-negotiate')
            else:
                if code == 3 and observations is not None:
                    observations.increment("duplicate_frames")
                self.state.error("duplicate_sequences", "Duplicate/out-of-order sequence rejected")
        if not fields[0]:
            return None
        gap = fields[17]
        if gap:
            with self.state.lock:
                self.state.sequence_gaps += gap
            if observations is not None:
                observations.increment("sequence_gaps", gap)
        elif fields[18]:
            with self.state.lock:
                self.state.resets += 1
        boot, sequence, symbol = f"{fields[12]:08X}", fields[13], fields[16]
        self.boot, self.sequence = boot, sequence
        if observations is not None:
            observations.increment("frames_valid")
        score_start, finish_ns = fields[27], fields[28]
        self.validated_ns = score_start
        if observations is not None:
            observations.timing("request_classification", finish_ns - start_ns)
        # protocol.packet() key order, then Analyzer.process's.
        packet = {"nonce": fields[10], "request_id": fields[11], "boot_id": boot, "sequence": sequence,
                  "esp_us": fields[14], "symbol_id": symbol, "symbol": _SYMBOLS[symbol],
                  "movement_pct": fields[15] / 10000, "flags": 1, "source": "SYNTHETIC",
                  "protocol_version": _VERSION}
        packet.update(_analysis_dict(fields[29:38]))
        packet["latency_us"] = (finish_ns - start_ns) / 1000
        packet["analysis_us"] = (finish_ns - score_start) / 1000
        packet["write_us"] = (written_ns - start_ns) / 1000
        packet["wait_us"] = (received_ns - written_ns) / 1000
        packet["host_us"] = (finish_ns - received_ns) / 1000
        packet['read_us'] = read_total_ns / 1000
        packet['poll_wait_us'] = max(0, (received_ns-written_ns-read_total_ns)/1000)
        packet['validate_us'] = (score_start-received_ns)/1000
        self.last_exchange = time.monotonic()
        packet["request_started_ns"] = start_ns
        packet["received_ns"] = received_ns
        packet["classified_ns"] = finish_ns
        return packet

    def _write(self, connection, data):
        if self._adapter(connection):
            return self._adapter_write(connection, data, self.args.timeout, self.stop)
        count = connection.write(data)
        if self.observations is not None and type(count) is int and 0 <= count <= len(data):
            self.observations.increment("bytes_tx", count)
        return count

    def _adapter(self, connection):
        # Runtime Protocol checks before Python 3.12 consult __getattr__,
        # which can manufacture every member (for example a legacy Mock).
        # Require explicitly defined members consistently on supported Python.
        # V8.5: a positive answer is remembered for that exact object (two
        # getattr_static sweeps per exchange cost about 28 us); a negative one,
        # such as a serial.Serial, is checked again each time.
        if connection is self.__dict__.get("_adapter_known", _NO_ADAPTER):
            return True
        try:
            for name in ("source_kind", "open", "read", "write", "configure",
                         "reset_input", "close"):
                inspect.getattr_static(connection, name)
        except AttributeError:
            return False
        self._adapter_known = connection
        return True

    def _adapter_write(self, connection, data, timeout, stop):
        if __package__:
            from .adapters import write_all
        else:
            from adapters import write_all
        progress = None if self.observations is None else self._observe_write
        return write_all(connection, data, timeout, stop, _observe_write=progress)

    def _observe_write(self, count):
        assert self.observations is not None
        self.observations.increment("bytes_tx", count)

    def _read(self, connection, timeout):
        if self._adapter(connection):
            read_started = time.perf_counter_ns()
            chunk = connection.read(MAX_READ, timeout, self.stop)
            self._last_read_duration_ns = time.perf_counter_ns() - read_started
            if not isinstance(chunk, bytes) or len(chunk) > MAX_READ:
                raise OSError("Transport returned invalid read data")
            if self.observations is not None:
                self.observations.increment("bytes_rx", len(chunk))
                self.observations.timing("read", self._last_read_duration_ns)
            return chunk
        self._last_read_duration_ns = 0
        if not select.select([connection.fileno()], [], [], timeout)[0]:
            return b""
        read_started = time.perf_counter_ns()
        chunk = connection.read(max(1, min(MAX_READ, connection.in_waiting)))
        self._last_read_duration_ns = time.perf_counter_ns() - read_started
        if not chunk:
            raise serial.SerialException("Serial endpoint closed")
        if self.observations is not None:
            self.observations.increment("bytes_rx", len(chunk))
            self.observations.timing("read", self._last_read_duration_ns)
        return chunk

    def _configure(self, connection, baud):
        if self._adapter(connection):
            connection.configure(baud)
        else:
            connection.baudrate = baud

    def _reset(self, connection):
        if self._adapter(connection):
            connection.reset_input()
        else:
            connection.reset_input_buffer()

    def negotiate(self, connection):
        """Both modes establish a fresh session at 115200 before any data poll."""
        if self.protocol=='legacy1':return
        if self.protocol=='legacy2':
            if __package__:
                from .legacy import negotiate
            else:
                from legacy import negotiate
            negotiate(self, connection)
            self.last_exchange=time.monotonic()
            return
        wire = handshake(self.nonce, self.binary, self.args.baud, getattr(self.args, 'device_seed', 0))
        if self._write(connection, wire) != len(wire):
            raise serial.SerialException('Incomplete handshake write')
        if self.observations is not None:
            self.observations.increment('frames_tx')
        deadline = time.monotonic() + 1.0
        lines = Lines()
        while time.monotonic() < deadline and not self.stop.is_set():
            chunk = self._read(connection, min(.05, max(0, deadline - time.monotonic())))
            if not chunk: continue
            for line in lines.feed(chunk)[0]:
                try: device = parse_ack(line, self.nonce, self.binary, self.args.baud)
                except PacketError: continue
                expected_profile=getattr(self.args,'board_profile',None)
                if expected_profile and device['board_profile']!=expected_profile:
                    raise serial.SerialException('Device board profile mismatch; no data accepted')
                self.expected_boot = device['boot_id']
                if self.boot is not None and self.boot != self.expected_boot:
                    with self.state.lock: self.state.resets += 1
                self.boot, self.sequence = self.expected_boot, None
                self.state.device = device
                if self.binary:
                    self._configure(connection, self.args.baud)
                    if self.stop.wait(.08): return
                self._reset(connection)
                self._reset_parsers()
                self.last_exchange = time.monotonic()
                self.notice(f"[LINK] Protocol 3 {'binary' if self.binary else 'ASCII'} / {self.args.baud} / SYNTHETIC")
                return
        if not self.stop.is_set():
            self.state.error('handshake_errors', 'No valid protocol 3 acknowledgement')
            raise serial.SerialException("Protocol 3 handshake failed at 115200. Flash firmware/PulseBridgeESP32/PulseBridgeESP32.ino; verify chip/USB profile and cable.")

    def _begin_epoch(self):
        if self.epochs is not None and not self.stop.is_set():
            self.epochs.begin(self.nonce)

    def _end_epoch(self, reason):
        if self.epochs is not None:
            self.epochs.end(reason)

    def notice(self, message):
        now = time.monotonic()
        if message != self.last_notice or now-self.last_notice_time > 5:
            self.enqueue_event('link', message, printing=self.console_ok)
            self.last_notice, self.last_notice_time = message, now

    def exchange(self, connection):
        # Low controlled rates can exceed device idle expiry. Re-handshake outside
        # the timed sample, with a fresh nonce and measured recovery counters.
        if self.last_exchange is not None and time.monotonic()-self.last_exchange >= self.idle_seconds-.15:
            self.stop.wait(max(0, RECOVERY_SECONDS-(time.monotonic()-self.last_exchange)))
            if self.stop.is_set(): return None
            self._end_epoch('idle_renewal')
            self._configure(connection, self.base_baud)
            self._reset(connection)
            self._write(connection, b'\n')
            self.nonce, self.request_id = secrets.randbits(32), 0
            self.state.protocol_resets += 1
            self.negotiate(connection)
            self._begin_epoch()
        self.request_id = (self.request_id + 1) & 0xFFFFFFFF
        wire = (self.wire.binary_request if self.binary else self.wire.request_packet)(self.nonce, self.request_id)
        with self.state.lock:
            self.state.requests += 1
        if self.observations is not None:
            self.observations.increment("requests")
        start_ns = time.perf_counter_ns()  # BEFORE write; includes both transport legs.
        if self._write(connection, wire) != len(wire):
            raise serial.SerialException("Incomplete serial write")
        if self.observations is not None:
            self.observations.increment("frames_tx")
        written_ns = time.perf_counter_ns()
        deadline = time.monotonic() + self.args.timeout
        read_total_ns = 0
        while not self.stop.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            chunk = self._read(connection, min(remaining, .05))
            received_ns = time.perf_counter_ns()
            read_total_ns += self._last_read_duration_ns
            if not chunk:
                continue
            parser_started_ns = time.perf_counter_ns() if self.observations is not None else 0
            if self.binary and self._native is not None:
                packet = self._native_chunk(chunk, start_ns, written_ns, received_ns, read_total_ns,
                                            parser_started_ns)
                if packet is not None:
                    return packet
                continue
            if self.binary:
                packets, errors = self.frames.feed(chunk)
                for kind, count in errors.items(): self.state.error(kind, "Binary framing/CRC rejection", count)
            else:
                lines, overflows = self.lines.feed(chunk)
                if overflows: self.state.error("format_errors", "Oversized input discarded", overflows)
                packets = []
                for line in lines:
                    if line.startswith(b"#"): continue
                    try: packets.append(self.wire.parse_response(line))
                    except PacketError as exc: self.state.error(exc.kind, str(exc))
            if self.observations is not None:
                self.observations.timing("parser", time.perf_counter_ns() - parser_started_ns)
            for packet in packets:
                if packet["nonce"] != self.nonce or packet["request_id"] != self.request_id:
                    self.state.error("stale_replies", "Discarded response for a different request")
                    continue
                if self.expected_boot is not None and packet['boot_id'] != self.expected_boot:
                    self.state.error('stale_replies', 'Boot identity differs from handshake; re-negotiate')
                    continue
                if self.boot == packet["boot_id"] and self.sequence is not None:
                    difference = (packet["sequence"] - self.sequence) & 0xFFFFFFFF
                    if difference == 0 or difference >= 0x80000000:
                        if difference == 0 and self.observations is not None:
                            self.observations.increment("duplicate_frames")
                        self.state.error("duplicate_sequences", "Duplicate/out-of-order sequence rejected")
                        continue
                    if difference > 1:
                        with self.state.lock:
                            self.state.sequence_gaps += difference - 1
                        if self.observations is not None:
                            self.observations.increment("sequence_gaps", difference - 1)
                elif self.boot is not None and self.boot != packet["boot_id"]:
                    with self.state.lock:
                        self.state.resets += 1
                self.boot, self.sequence = packet["boot_id"], packet["sequence"]
                if self.observations is not None:
                    self.observations.increment("frames_valid")
                self.validated_ns = score_start = time.perf_counter_ns()
                analysis = self.analyzer.process(packet["symbol"], packet["movement_pct"])
                finish_ns = time.perf_counter_ns()
                if self.observations is not None:
                    self.observations.timing("request_classification", finish_ns - start_ns)
                packet.update(analysis)
                packet["latency_us"] = (finish_ns - start_ns) / 1000
                packet["analysis_us"] = (finish_ns - score_start) / 1000
                packet["write_us"] = (written_ns - start_ns) / 1000
                packet["wait_us"] = (received_ns - written_ns) / 1000
                packet["host_us"] = (finish_ns - received_ns) / 1000
                packet['read_us'] = read_total_ns / 1000
                packet['poll_wait_us'] = max(0, (received_ns-written_ns-read_total_ns)/1000)
                packet['validate_us'] = (score_start-received_ns)/1000
                self.last_exchange = time.monotonic()
                # Same-host monotonic clock for optional cross-process workstation timing.
                packet["request_started_ns"] = start_ns
                packet["received_ns"] = received_ns
                packet["classified_ns"] = finish_ns
                return packet
        if not self.stop.is_set():
            self.state.error("timeouts", "No valid matching response before timeout")
            self._reset_parsers()
            self.state.protocol_resets += 1
        return None

    def output(self, row):
        # Never synchronously print, sort percentiles, or write disk in acquisition.
        now = time.monotonic()
        mode = getattr(self.args, "terminal", "tape")
        interval = 1 if mode == "summary" else .1
        printing = self.console_ok and (mode == "all" or now - self.last_print >= interval)
        logging_mode = getattr(self.args, "log", "sampled")
        logging = logging_mode == "all" or (logging_mode == "sampled" and now - self.last_log >= .1)
        if not printing: self.state.output_sampled += 1
        if not logging: self.state.log_sampled += 1
        if not printing and not logging: return
        if printing: self.last_print = now
        if logging: self.last_log = now
        try: self.output_queue.put_nowait((row, printing, logging, time.perf_counter_ns()))
        except queue.Full:
            with self.state.lock:
                self.state.log_dropped += int(logging)
                self.state.output_dropped += int(printing)
            self.state.log_warning = "Output queue full; acquisition continues, selected log/display rows dropped"

    def close_outputs(self):
        """Close only after the owning consumer finishes, including late drains."""
        with self.output_close_lock:
            if self.outputs_closed:
                return
            with self.state.lock:
                if self.state.event_sink == self.enqueue_event:
                    self.state.event_sink = None
            try:
                self.event_file.close()
            finally:
                self.log_handler.close()
                self.logger.removeHandler(self.log_handler)
            self.outputs_closed = True

    def consume_output(self):
        try:
            self._consume_output()
        except Exception as error:
            if self.failure is None:
                self.failure = error
            self.stop.set()
            if self.observations is not None:
                self.observations.event("worker_failure", component="transport", severity="error", reason="fatal")
        finally:
            try:
                self.close_outputs()
            except Exception as cleanup:
                self.cleanup_errors.append(cleanup)
                self.stop.set()

    def _consume_output(self):
        background = getattr(self.args, 'background_cpus', [])
        if background and hasattr(os, 'sched_setaffinity'):
            try:
                os.sched_setaffinity(0, set(background))
            except OSError:
                self.state.log_warning = 'Could not place output thread on housekeeping CPUs'
        while not self.output_done.is_set() or not self.output_queue.empty() or not self.event_queue.empty():
            for _ in range(64):
                try: event = self.event_queue.get_nowait()
                except queue.Empty: break
                try:
                    self.event_file.write(json.dumps(event, allow_nan=False)+'\n')
                    self.event_file.flush()
                    self.state.event_written += 1
                    if event.pop('printing', False) and self.console_ok: print(event['message'], flush=True)
                except (OSError, BrokenPipeError):
                    self.state.event_dropped += 1
                    self.state.log_warning = 'Event output failed; inspect disk/terminal'
                finally: self.event_queue.task_done()
            try: row, printing, logging, queued_ns = self.output_queue.get(timeout=.05)
            except queue.Empty: continue
            output_start_ns = time.perf_counter_ns()
            with self.state.lock:
                self.state.output_queue_us.append((output_start_ns-queued_ns)/1000)
            if logging:
                self.log_handler.failed = False
                self.logger.info(json.dumps(row, separators=(",", ":"), allow_nan=False))
                with self.state.lock:
                    self.state.log_written += int(not self.log_handler.failed)
                    self.state.log_dropped += int(self.log_handler.failed)
            if not printing or not self.console_ok:
                with self.state.lock: self.state.output_us.append((time.perf_counter_ns()-output_start_ns)/1000)
                self.output_queue.task_done()
                continue
            snapshot = self.state.quick()
            z = "n/a" if row["z"] is None else f"{row['z']:+.2f}"
            message = (f"[{row['index']:06d}] {row['symbol']:<8} movement={row['movement_pct']:+.2f}% "
                       f"z={z:>6} decision={row['decision']:<6} latency={row['latency_us']:.0f}us "
                       f"analysis={row['analysis_us']:.1f}us "
                       f"throughput={snapshot['throughput']:.1f} sig/s errors={snapshot['error_count']} "
                       f"history={row['history_n']} seq={row['sequence']}")
            if getattr(self.args, "terminal", "tape") == "summary":
                c = snapshot["counts"]
                message = (f"[LIVE] total={snapshot['total']} BUY={c['BUY']} SELL={c['SELL']} STAY={c['STAY']} "
                           f"rate={snapshot['throughput']:.1f}/s errors={snapshot['error_count']} | " + message)
            try:
                print(message, flush=True)
                self.state.output_written += 1
            except (BrokenPipeError, OSError):
                self.console_ok = False
                self.state.log_warning = "Terminal output closed; hardware processing continues"
                self.state.output_dropped += 1
            finally:
                with self.state.lock: self.state.output_us.append((time.perf_counter_ns()-output_start_ns)/1000)
                self.output_queue.task_done()

    def run(self):
        self.output_thread = Thread(target=self.consume_output, daemon=True, name="output-writer")
        retry_delay=1.0
        attempts = 0
        try:
            self.output_thread.start()
            while not self.stop.is_set():
                connection = None
                port = None
                attempt_source_kind = "physical_usb"
                try:
                    if self.observations is not None:
                        self.observations.increment("connection_attempts")
                        self.observations.event("transport_opening", component="transport", reason="opening")
                        if attempts:
                            self.observations.increment("reconnect_attempts")
                            self.observations.event("reconnect_started", component="transport", reason="reconnecting")
                    attempts += 1
                    if self.adapter_factory is None:
                        port = choose_port(self.args.port)
                        self.state.status("CONNECTING", "Opening serial port; waiting for ESP32 boot", port)
                        connection = open_connection(port, self.args.timeout, self.base_baud)
                    else:
                        connection = self.adapter_factory()
                        if not self._adapter(connection):
                            raise TypeError("Transport does not implement the required contract")
                        self.state.connection_kind = connection.source_kind
                        source = self.state.connection_kind
                        attempt_source_kind = source if type(source) is str and source in (
                            "physical_usb", "software_fixture", "custom") else "unknown"
                        connection.open(self.stop)
                        self._configure(connection, self.base_baud)
                    # A disconnected ESP32 may still be at the last negotiated speed.
                    # Silence longer than idle expiry, always reopen the BASE baud.
                    if self.stop.wait(max(RECOVERY_SECONDS, self.args.boot_wait)): break
                    self._reset(connection)
                    self._write(connection, b"\n")
                    self.nonce, self.request_id = secrets.randbits(32), 0
                    self._reset_parsers()
                    self.state.protocol_resets += 1
                    self.negotiate(connection)
                    if self.stop.is_set():
                        break
                    self._begin_epoch()
                    details = ([p for p in ports() if p["device"] == os.path.realpath(port)]
                               if port is not None else [])
                    if details:
                        self.state.serial_description = details[0]["description"]
                    with self.state.lock:
                        self.state.connections += 1
                    if self.observations is not None:
                        self.observations.increment("connections")
                        self.observations.event("transport_opened", component="transport", reason="negotiated")
                        if attempts > 1:
                            self.observations.event("reconnect_completed", component="transport", reason="negotiated")
                    self.observed_source_kind = attempt_source_kind
                    self.ready.set()
                    failures = 0
                    while not self.stop.is_set():
                        cycle = time.monotonic()
                        row = self.exchange(connection)
                        warming = any(len(w) < 128 for w in self.analyzer.windows.values())
                        rate = self.args.warmup_rate if warming else self.args.rate
                        with self.state.lock:
                            self.state.stale_seconds = max(1.5, 2 / rate) if rate > 0 else 1.5
                        if row is None:
                            failures += 1
                            self.state.status("NO VALID DATA", "No matching CRC-valid response; retrying", port)
                            self.notice("[LINK] NO VALID DATA — check firmware, baud rate, and USB cable")
                            if failures >= 3:
                                raise _ResponseTimeouts("Three consecutive response timeouts")
                        else:
                            failures = 0
                            retry_delay=1.0
                            histories = {s: len(w) for s, w in self.analyzer.windows.items()}
                            if self.sample_buffer is not None:
                                accepted_ns = self.sample_buffer.publish(self.state, row, histories,
                                                                         self.state.connection_kind)
                                if self.stage_times is not None:
                                    self.stage_times.record(row["received_ns"], self.validated_ns,
                                                            row["classified_ns"], accepted_ns)
                            else:
                                self.state.add(row, histories)
                            self.output(row)
                        if rate > 0: self.stop.wait(max(0, cycle + 1 / rate - time.monotonic()))
                except (OSError, serial.SerialException, ValueError) as exc:
                    # Missing ports aren't counted as a fresh packet error on each scan.
                    was_ready = self.ready.is_set()
                    self.ready.clear()
                    if not self.stop.is_set():
                        if isinstance(exc, (OSError, serial.SerialException)):
                            self._observe_transport_failure(timeout=isinstance(exc, _ResponseTimeouts))
                        elif self.observations is not None:
                            self.observations.event("operation_failure", component="transport",
                                                    severity="warning", reason="invalid_data")
                        if self.observations is not None and was_ready:
                            self.observations.increment('disconnections')
                    self.cleanup_errors.extend(getattr(exc, "cleanup_errors", ()))
                    self.pending_cleanup.extend(getattr(exc, "pending_cleanup", ()))
                    if self.pending_cleanup:
                        raise
                    if self.stop.is_set() and isinstance(exc, InterruptedError):
                        break
                    if connection is not None and (self._adapter(connection) or getattr(connection, "is_open", False)):
                        self.state.error("io_errors", str(exc))
                    self._end_epoch("stopped" if self.stop.is_set() else
                                    "timeout" if isinstance(exc, _ResponseTimeouts) else "failure")
                    self.state.status("HARDWARE DISCONNECTED", str(exc), port)
                    self.notice("[LINK] HARDWARE DISCONNECTED — " + str(exc))
                finally:
                    original_error = sys.exc_info()[1]
                    self.ready.clear()
                    if connection is not None:
                        try:
                            connection.close()
                        except Exception as cleanup_error:
                            self.cleanup_errors.append(cleanup_error)
                            self.pending_cleanup.append(connection)
                            if original_error is not None:
                                self.failure = original_error
                            if original_error is None:
                                raise
                        finally:
                            if self._adapter(connection):
                                self.cleanup_errors.extend(getattr(connection, "cleanup_errors", ()))
                if self.pending_cleanup:
                    raise RuntimeError("Connection cleanup incomplete")
                self.stop.wait(retry_delay)
                retry_delay=min(16.,retry_delay*2)
        except Exception as exc:
            if self.failure is None:
                self.failure = exc
            if self.observations is not None:
                self.observations.event("worker_failure", component="transport", severity="error", reason="fatal")
            self.state.error("io_errors", "Receiver stopped: " + repr(exc))
            self._end_epoch("failure")
            self.state.status("HARDWARE DISCONNECTED", "Receiver stopped: " + repr(exc))
            self.notice("[FATAL] Receiver stopped; restart after fixing: " + repr(exc))
        finally:
            self.ready.clear()
            self._end_epoch("stopped")
            if self.sample_buffer is not None:
                self.sample_buffer.close()
            self.output_done.set()
            if self.output_thread and self.output_thread.ident is not None:
                self.output_thread.join(timeout=3)
            try:
                self.analyzer.save(self.args.run_dir / "history.csv")
            except OSError as exc:
                self.cleanup_errors.append(exc)
                self.state.log_warning = "History could not be saved: " + str(exc)
            if not self.output_thread or not self.output_thread.is_alive():
                try:
                    self.close_outputs()
                except Exception as cleanup:
                    self.cleanup_errors.append(cleanup)
            else:
                self.state.log_warning = "Output writer did not drain before shutdown; inspect saved evidence"


def health_loop(state, stop):
    while not stop.is_set():
        health = {"power": "UNKNOWN", "temperature_c": None, "throttled": None}
        try:
            raw = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True,
                                 timeout=1, check=True).stdout.strip()
            value = int(raw.split("=")[1], 16)
            health["throttled"] = raw
            health["power"] = ("UNDERVOLTAGE NOW" if value & 1 else
                               "THROTTLING NOW" if value & 0xE else
                               "PAST POWER/THERMAL EVENT" if value & 0xF0000 else "OK")
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            pass
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as file:
                health["temperature_c"] = round(int(file.read()) / 1000, 1)
        except (OSError, ValueError):
            pass
        try:
            import resource
            usage = resource.getrusage(resource.RUSAGE_SELF)
            health['process_cpu_seconds'] = usage.ru_utime + usage.ru_stime
            health['process_max_rss_kib'] = usage.ru_maxrss
        except (ImportError, OSError): pass
        health['sampled_monotonic_ns'] = time.perf_counter_ns()
        with state.lock:
            state.health = health
            state.health_samples.append(health.copy())
        stop.wait(5)

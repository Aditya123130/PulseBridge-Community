"""Bounded CLI adapters over the public research SDK; no transport backend here."""
import argparse
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import fields, is_dataclass
import math
from pathlib import Path
import signal
import sys
import threading
import time
from typing import Any


class CommandError(ValueError):
    def __init__(self, code, exit_code=2, data=None):
        self.code, self.exit_code, self.data = code, exit_code, data
        super().__init__(code)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's message can contain user paths or confidential argument text.
        raise CommandError('invalid_arguments')


def _integer(low, high):
    def parse(value):
        try:
            result = int(value)
        except ValueError:
            raise argparse.ArgumentTypeError('integer required') from None
        if str(result) != value or not low <= result <= high:
            raise argparse.ArgumentTypeError('integer outside bounds')
        return result
    return parse


def _seconds(value):
    try:
        result = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError('finite seconds required') from None
    if not math.isfinite(result) or not 0 < result <= 86400:
        raise argparse.ArgumentTypeError('seconds must be positive and at most 86400')
    return result


def _plain(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _plain(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, frozenset)):
        return [_plain(item) for item in value]
    return value


def _parser(command):
    parser = Parser(prog='pulsebridge ' + command, description=__doc__)
    parser.add_argument('--json', action='store_true', help='Single versioned JSON object (also the default).')
    if command in ('capture', 'diagnostics', 'evidence'):
        choices = {'capture': ('record', 'inspect', 'verify', 'recover', 'export', 'engines'),
                   'diagnostics': ('analyze', 'compare'), 'evidence': ('export', 'verify')}
        parser.add_argument('action', choices=choices[command])
    parser.add_argument('--input', type=Path, help='Explicit input capture, result, observation or evidence JSON.')
    parser.add_argument('--output', type=Path, help='New output file; existing destinations are never overwritten.')
    parser.add_argument('--left', type=Path)
    parser.add_argument('--right', type=Path)
    parser.add_argument('--comparison', type=Path, help='Validated comparison JSON to include in an evidence bundle.')
    parser.add_argument('--campaign', type=Path, help='Strict FaultCampaign JSON; none/omit/duplicate/alter only.')
    parser.add_argument('--timeout', type=_seconds, default=20, help='Finite experiment/control deadline in seconds.')
    parser.add_argument('--seconds', type=_seconds, default=10, help='Finite acquisition duration in seconds, at most 86400.')
    parser.add_argument('--samples', type=_integer(1, 1000000), help='Stop after this many SDK sample deliveries (also bounded by --seconds).')
    parser.add_argument('--session-id', help='Bounded structured-event session filter; never relabels event identity.')
    parser.add_argument('--config', type=Path, help='ClientConfig JSON; environment and explicit overrides retain SDK precedence.')
    for name in ('backend', 'port', 'profile'):
        parser.add_argument('--' + name, default=argparse.SUPPRESS)
    parser.add_argument('--board-profile', type=_integer(1, 5), default=argparse.SUPPRESS)
    for name in ('rate', 'warmup-rate', 'threshold', 'boot-wait'):
        parser.add_argument('--' + name, type=float, default=argparse.SUPPRESS)
    parser.add_argument('--max-bytes', type=_integer(1, 1 << 30), default=256 * 1024 * 1024)
    parser.add_argument('--engine', choices=('auto', 'python', 'native'), default='auto',
                        help='Capture engine; auto prefers native and falls back to python if it is unavailable.')
    parser.add_argument('--first', type=_integer(1, (1 << 64) - 1), default=1)
    parser.add_argument('--last', type=_integer(1, (1 << 64) - 1))
    parser.add_argument('--max-records', type=_integer(1, 10000), default=10000)
    parser.add_argument('--format', default='json', help='Only json is supported; archives and CSV are unsupported.')
    parser.add_argument('--descriptive', action='store_true', help='Permit explicitly descriptive capture comparison.')
    parser.add_argument('--result', action='store_true', help='Analyze validated retained historical result findings instead of executing a capture.')
    parser.add_argument('--captures', action='store_true', help='Compare strict captures instead of saved result JSON.')
    parser.add_argument('--durable', action='store_true', help='Request actual fsync for exported files; no power-loss guarantee.')
    return parser


def _require(args, *names):
    if any(getattr(args, name) is None for name in names):
        raise CommandError('missing_required_arguments')


def _validate_options(command, args, argv):
    """Reject options outside an operation instead of silently discarding them."""
    output = {'--output', '--durable'}
    acquisition = {'--config', '--backend', '--port', '--profile', '--board-profile',
                   '--rate', '--warmup-rate', '--threshold', '--boot-wait',
                   '--samples', '--seconds', '--timeout'}
    comparison = {'--left', '--right', '--captures', '--descriptive'} | output
    allowed = {
        ('metrics', None): acquisition | output,
        ('events', None): acquisition | output | {'--session-id'},
        ('capture', 'record'): acquisition | {'--output', '--max-bytes', '--engine'},
        ('capture', 'engines'): set(),
        ('capture', 'inspect'): {'--input'},
        ('capture', 'verify'): {'--input'},
        ('capture', 'recover'): {'--input', '--output'},
        ('capture', 'export'): {'--input', '--first', '--last', '--max-records', '--format'} | output,
        ('replay', None): {'--input', '--timeout'} | output,
        ('fault', None): {'--input', '--campaign', '--timeout'} | output,
        ('diagnostics', 'analyze'): {'--input', '--result', '--timeout'} | output,
        ('diagnostics', 'compare'): comparison,
        ('compare', None): comparison,
        ('evidence', 'export'): {'--input', '--right', '--comparison', '--format'} | output,
        ('evidence', 'verify'): {'--input'},
    }[(command, getattr(args, 'action', None))] | {'--json', '--help'}
    if any(option.split('=', 1)[0] not in allowed for option in argv if option.startswith('--')):
        raise CommandError('unsupported_arguments')


def _read_bytes(path, limit=8 * 1024 * 1024):
    import os
    import stat
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    fd = os.open(path, flags)
    try:
        stream = os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise
    with stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise CommandError('regular_input_required', 4)
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise CommandError('input_limit', 4)
    return content


def _read(path, limit=8 * 1024 * 1024):
    from .research_models import parse_json
    return parse_json(_read_bytes(path, limit), max_bytes=limit)


def _result(path):
    from .research_models import ExperimentResult, MAX_RESULT_BYTES
    return ExperimentResult.from_dict(_read(path, MAX_RESULT_BYTES))


def _publish(args, data, *, sources=(), cancel_event=None):
    if args.output is not None:
        from .exports import write_export
        from .research_models import canonical_json
        write_export(args.output, canonical_json(data), sources=sources,
                     cancel_event=cancel_event, durable=args.durable)
    return data


_CAPTURE_MARGIN_S = 5.0
_CAPTURE_MAXIMUM_S = 86400.0


def _capture_window(seconds):
    """Return (acquisition seconds, capture duration limit).

    The capture clock starts before the command's own deadline. With equal values
    the limit always expired first, so a planned end looked like a failure. The
    limit stays a backstop behind the planned stop. Only requests within the
    margin of the SDK maximum acquire for slightly less than requested.
    """
    window = min(seconds, _CAPTURE_MAXIMUM_S - _CAPTURE_MARGIN_S)
    return window, window + _CAPTURE_MARGIN_S


class _StopRequest:
    """A flag that a signal handler may set at any moment.

    threading.Event.set() takes a lock: a second signal inside it would wait for itself.
    """
    _set = False

    def set(self):
        self._set = True

    def is_set(self):
        return self._set


@contextmanager
def _interrupts_ask_for_a_stop(stop):
    """Let every Ctrl-C ask for a stop, and raise none of them as KeyboardInterrupt.

    Python can raise KeyboardInterrupt between taking a lock and entering its with block. The
    lock then stays taken, and closing the client would wait for it without end. Every wait
    inside is bounded or repeated until the writer has ended, so no Ctrl-C is needed to break
    one; reading the configuration can wait without end and stays outside. SIGTERM still ends the process at once and leaves a recoverable file.
    """
    if (threading.current_thread() is not threading.main_thread()
            or signal.getsignal(signal.SIGINT) is not signal.default_int_handler):
        yield
        return

    def request(number, frame):
        stop.set()
    signal.signal(signal.SIGINT, request)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, signal.default_int_handler)


def _acquisition_config(args, recording):
    from . import ClientConfig
    overrides = {key: getattr(args, key) for key in
                 ('backend', 'port', 'profile', 'board_profile', 'rate', 'warmup_rate', 'threshold', 'boot_wait')
                 if hasattr(args, key)}
    config = ClientConfig.from_sources(args.config, overrides=overrides)
    if recording and args.engine == 'native':
        from . import capture_engines
        if not capture_engines()['native']:
            raise CommandError('capture_engine_unavailable', 3)
    return config


def _acquire(args, config, recording, cancelled, *, event_mode=False):
    from . import Client, CaptureConfig, SampleTimeout, ShutdownError
    client = Client(config)
    handle = None
    status = None
    observation = None
    subscription = None
    event_data = None
    interrupted = False
    failure = None
    count = 0
    seconds = args.seconds
    try:
        client.open(timeout=min(args.timeout, 5))
        if event_mode:
            subscription = client.events(capacity=16)
        if recording and not cancelled.is_set():  # A stop during the opening leaves no file.
            seconds, limit = _capture_window(args.seconds)
            handle = client.start_capture(args.output, config=CaptureConfig(max_file_bytes=args.max_bytes,
                                                                          max_duration_s=limit), engine=args.engine)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and (args.samples is None or count < args.samples):
            if cancelled.is_set():
                interrupted = True
                break
            try:
                client.read_sample(timeout=min(.25, max(.001, deadline - time.monotonic())))
                count += 1
            except SampleTimeout:
                continue
        observation = client.observability()
        if subscription is not None:
            from . import EventTimeout
            items = []
            for _ in range(16):
                try:
                    item = subscription.get(0)
                except EventTimeout:
                    break
                if args.session_id is None or item.session_id == args.session_id:
                    items.append(_plain(item))
            event_data = dict(format='pulsebridge.events', schema_version=1,
                session_id=observation.session_id, generation=observation.generation,
                source_kind=observation.source_kind, filter_session_id=args.session_id,
                subscription_boundary='after_open; earlier events unavailable',
                items=items, accounting=_plain(subscription.status()))
    except KeyboardInterrupt:
        cancelled.set()
        interrupted = True
    except BaseException as exc:
        if cancelled.is_set() and handle is None:
            interrupted = True  # Stopped by the user before anything was recorded.
        else:
            failure = exc
    finally:
        interrupted = interrupted or cancelled.is_set()
        if subscription is not None:
            subscription.close()
        if handle is not None:
            while True:
                try:
                    # Polling keeps ownership until the writer ends. SDK stop()
                    # would record the first elapsed poll as a permanent
                    # shutdown failure, although this loop never gives up.
                    interrupted = interrupted or cancelled.is_set()
                    handle._request_stop(interrupted or failure is not None)
                    status = handle._poll(.5)
                    if not status.writer_alive:
                        break
                    print('cleanup_pending: capture writer remains owned', file=sys.stderr)
                except KeyboardInterrupt:
                    interrupted = True
                    cancelled.set()
        while True:
            try:
                client.close(timeout=.5)
                break
            except (ShutdownError, KeyboardInterrupt):
                print('cleanup_pending: acquisition remains owned', file=sys.stderr)
                cancelled.set()
                interrupted = True
        interrupted = interrupted or cancelled.is_set()
    if failure is not None:
        raise failure
    if event_mode:
        data = event_data
    elif recording:
        data = _plain(status)
    elif observation is not None:
        from .experiment import result_from_observation
        data = result_from_observation(observation).to_dict()
    else:
        data = None
    if interrupted:
        raise CommandError('interrupted', 130, data)
    if args.samples is not None and count < args.samples:
        raise CommandError('acquisition_incomplete', 4, data)
    if recording and status is None:
        raise CommandError('capture_status_unavailable', 5)
    if recording and status is not None and (not status.complete or status.primary_error or status.cleanup_error or status.shutdown_error):
        raise CommandError('capture_incomplete', 4, data)
    return data


def _run(command, args, cancelled):
    if args.format != 'json':
        raise CommandError('unsupported_format', 3)
    action = getattr(args, 'action', None)
    if command in ('metrics', 'events') or (command == 'capture' and action == 'record'):
        if command == 'capture':
            _require(args, 'output')
        if args.session_id is not None and (command != 'events' or not 1 <= len(args.session_id) <= 128):
            raise CommandError('invalid_session_filter')
        stop = _StopRequest()
        config = _acquisition_config(args, command == 'capture')
        with _interrupts_ask_for_a_stop(stop):
            result = _acquire(args, config, command == 'capture', stop, event_mode=command == 'events')
        if stop.is_set():  # Too late to shorten the acquisition; the result is reported, not published.
            raise CommandError('interrupted', 130, result)
        return result if command == 'capture' else _publish(args, result, cancel_event=cancelled)
    if command == 'capture' and action == 'engines':
        from . import capture_engines
        return dict(format='pulsebridge.capture.engines', schema_version=1, **capture_engines())
    if command == 'capture':
        _require(args, 'input')
        if action == 'inspect':
            from .capture_tools import inspect_capture
            result = inspect_capture(args.input, cancel_event=cancelled)
            if result.get('state') in ('invalid', 'incomplete'):
                raise CommandError('capture_incomplete_or_invalid', 4, result)
            return result
        if action == 'verify':
            from . import CaptureReader
            return _plain(CaptureReader(args.input).verify(cancel_event=cancelled))
        if action == 'recover':
            from . import recover_capture
            _require(args, 'output')
            # Recovery output is deliberately incomplete; it never gains a footer.
            report = _plain(recover_capture(args.input, args.output))
            report.pop('destination', None)
            return report
        from .capture_tools import export_records
        _require(args, 'output')
        return export_records(args.input, args.output, first=args.first, last=args.last,
                              max_records=args.max_records, cancel_event=cancelled, durable=args.durable)
    if command in ('replay', 'fault'):
        from .experiment import execute_experiment
        from . import FaultCampaign
        _require(args, 'input')
        campaign = None
        if command == 'fault':
            _require(args, 'campaign')
            try:
                campaign = FaultCampaign.from_dict(_read(args.campaign, 16384))
            except ValueError as exc:
                raise CommandError('invalid_campaign') from exc
        result = execute_experiment(args.input, campaign=campaign, cancel_event=cancelled, timeout=args.timeout)
        data = result.to_dict()
        _publish(args, data, sources=(args.input,), cancel_event=cancelled)
        if not data['execution']['complete'] or not data['execution']['cleanup_complete']:
            raise CommandError('experiment_incomplete', 130 if cancelled.is_set() else 4, data)
        return data
    if command == 'compare' or (command == 'diagnostics' and action == 'compare'):
        from .comparison import compare_results, compare_captures
        _require(args, 'left', 'right')
        result = (compare_captures(args.left, args.right, descriptive=args.descriptive, cancel_event=cancelled)
                  if args.captures else compare_results(_result(args.left), _result(args.right)))
        return _publish(args, result, sources=(args.left, args.right), cancel_event=cancelled)
    if command == 'diagnostics':
        _require(args, 'input')
        # A validated result contains actual retained findings and accounting.
        # Re-reading it does not fabricate a fresh acquisition observation.
        if args.result:
            result = _result(args.input).to_dict()
        else:
            from .experiment import execute_experiment
            result = execute_experiment(args.input, cancel_event=cancelled, timeout=args.timeout).to_dict()
        data = dict(result_id=result['result_id'], source=result['source'],
                    diagnostics=result['diagnostics'], evaluation='retained_historical_findings' if args.result else 'executed_capture')
        return _publish(args, data, sources=(args.input,), cancel_event=cancelled)
    if command == 'evidence':
        from .evidence import export_bundle, verify_bundle
        _require(args, 'input')
        if action == 'export':
            _require(args, 'output')
            results = (_result(args.input),) + ((_result(args.right),) if args.right else ())
            comparison = _read(args.comparison, 65536) if args.comparison else None
            return export_bundle(args.output, results, comparison=comparison, cancel_event=cancelled, durable=args.durable)
        # Verify original bytes; canonical reserialization cannot hide mutations.
        content = _read_bytes(args.input)
        return verify_bundle(content)
    raise CommandError('unsupported_operation', 3)


def main(command, argv):
    """Run one additive command with one bounded JSON terminal response."""
    if command == 'studio':
        from .studio import main as studio
        return studio(argv)
    cancelled = threading.Event()
    try:
        args = _parser(command).parse_args(argv)
        _validate_options(command, args, argv)
        data = _run(command, args, cancelled)
        envelope: dict[str, Any] = dict(schema_version=1, ok=True, data=data)
        code = 0
    except KeyboardInterrupt:
        cancelled.set()
        envelope = dict(schema_version=1, ok=False, error=dict(code='interrupted'))
        code = 130
    except CommandError as exc:
        code = exc.exit_code
        envelope = dict(schema_version=1, ok=False, error=dict(code=exc.code))
        if exc.data is not None:
            envelope['data'] = exc.data
    except Exception as exc:
        from .errors import ConfigurationError
        from .capture_models import CaptureFormatError, CaptureCancelledError
        from .research_models import ResearchError
        code, error = 5, 'operation_failed'
        if isinstance(exc, ConfigurationError):
            code, error = 2, 'invalid_configuration'
        elif isinstance(exc, CaptureCancelledError):
            code, error = 130, 'interrupted'
        elif isinstance(exc, CaptureFormatError):
            code, error = 4, 'invalid_or_incomplete_capture'
        elif isinstance(exc, ResearchError):
            if exc.owner is not None:
                while True:
                    try:
                        if exc.owner.close(timeout=.5):
                            break
                        print('cleanup_pending: research resources remain owned', file=sys.stderr)
                    except KeyboardInterrupt:
                        cancelled.set()
            error = exc.code
            code = 130 if cancelled.is_set() or 'cancel' in error else 3 if 'unsupported' in error or error == 'secure_destination_unavailable' else 4
            if code not in (3, 130) and any(word in error for word in ('write', 'cleanup', 'destination', 'output_exists', 'export_limit', 'io_failed')):
                code = 5
        elif isinstance(exc, ValueError):
            code, error = 2, 'invalid_configuration'
        envelope = dict(schema_version=1, ok=False, error=dict(code=error))
    if code:
        print(envelope['error']['code'], file=sys.stderr)
    from .research_models import canonical_json
    try:
        encoded = canonical_json(envelope, max_bytes=8 * 1024 * 1024)
    except ValueError:
        code = 5
        encoded = b'{"error":{"code":"response_limit"},"ok":false,"schema_version":1}'
        print('response_limit', file=sys.stderr)
    sys.stdout.write(encoded.decode('utf-8') + '\n')
    return code

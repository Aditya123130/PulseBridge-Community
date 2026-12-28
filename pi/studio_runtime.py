"""Session control and bounded snapshots for Studio (V8.5 A7).

One control thread carries out one command at a time; one sampler thread takes one reading
per period for all pages. Neither calls the SDK while holding the lock, so a slow link, disk
or browser never blocks another request, and nothing here runs in the acquisition path.

Every buffer has a fixed size. What a page did not see is counted and named separately from
what a recording lost. A value that does not exist is None with a reason, never zero.
"""
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
import os
import secrets
import threading
import time
from typing import Any

from .capture_models import WAKE_POLICIES, CaptureConfig, CaptureError
from .config import ClientConfig
from .errors import ConfigurationError, ConnectionError, InvalidStateError, SampleTimeout, ShutdownError
from .native_session import session_engines
from .protocol import PROFILES
from .session import Client
from .studio_experiment import Experiment
from .studio_models import StudioError

PERIOD = 1.0
STALE_PERIODS = 3
HISTORY, HISTORY_PAGE = 300, 60
RECORDS, RECORDS_PAGE = 512, 100
READ_LIMIT = 128
IDLE_AFTER, IDLE_PERIODS = 10, 5  # Without a page for 10 periods, one reading in 5 periods is enough.
COMMANDS, PROBLEMS = 16, 64
OPEN_TIMEOUT = CLOSE_TIMEOUT = 5.0
FILE_LIMIT_MIB = 256

COMMAND_ACTIONS = frozenset(('connect', 'disconnect', 'record_start', 'record_stop', 'experiment_run'))
_ERROR_CODES = (
    (ConfigurationError, 'invalid_configuration'), (ConnectionError, 'connection_failed'),
    (ShutdownError, 'cleanup_incomplete'), (InvalidStateError, 'invalid_state'),
    (CaptureError, 'recording_failed'), (FileExistsError, 'recording_exists'), (OSError, 'file_error'),
    (ValueError, 'invalid_options'))


def error_code(error):
    """A fixed word for an exception. Its text can hold paths or port names, so it stays here."""
    return next((code for kind, code in _ERROR_CODES if isinstance(error, kind)), 'internal_error')


def _choice(values, name, allowed, default):
    value = values.get(name, default)
    if type(value) not in (str, type(None)) or value not in allowed:
        raise StudioError('invalid_' + name, 422)
    return value


def _known(values, allowed):
    if type(values) is not dict or set(values) - allowed:
        raise StudioError('unknown_arguments')


def _link_lost(raw):
    """The session is open, but the device does not answer. The Python engine goes on trying."""
    return raw.get('phase') == 'open' and raw.get('connected') is False


def process_resources():
    """CPU time and resident memory of the whole server process, from the operating system."""
    resident = None
    try:
        statm = os.open('/proc/self/statm', os.O_RDONLY)
        try:
            resident = int(os.read(statm, 256).split()[1]) * os.sysconf('SC_PAGE_SIZE')
        finally:
            os.close(statm)
    except (OSError, ValueError, IndexError):
        pass
    return time.process_time_ns(), resident


@dataclass
class _Command:
    request_id: str
    action: str
    work: Any
    states: tuple
    state: str = 'pending'
    error: str | None = None
    cancelled: bool = False

    def public(self):
        return dict(request_id=self.request_id, action=self.action, state=self.state, error=self.error)


@dataclass
class _Session:
    client: Any
    options: dict
    state: str = 'connecting'
    error: str | None = None
    cancelled: bool = False
    capture: Any = None
    recording: dict | None = None


@dataclass(frozen=True)
class _Point:
    """One reading. Differences are taken only within one session."""
    number: int
    taken_ns: int
    cpu_ns: int
    key: str | None
    requests: int | None
    samples: int | None
    values: Mapping = field(default_factory=dict)


def _stage(raw):
    """A stage without the empty histogram buckets: [bit length, count] of the used ones."""
    result = {name: value for name, value in raw.items() if name != 'buckets'}
    if 'buckets' in raw:
        result['buckets'] = [[bit, count] for bit, count in enumerate(raw['buckets']) if count]
    return result


def _capture_view(raw, timing=True):
    """What a page gets of a recording. Without timing the distributions are left out."""
    stages = raw.get('stage_timing')
    if stages and not timing:
        stages = {**stages, 'stages': {}}
    elif stages:
        stages = {**stages, 'stages': {name: _stage(item) for name, item in stages['stages'].items()}}
    return {**raw, 'stage_timing': stages}


class StudioRuntime:
    """Sessions that Studio starts itself, or a read-only view of a client it was given.

    With client the session belongs to the program that made it: Studio neither controls it
    nor takes records from it, because they are the program's.
    """

    def __init__(self, capture_root=None, *, launch=None, client=None, on_recording=None, period=PERIOD,
                 client_factory=Client, clock=time.monotonic_ns):
        self.owned = client is None
        self.boot = secrets.token_hex(8)
        self._root = None if capture_root is None else Path(os.path.realpath(capture_root))
        self._launch = dict(backend='simulator', port='auto', engine='python', profile='fast', rate=100.0)
        self._launch.update(launch or {})
        self.on_recording = on_recording
        self.period = period
        self._period_ns = int(period * 1e9)
        self._asked_ns = clock()  # When a page last asked.
        self._timing_asked_ns: int | None = None  # When a page last asked for time distributions.
        self._factory = client_factory
        self._clock = clock
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._reading = threading.Lock()  # One reading at a time; never held with _lock wanted by SDK calls.
        self._stop = threading.Event()
        self._session = None if client is None else _Session(client, {}, 'attached')
        self._commands: deque = deque(maxlen=COMMANDS)
        self._active: _Command | None = None
        self._experiment: Experiment | None = None
        self._threads: list = []
        self._points: deque = deque(maxlen=HISTORY)
        self._records: deque = deque(maxlen=RECORDS)
        self._recorded = 0
        self._number = 0
        self._latest: dict | None = None
        self._problems: deque = deque(maxlen=PROBLEMS)
        self._problem_count = 0
        self._seen: tuple = ()

    # Lifecycle -----------------------------------------------------------------------------

    def start(self):
        """Start the two threads. Without them a view takes its own reading when one is due."""
        with self._lock:
            if self._threads or self._stop.is_set():
                raise StudioError('runtime_already_started', 409)
            self._threads = [threading.Thread(target=target, name=name, daemon=True) for target, name in (
                (self._control, 'studio-control'), (self._sample_loop, 'studio-sampler'))]
        for thread in self._threads:
            thread.start()
        return self

    def close(self, timeout=2.0):
        """Stop commands, recording and session. False means that something still has to end."""
        self._stop.set()
        with self._lock:
            active, session = self._active, self._session
            self._wake.notify_all()
        if active is not None:
            self._interrupt(active)
        deadline = time.monotonic() + timeout
        for thread in self._threads:
            thread.join(max(0, deadline - time.monotonic()))
        if any(thread.is_alive() for thread in self._threads):
            return False
        if not self.owned or session is None or session.state in ('closed', 'failed'):
            return True
        try:
            self._disconnect()
        except Exception as error:
            self._problem('session', error_code(error))
            return False
        return True

    @property
    def client(self):
        """The client of the present session, or None."""
        with self._lock:
            session = self._session
        return session.client if session is not None and session.state in ('open', 'attached') else None

    # Commands ------------------------------------------------------------------------------

    def submit(self, request_id, action, values):
        """Check a command completely, then queue it. The answer never means that it is done."""
        if not self.owned:
            raise StudioError('session_owned_elsewhere', 409)
        states, work = getattr(self, '_plan_' + action)(values)
        self._require(states)
        with self._lock:
            if self._stop.is_set() or not self._threads:
                raise StudioError('runtime_closed', 409)
            if self._active is not None:
                raise StudioError('runtime_busy', 409)
            command = _Command(request_id, action, work, states)
            self._active = command
            if action == 'experiment_run':
                self._experiment = work
            self._commands.append(command)
            self._wake.notify_all()
        return dict(pending=True, command=command.public())

    def cancel(self, values):
        """Cancel the running connect or experiment. Other commands end by themselves."""
        _known(values, set())
        with self._lock:
            command = self._active
        if command is None:
            raise StudioError('nothing_to_cancel', 409)
        if command.action not in ('connect', 'experiment_run'):
            raise StudioError('not_cancellable', 409)
        self._interrupt(command)
        return dict(pending=True, command=command.public())

    def _interrupt(self, command):
        command.cancelled = True
        if command.action == 'experiment_run':
            with self._lock:
                work = command.work
            if work is not None:  # None: it ended just now.
                work.cancel()
        elif command.action == 'connect':
            with self._lock:
                session = self._session
            if session is not None and session.state == 'connecting':
                try:
                    session.client.close(timeout=.5)
                except Exception as error:  # The control thread still owns the clean-up.
                    self._problem('session', error_code(error))

    def _control(self):
        while True:
            with self._wake:
                self._wake.wait_for(lambda: self._active is not None or self._stop.is_set())
                command = self._active
            if command is None:
                return
            try:
                if command.cancelled or self._stop.is_set():
                    raise StudioError('cancelled')
                self._require(command.states)  # Another command may have ended since the check.
                command.work()
                error = None
            except StudioError as failure:
                error = failure.code
            except Exception as failure:
                error = error_code(failure)
            if command.action == 'experiment_run' and error is not None:
                command.work.abandon()
            if error is not None:
                self._problem(command.action, error)
            with self._lock:
                command.state, command.error = ('accepted', None) if error is None else ('failed', error)
                command.work = None
                self._active = None

    def _problem(self, area, code):
        with self._lock:
            self._problem_count += 1
            self._problems.append(dict(number=self._problem_count, at_ns=self._clock(), area=area, code=code))

    # Session -------------------------------------------------------------------------------

    def ports(self):
        """Serial devices found now, and the one given when Studio was started."""
        try:
            found = [device.port for device in Client.devices()][:64]
        except Exception:
            found = []
        extra = self._launch['port']
        return sorted({*found, *([extra] if extra != 'auto' else [])})

    def options(self, values):
        """What a connect form can offer. Looking for devices opens none of them."""
        _known(values, set())
        return dict(ports=['auto', *self.ports()], engines=session_engines(), profiles=list(PROFILES),
                    policies=list(WAKE_POLICIES), defaults=dict(self._launch), limit_mib=FILE_LIMIT_MIB)

    def configuration(self, values):
        """The validated client for a connect request. Building it opens nothing."""
        _known(values, {'backend', 'port', 'engine', 'profile', 'rate', 'timeout', 'threshold', 'board_profile',
                        'boot_wait'})
        launch = self._launch
        backend = _choice(values, 'backend', ('simulator', 'serial'), launch['backend'])
        engine = _choice(values, 'engine', ('python', 'native'), launch['engine'])
        port = values.get('port', launch['port'] if backend == launch['backend'] else 'auto')
        if type(port) is not str or (port != 'auto' and port != launch['port'] and port not in self.ports()):
            raise StudioError('port_not_listed', 422)
        if engine == 'native':
            reason = session_engines()['native_unavailable']
            if reason is not None:
                raise StudioError('native_engine_unavailable', 409)
        rate = values.get('rate', launch['rate'])
        options = {name: values[name] for name in ('timeout', 'threshold', 'board_profile') if name in values}
        try:
            profile = values.get('profile', launch['profile'])
            if rate is None and engine == 'native' and profile in PROFILES:
                rate = PROFILES[profile][1]  # This engine has one rate for the whole session.
            config = ClientConfig(backend=backend, port=port, profile=profile, rate=rate, warmup_rate=rate,
                                  boot_wait=values.get('boot_wait', 0), **options)
            return self._factory(config, engine=engine)
        except (TypeError, ValueError):
            raise StudioError('invalid_configuration', 422) from None

    def _plan_connect(self, values):
        client = self.configuration(values)
        return ('closed', 'failed', None), lambda: self.connect(client)

    def _require(self, states):
        with self._lock:
            state = None if self._session is None else self._session.state
        if state not in states:
            raise StudioError('session_already_open' if None in states else 'session_not_open', 409)

    def connect(self, client):
        """Open client as the present session. The caller sees the failure; so does every page."""
        session = _Session(client, client.config.as_dict())
        with self._lock:
            self._session = session
        cancelled = lambda: bool((command := self._active) is not None and command.cancelled) or self._stop.is_set()
        try:
            if cancelled():
                raise StudioError('cancelled')
            client.open(timeout=OPEN_TIMEOUT + client.config.boot_wait)
            if cancelled():
                raise StudioError('cancelled')
        except BaseException as error:
            session.cancelled = cancelled()
            session.error = 'cancelled' if session.cancelled else error_code(error)
            try:
                client.close(timeout=CLOSE_TIMEOUT)
                session.state = 'failed'
            except Exception:
                session.state = 'cleanup_incomplete'
            if session.cancelled:
                raise StudioError('cancelled') from None
            raise
        session.state = 'open'

    def _plan_disconnect(self, values):
        _known(values, set())
        return ('open', 'cleanup_incomplete'), self._disconnect

    def _disconnect(self):
        with self._lock:
            session = self._session
        if session is None:
            return
        session.state = 'closing'
        try:
            try:
                if session.capture is not None:
                    self._finish_recording(session)
            finally:
                session.client.close(timeout=CLOSE_TIMEOUT)
        except BaseException as error:
            session.error = error.code if isinstance(error, StudioError) else error_code(error)
            session.state = 'closed' if session.client.status.state == 'closed' and session.capture is None \
                else 'cleanup_incomplete'
            raise
        session.state = 'closed'

    # Recording -----------------------------------------------------------------------------

    def _plan_record_start(self, values):
        _known(values, {'engine', 'policy', 'batch_records', 'fsync', 'limit_mib'})
        if self._root is None:
            raise StudioError('recording_unavailable', 409)
        engine = _choice(values, 'engine', ('auto', 'python', 'native'), 'auto')
        policy = _choice(values, 'policy', (*WAKE_POLICIES, None), None)
        limit = values.get('limit_mib', FILE_LIMIT_MIB)
        if type(limit) is not int or not 1 <= limit <= FILE_LIMIT_MIB:
            raise StudioError('invalid_limit_mib', 422)
        try:
            config = CaptureConfig(wake_policy=policy, wake_batch_records=values.get('batch_records'),
                                   fsync=values.get('fsync', False), max_file_bytes=limit << 20)
        except (TypeError, ValueError):
            raise StudioError('invalid_recording_options', 422) from None
        self._recorder(False)
        return ('open',), lambda: self._start_recording(config, engine)

    def _recorder(self, active):
        with self._lock:
            session = self._session
        if session is not None and (session.capture is not None) != active:
            raise StudioError('no_recording' if active else 'recording_active', 409)
        return session

    def _start_recording(self, config, engine):
        session = self._recorder(False)
        assert self._root is not None and session is not None
        name = f"studio-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{secrets.token_hex(4)}.jsonl"
        session.recording = dict(name=name, state='starting', final=False)
        try:
            handle = session.client.start_capture(self._root / name, config=config, engine=engine)
        except Exception as error:
            session.recording = dict(name=name, state='failed', final=True, error=error_code(error))
            raise
        used = handle.config
        session.recording = dict(name=name, state='recording', final=False, engine=handle.engine,
                                 engine_requested=engine, policy=used.wake_policy,
                                 batch_records=used.wake_batch_records, limit_bytes=used.max_file_bytes,
                                 durability='synced when stopped' if used.fsync else 'handed to the operating system')
        session.capture = handle

    def _plan_record_stop(self, values):
        _known(values, set())
        self._recorder(True)
        return ('open',), lambda: self._finish_recording(self._recorder(True))

    def _finish_recording(self, session):
        status = session.capture.stop(timeout=CLOSE_TIMEOUT)
        if status.writer_alive:
            raise StudioError('writer_still_running')
        raw = dict(engine=session.capture.engine, progress=session.capture.progress(),
                   stage_timing=session.capture.stage_timing(), wake=session.capture.wake_counters())
        session.recording = {**session.recording, 'state': status.state, 'final': True, 'complete': status.complete,
                             'synced': status.synced, 'detail': _capture_view(raw),
                             'error': status.primary_error or status.shutdown_error or status.cleanup_error}
        session.capture = None
        if self.on_recording is not None:
            try:
                self.on_recording()
            except StudioError as error:  # The recording is good; only the list is not up to date.
                self._problem('capture_list', error.code)
        if status.primary_error or status.cleanup_error:
            raise StudioError('recording_failed')

    # Experiments ---------------------------------------------------------------------------

    def _plan_experiment_run(self, values):
        return ('closed', 'failed', None), Experiment(values, self._factory)

    def experiment_result(self, values):
        _known(values, set())
        with self._lock:
            experiment = self._experiment
        if experiment is None:
            raise StudioError('no_experiment', 404)
        return experiment.result()

    # Snapshots -----------------------------------------------------------------------------

    def _sample_loop(self):
        due = time.monotonic()
        while not self._stop.wait(max(0, due - time.monotonic())):
            self.sample()
            idle = self._clock() - self._asked_ns > IDLE_AFTER * self._period_ns
            due = max(due + self.period * (IDLE_PERIODS if idle else 1), time.monotonic())

    def sample(self, wait=True):
        """Take one reading. A failure of the client becomes an unavailable value, not a stop.

        A page does not wait for a reading that another thread has begun: that one may be stuck.
        """
        if not self._reading.acquire(blocking=wait):
            return
        try:
            with self._lock:
                session, asked = self._session, self._timing_asked_ns
            raw, rows, reason = None, [], 'no_session'
            timing = asked is not None and self._clock() - asked <= STALE_PERIODS * self._period_ns
            if session is not None:
                try:
                    raw = session.client._runtime_snapshot(timing=timing)
                    reason = None
                except Exception:
                    reason = 'snapshot_failed'
                if self.owned and session.state == 'open':
                    try:
                        rows = session.client.read_samples(READ_LIMIT, timeout=0)
                    except (SampleTimeout, InvalidStateError):
                        pass
                    except Exception as error:
                        self._problem('records', error_code(error))
            cpu, resident = process_resources()
            self._publish(session, raw, rows, reason, self._clock(), cpu, resident, timing)
        finally:
            self._reading.release()

    def _publish(self, session, raw, rows, reason, now, cpu, resident, timing):
        epoch = ((raw or {}).get('epochs') or {}).get('current') or {}
        counters = epoch.get('counters', epoch)
        requests, samples = counters.get('requests'), counters.get('samples')
        key = None if raw is None else f"{raw['session_id']}:{raw['generation']}:{epoch.get('epoch')}"
        queue = (raw or {}).get('queue') or {}
        progress = ((raw or {}).get('capture') or {}).get('progress') or {}
        self._notice(session, raw)
        with self._lock:
            previous = self._points[-1] if self._points else None
            self._number += 1
            span = None if previous is None else now - previous.taken_ns
            same = previous is not None and key is not None and previous.key == key and span
            rate = None
            if same and previous is not None and samples is not None and previous.samples is not None \
                    and samples >= previous.samples:
                rate = round((samples - previous.samples) * 1e9 / span, 2)
            latencies, half = sorted([row.latency_us for row in rows]), len(rows) // 2
            values = dict(
                rate=rate, shown=len(rows), latency_median_us=round((latencies[half] + latencies[~half]) / 2, 1) if rows else None,
                latency_max_us=round(latencies[-1], 1) if rows else None,
                movement_pct=rows[-1].movement_pct if rows else None, queued=queue.get('queued'),
                recording_pending=progress.get('pending') if session is not None and session.capture else None,
                resident_bytes=resident,
                cpu_percent=round((cpu - previous.cpu_ns) * 100 / span, 2) if previous is not None and span else None)
            self._points.append(_Point(self._number, now, cpu, key, requests, samples, values))
            for row in rows:
                self._recorded += 1
                self._records.append((self._recorded, row))
            self._latest = dict(raw=raw, reason=reason, cpu_ns=cpu, resident_bytes=resident, session=session,
                                timing=timing)

    def _notice(self, session, raw):
        """Put a failure that nobody asked for into the list of problems, once."""
        found = []
        if raw is not None and session is not None and session.state in ('open', 'attached'):
            if raw.get('failure'):
                found.append(('session', 'acquisition_stopped'))
            elif _link_lost(raw):
                found.append(('session', 'link_lost'))
            capture = raw.get('capture') or {}
            if capture.get('primary_error') and session.capture is not None:
                found.append(('recording', 'recording_failed'))
        now = tuple(found)
        for item in found:
            if item not in self._seen:
                self._problem(*item)
        self._seen = now

    @staticmethod
    def _record(number, row):
        return dict(number=number, index=row.index, request_id=row.request_id, sequence=row.sequence,
                    boot_id=row.boot_id, symbol=row.symbol, movement_pct=row.movement_pct, source=row.source,
                    source_kind=row.source_kind, latency_us=round(row.latency_us, 1), nonce=row.nonce,
                    request_started_ns=str(row.request_started_ns), received_ns=str(row.received_ns),
                    classified_ns=str(row.classified_ns), generation=row.generation)

    def _after(self, number):
        """The newest records above a number, at most one page. The caller holds the lock."""
        wanted = min(RECORDS_PAGE, len(self._records), max(0, self._recorded - number))
        return list(islice(reversed(self._records), wanted))[::-1]

    def view(self, after=0, records: int | None = 0, timing=True):
        """One bounded, detached answer for a page. Reading it changes nothing for other pages.

        `records` is the last record that the page has. None means that it wants no records now.
        `timing` says whether it shows the time distributions. They are read only while a page does.
        """
        for value in (after, 0 if records is None else records):
            if type(value) is not int or not 0 <= value < 1 << 53:
                raise StudioError('invalid_cursor')
        with self._lock:
            # The sampler takes the readings. Without it, or while it is slow because no page
            # asked for some time, the first page to ask gets a new one.
            self._asked_ns = now = self._clock()
            due = not self._points or now - self._points[-1].taken_ns >= self._period_ns * (
                2 if self._threads else 1)
            if timing:
                self._timing_asked_ns = now
                # The first page that shows them does not wait for the next turn of the sampler.
                due = due or self._latest is None or not self._latest['timing']
        if due:
            self.sample(wait=not self._threads)
        with self._lock:
            points = [point for point in self._points if point.number > after]
            oldest = self._points[0].number if self._points else 1
            rows = [] if records is None else self._after(records)
            newest, recorded = self._number, self._recorded
            taken = self._points[-1].taken_ns if self._points else None
            latest = self._latest
            session, active = self._session, self._active
            commands = [command.public() for command in self._commands]
            problems, problem_count = list(self._problems), self._problem_count
            experiment = self._experiment
        page = points[:HISTORY_PAGE]
        age = None if taken is None else max(0, self._clock() - taken)
        history = [dict(number=point.number, taken_ns=str(point.taken_ns), session=point.key,
                        requests=point.requests, samples=point.samples, **point.values) for point in page]
        # Right after a connect the last reading is still that of the session before.
        present = latest if latest is not None and latest['session'] is session else None
        raw = None if present is None else present['raw']
        return dict(
            schema_version=1, boot=self.boot, sequence=newest, taken_ns=None if taken is None else str(taken),
            period_ns=self._period_ns, age_ns=age, stale=age is None or age > STALE_PERIODS * self._period_ns,
            mode=self._mode(session), controllable=self.owned and bool(self._threads),
            session=self._session_view(session, raw), telemetry=self._telemetry(raw, present, timing),
            recording=self._recording_view(session, raw, timing),
            history=history, history_lost=max(0, oldest - 1 - after) if after else 0,
            history_more=len(points) > len(page),
            records=[self._record(*item) for item in rows], records_total=recorded,
            records_lost=max(0, recorded - records - len(rows)) if records else 0,
            resources=None if latest is None else dict(cpu_time_ns=str(latest['cpu_ns']),
                                                       resident_bytes=latest['resident_bytes'],
                                                       scope='whole server process'),
            command=None if active is None else active.public(), commands=commands,
            problems=problems, problems_total=problem_count,
            experiment=None if experiment is None else experiment.progress(),
            limits=dict(history=HISTORY, records=RECORDS, records_per_answer=RECORDS_PAGE, commands=COMMANDS,
                        problems=PROBLEMS))

    @staticmethod
    def _mode(session):
        if session is None or session.state in ('closed', 'failed'):
            return 'none'
        backend = session.options.get('backend') or getattr(getattr(session.client, 'config', None), 'backend', None)
        return 'simulation' if backend == 'simulator' else 'live' if backend == 'serial' else 'unknown'

    def _session_view(self, session, raw):
        if session is None:
            return dict(state='disconnected', engine=None, options=None, error=None, cancelled=False)
        raw = raw or {}
        config = getattr(session.client, 'config', None)
        options = session.options or (config.as_dict() if isinstance(config, ClientConfig) else None)
        state = session.state
        if state == 'attached':
            state = raw.get('phase') or 'unknown'
        if state == 'open' and raw.get('failure'):
            state = 'failed'
        lost = 'acquisition_stopped' if raw.get('failure') else 'link_lost' if _link_lost(raw) else None
        return dict(state=state, engine=getattr(session.client, 'engine', None), options=options,
                    error=session.error or (lost if session.state in ('open', 'attached') else None),
                    cancelled=session.cancelled, session_id=raw.get('session_id'), generation=raw.get('generation'),
                    connected=raw.get('connected'), data_plane=raw.get('data_plane'))

    @staticmethod
    def _telemetry(raw, latest, asked):
        if raw is None:
            return dict(unavailable=dict(all='not_sampled' if latest is None else latest['reason']))
        unavailable = {}
        epochs = raw.get('epochs') or {}
        current = epochs.get('current') or {}
        if 'counters' not in current:
            unavailable['error_counters'] = 'not_reported_by_engine'
        if raw.get('last_sample_age_ns') is None:
            unavailable['last_sample_age_ns'] = 'not_reported_by_engine' if current.get('samples') else 'no_sample_yet'
        timing = raw.get('timing') if asked else None
        if timing is None:
            unavailable['timing'] = 'not_measured' if asked and latest['timing'] else 'not_requested'
        counters = current.get('counters') or {name: current.get(name) for name in ('requests', 'samples')}
        return dict(counters=counters, epochs=epochs.get('epochs'), last_sample_age_ns=raw.get('last_sample_age_ns'),
                    queue=raw.get('queue'), timing=timing, unavailable=unavailable)

    @staticmethod
    def _recording_view(session, raw, timing):
        if session is None or session.recording is None:
            return None
        result = dict(session.recording)
        capture = (raw or {}).get('capture')
        if result['final'] and not timing:
            result['detail'] = _capture_view(result['detail'], False)
        if not result['final'] and session.capture is not None and capture:
            result.update(detail=_capture_view(capture, timing), state=capture['state'],
                          error='recording_failed' if capture['primary_error'] else None)
        return result

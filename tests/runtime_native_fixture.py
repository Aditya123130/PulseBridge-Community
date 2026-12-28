"""Builds the native runtime (V8.5), its C consumer and its C++ checks, and binds the library for tests.

This binding is for tests only. The binding of the Python package is pi/_runtime_native.py.
PB_TEST_RUNTIME_DIRECTORY names a directory with a prebuilt library and program instead.
"""
import atexit
import ctypes
from ctypes import POINTER, c_char, c_char_p, c_double, c_int, c_int32, c_int64, c_size_t, c_uint32, c_uint64, c_void_p
from functools import lru_cache
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

from pi._capture_native import _Progress, _StageStats, _Status, _WakeStats
from tests.capture_native_fixture import ROOT, builder

# Calls the check programs replace (tests/native/check_support.h), and those only serial_check.cpp replaces.
WRAPPED_CALLS = ('eventfd', 'open', 'write', 'pthread_create',
                 '_Znwm', '_ZnwmRKSt9nothrow_t', '_ZdlPv', '_ZdlPvm')  # operator new and delete
SERIAL_CALLS = ('read', 'tcsetattr', 'flock')


def _struct(name, *fields):
    return type(name, (ctypes.Structure,), {'_fields_': list(fields)})


def _many(kind, names):
    return [(name, kind) for name in names.split()]


Workload = _struct('Workload', *_many(c_uint32, 'kind reserved'), *_many(c_uint64, 'interval_ns period_ns burst_events'),
                   ('schedule_ns', POINTER(c_uint64)), ('schedule_length', c_uint64))
Synthetic = _struct('Synthetic', *_many(c_uint32, 'seed read_chunk'), *_many(
    c_uint64, 'reply_delay_ns corrupt_every drop_every stale_every duplicate_every disconnect_after'),
    *_many(c_uint32, 'fail_open fail_handshake'))
Serial = _struct('Serial', ('port', c_char_p), *_many(c_uint32, 'port_length baud board_profile device_seed'))
Capture = _struct('Capture', *_many(c_char_p, 'path capture_id'), *_many(c_uint32, 'path_length fsync'), *_many(
    c_uint64, 'max_pending_records max_pending_bytes max_record_bytes max_file_bytes max_duration_ns flush_records '
              'flush_interval_ns wake_budget_ns'), *_many(c_uint32, 'wake_policy wake_max_batch stage_timing reserved'))
Config = _struct('Config', *_many(c_uint32, 'abi_version transport'), *_many(
    c_uint64, 'required_capabilities max_events max_duration_ns response_timeout_ns'), ('threshold', c_double),
    *_many(c_uint32, 'ready_n sample_capacity nonce reserved'), ('generation', c_uint64), ('session_id', c_char_p),
    ('workload', Workload), ('synthetic', Synthetic), ('serial', Serial), ('capture', Capture))
Sample = _struct('Sample', *_many(c_uint64, 'index due_ns request_started_ns written_ns received_ns classified_ns'),
                 *_many(c_double, 'mean_pct std_pct z'), ('movement_ppm', c_int32), *_many(
                     c_uint32, 'symbol decision history_n request_id nonce sequence sequence_gap boot_id device_us '
                               'source_kind flags'))
Status = _struct('Status', *_many(
    c_uint32, 'state outcome reason os_error stop_requested cancel_requested capture_state capture_primary_error '
              'capture_cleanup_error capture_os_error'), *_many(
    c_uint64, 'samples queued delivered dropped discarded capture_offered capture_admitted capture_rejected '
              'capture_written capture_failed capture_discarded capture_pending'),
    ('session_id', c_char * 40), ('capture_id', c_char * 40))
Histogram = _struct('Histogram', *_many(c_uint64, 'count sum_ns max_ns'), ('buckets', c_uint64 * 65))
Metrics = _struct('Metrics', *_many(
    c_uint64, 'requests responses timeouts abandoned format_errors crc_errors parser_overflows stale_replies '
              'duplicate_replies out_of_order_replies sequence_gaps boot_changes reads bytes_rx bytes_tx start_ns '
              'stop_ns running_ns acquire_cpu_ns'), *_many(Histogram, 'exchange host lateness'))
Event = _struct('Event', *_many(c_uint64, 'sequence time_ns detail'), *_many(c_uint32, 'code os_error'))
Stage = _struct('Stage', ('durations', Histogram), ('min_ns', c_uint64))
Observation = _struct('Observation', *_many(c_uint32, 'version state capture_state epoch_nonce'), *_many(
    c_uint64, 'snapshot_ns epoch epoch_started_ns epoch_requests epoch_samples samples frames clock_anomalies queued '
              'queue_capacity queue_high_water oldest_queued_ns'), *_many(Stage, 'validate process accept'),
    ('capture', _Progress), ('wake', _WakeStats), ('stages', _StageStats))
STRUCTS = dict(pb_rt_stage=Stage, pb_rt_observation=Observation, pb_rt_workload=Workload, pb_rt_synthetic=Synthetic, pb_rt_serial=Serial, pb_rt_capture=Capture,
               pb_rt_config=Config, pb_rt_sample=Sample, pb_rt_status_data=Status, pb_rt_histogram=Histogram,
               pb_rt_metrics_data=Metrics, pb_rt_event=Event)

CREATED, RUNNING, STOPPING, FINALIZING, TERMINAL = range(5)
SECOND = 1_000_000_000


@lru_cache(maxsize=1)
def runtime_paths():
    """(library, program)"""
    module = builder()
    ready = os.environ.get('PB_TEST_RUNTIME_DIRECTORY')
    if ready:
        return Path(ready, module.RUNTIME), Path(ready, module.PROGRAM)
    directory = tempfile.mkdtemp(prefix='pulsebridge-runtime-')
    atexit.register(shutil.rmtree, directory, True)
    return module.build_runtime(directory)


@lru_cache(maxsize=1)
def serial_paths():
    """(serial_check, pulsebridge-pty-device)"""
    module, ready = builder(), os.environ.get('PB_TEST_RUNTIME_DIRECTORY')
    if ready:
        return Path(ready, 'serial_check'), Path(ready, module.DEVICE)
    directory = Path(tempfile.mkdtemp(prefix='pulsebridge-serial-'))
    atexit.register(shutil.rmtree, directory, True)
    return build_runtime_check(directory / 'serial_check', name='serial_check'), module.build_device(directory)


@lru_cache(maxsize=1)
def runtime_library():
    lib = ctypes.CDLL(str(runtime_paths()[0]))
    pointers = {name: POINTER(kind) for name, kind in STRUCTS.items()}
    for name, result, arguments in (
            ('abi_version', c_uint32, ()), ('capabilities', c_uint64, ()), ('software_version', c_char_p, ()),
            ('config_init', c_int, (pointers['pb_rt_config'], c_size_t)),
            ('create', c_int, (pointers['pb_rt_config'], c_size_t, POINTER(c_void_p))),
            ('start', c_int, (c_void_p,)), ('request_stop', c_int, (c_void_p, c_int)),
            ('wait', c_int, (c_void_p, c_int64)), ('destroy', c_int, (c_void_p,)),
            ('status', c_int, (c_void_p, pointers['pb_rt_status_data'], c_size_t)),
            ('metrics', c_int, (c_void_p, pointers['pb_rt_metrics_data'], c_size_t)),
            ('observe', c_int, (c_void_p, pointers['pb_rt_observation'], c_size_t)),
            ('read', c_int, (c_void_p, pointers['pb_rt_sample'], c_size_t, c_uint32, c_int64, POINTER(c_uint32))),
            ('events', c_int, (c_void_p, c_uint64, pointers['pb_rt_event'], c_size_t, c_uint32, POINTER(c_uint32))),
            ('read_batch', c_int, (c_void_p, pointers['pb_rt_sample'], c_size_t, c_uint32, c_uint32, c_int64,
                                   POINTER(c_uint32))),
            ('capture_start', c_int, (c_void_p, pointers['pb_rt_capture'], c_size_t)),
            ('capture_stop', c_int, (c_void_p, c_int)), ('capture_wait', c_int, (c_void_p, c_int64)),
            ('capture_status', c_int, (c_void_p, POINTER(_Status), c_size_t)),
            ('name', c_char_p, (c_uint32, c_uint32))):
        function = getattr(lib, 'pb_rt_' + name)
        function.restype, function.argtypes = result, arguments
    return lib


def default_config(**fields):
    """Defaults with overrides; a dict sets fields of a nested struct."""
    config = Config()
    if runtime_library().pb_rt_config_init(config, ctypes.sizeof(config)):
        raise AssertionError('pb_rt_config_init failed')
    for name, value in fields.items():
        if isinstance(value, dict):
            for inner, item in value.items():
                setattr(getattr(config, name), inner, item)
        else:
            setattr(config, name, value)
    if config.capture.path:
        config.capture.path_length = len(config.capture.path)
    if config.serial.port:
        config.serial.port_length = len(config.serial.port)
    return config


class Session:
    """One runtime as a context manager; leaving it cancels and destroys."""

    def __init__(self, config):
        self.lib, self.handle = runtime_library(), c_void_p()
        self.created = self.lib.pb_rt_create(config, ctypes.sizeof(config), ctypes.byref(self.handle))

    def __enter__(self):
        if self.created:
            raise AssertionError(f'pb_rt_create returned {self.created}')
        return self

    def __exit__(self, *_):
        self.lib.pb_rt_request_stop(self.handle, 1)
        self.lib.pb_rt_wait(self.handle, 20 * SECOND)
        if self.lib.pb_rt_destroy(self.handle):
            raise AssertionError('the runtime did not end')

    def start(self):
        return self.lib.pb_rt_start(self.handle)

    def stop(self, cancel=False):
        return self.lib.pb_rt_request_stop(self.handle, cancel)

    def wait(self, timeout_ns=20 * SECOND):
        return self.lib.pb_rt_wait(self.handle, timeout_ns)

    def status(self):
        out = Status()
        if self.lib.pb_rt_status(self.handle, out, ctypes.sizeof(out)):
            raise AssertionError('pb_rt_status failed')
        return out

    def metrics(self):
        out = Metrics()
        if self.lib.pb_rt_metrics(self.handle, out, ctypes.sizeof(out)):
            raise AssertionError('pb_rt_metrics failed')
        return out

    def observe(self):
        out = Observation()
        if self.lib.pb_rt_observe(self.handle, out, ctypes.sizeof(out)):
            raise AssertionError('pb_rt_observe failed')
        return out

    def read(self, capacity=1024, timeout_ns=20 * SECOND, wanted=None):
        rows, count = (Sample * capacity)(), c_uint32()
        if wanted is None:
            rc = self.lib.pb_rt_read(self.handle, rows, ctypes.sizeof(Sample), capacity, timeout_ns, ctypes.byref(count))
        else:
            rc = self.lib.pb_rt_read_batch(self.handle, rows, ctypes.sizeof(Sample), capacity, wanted, timeout_ns,
                                           ctypes.byref(count))
        return rc, rows[:count.value]

    def capture_start(self, path, **fields):
        capture = default_config(capture=dict(path=str(path).encode(), **fields)).capture
        return self.lib.pb_rt_capture_start(self.handle, capture, ctypes.sizeof(capture))

    def capture_stop(self, cancel=False):
        return self.lib.pb_rt_capture_stop(self.handle, cancel)

    def capture_wait(self, timeout_ns=20 * SECOND):
        return self.lib.pb_rt_capture_wait(self.handle, timeout_ns)

    def capture_status(self):
        out = _Status()
        if self.lib.pb_rt_capture_status(self.handle, out, ctypes.sizeof(out)):
            raise AssertionError('pb_rt_capture_status failed')
        return out

    def read_all(self):
        out = []
        while True:
            rc, rows = self.read()
            out += rows
            if rc:
                return rc, out

    def events(self, after=0, capacity=64):
        rows, count = (Event * capacity)(), c_uint32()
        if self.lib.pb_rt_events(self.handle, after, rows, ctypes.sizeof(Event), capacity, ctypes.byref(count)):
            raise AssertionError('pb_rt_events failed')
        return rows[:count.value]

    def event_names(self):
        return [self.lib.pb_rt_name(6, event.code).decode() for event in self.events()]


def c_compiler():
    """The C compiler of the same family as the C++ one: gcc for g++, clang for clang++."""
    if os.environ.get('CC'):
        return shlex.split(os.environ['CC'])
    return ['clang' if 'clang' in builder().compiler()[0] else 'gcc']


def _sanitizer_flags(sanitize):
    return [] if sanitize is None else [f'-fsanitize={sanitize}', '-fno-omit-frame-pointer']


def build_consumer(output, library, *, sanitize=None, standard='c11'):
    """Compile the C program as a host would: a C compiler, the header and the library."""
    # clang links UBSan's C++ part only on request, and the instrumented library needs it.
    cxx = ['-fsanitize-link-c++-runtime', '-lstdc++'] if sanitize and 'clang' in c_compiler()[0] else []
    subprocess.run([*c_compiler(), f'-std={standard}', '-D_POSIX_C_SOURCE=200809L', '-O1', '-g', '-Wall', '-Wextra',
                    '-Wpedantic', '-Wstrict-prototypes', '-Werror', '-pthread', *_sanitizer_flags(sanitize),
                    f'-I{ROOT / "native"}', str(ROOT / 'tests/native/runtime_consumer.c'), '-o', str(output),
                    str(library), f'-Wl,-rpath,{Path(library).parent}', *cxx], check=True)
    return output


def build_runtime_check(output, *, sanitize=None, source=ROOT / 'native', name='runtime_check'):
    """A check program, with the runtime's own sources and flags compiled in."""
    module = builder()
    with tempfile.TemporaryDirectory(prefix='pulsebridge-check-') as scratch:
        objects = module.compile_objects(scratch, module.RUNTIME_SOURCES, module.runtime_flags(sanitize), source)
        return link_runtime_check(output, objects, sanitize=sanitize, source=source, name=name)


def link_runtime_check(output, objects, *, sanitize=None, source=ROOT / 'native', name='runtime_check'):
    """A check program, runtime_check or serial_check, from the runtime's compiled objects."""
    calls = WRAPPED_CALLS + (SERIAL_CALLS if name == 'serial_check' else ())
    subprocess.run([*builder().compiler(), '-std=c++20', '-O1', '-g', '-Wall', '-Wextra', '-pthread', '-static-libstdc++',
                    *_sanitizer_flags(sanitize), f'-I{source}', str(ROOT / f'tests/native/{name}.cpp'),
                    *map(str, objects), '-o', str(output), *(f'-Wl,--wrap={call}' for call in calls)], check=True)
    return output

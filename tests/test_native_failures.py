"""How the native session engine starts, refuses, times out and ends when something goes wrong."""
import contextlib
import ctypes
import errno
import io
import json
import os
from pathlib import Path
import runpy
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from pi import (CaptureConfig, CaptureReader, Client, ClientConfig, ConfigurationError, ConnectionError, EventTimeout,
                InvalidStateError, ShutdownError, session_engines)
from pi import _capture_native, _runtime_native as binding
from pi._capture_native import EngineUnavailable
from tests.test_session_engines import NATIVE, config, records


def native_threads():
    names = []
    for task in os.listdir('/proc/self/task'):
        with contextlib.suppress(OSError):  # It ended in between.
            names.append(Path(f'/proc/self/task/{task}/comm').read_text())
    return sum(name.startswith('pb-') for name in names)


class Calls:
    """A runtime library whose waits can be made to time out; it notes what was asked of it."""

    def __init__(self, library, late=()):
        self._real, self._late, self.log = library, late, []

    def __getattr__(self, name):
        real = getattr(self._real, name)

        def call(*arguments):
            self.log.append((name, *arguments[1:2]) if name in ('request_stop', 'capture_stop') else (name,))
            return errno.ETIMEDOUT if name in self._late else real(*arguments)
        return call


@unittest.skipUnless(NATIVE, 'native runtime not built')
class LoadingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.addCleanup(binding.installed.cache_clear)

    def test_a_library_for_another_processor_is_named_unloadable(self):
        content = bytearray(binding.LIBRARY.read_bytes())
        struct.pack_into('<H', content, 18, 8)  # e_machine: MIPS. The file is whole, only the loader can refuse it.
        (self.path / 'lib.so').write_bytes(content)
        with self.assertRaisesRegex(EngineUnavailable, '^load_failed$'):
            binding.load(self.path / 'lib.so')

    def test_another_shared_library_is_incompatible(self):
        with self.assertRaisesRegex(EngineUnavailable, '^incompatible$'):
            binding.load(_capture_native.LIBRARY)

    def test_a_different_configuration_layout_is_incompatible(self):
        class Longer(ctypes.Structure):
            _fields_ = [*binding._Config._fields_, ('later', ctypes.c_uint64 * 64)]
        with mock.patch.object(binding, '_Config', Longer), self.assertRaisesRegex(EngineUnavailable, '^incompatible$'):
            binding.load(binding.LIBRARY)

    def test_a_platform_without_the_runtime_keeps_the_python_engine(self):
        binding.installed.cache_clear()
        with mock.patch.object(binding.sys, 'platform', 'darwin'):
            engines = session_engines()
            self.assertEqual((engines['native'], engines['native_unavailable']), (False, 'unsupported_platform'))
            with self.assertRaisesRegex(ConfigurationError, 'unsupported_platform'):
                Client(config(), engine='native')
        with Client(config()) as client:  # The default engine needs none of this.
            self.assertEqual((client.engine, client.read_sample().index), ('python', 1))

    def test_where_the_development_files_are(self):
        def run():
            with contextlib.redirect_stdout(io.StringIO()) as out:
                runpy.run_module('pi.native_sdk', run_name='__main__')
            return json.loads(out.getvalue())
        with mock.patch.dict('sys.modules'):
            sys.modules.pop('pi.native_sdk', None)
            found = run()
            self.assertEqual(sorted(found), ['include', 'library', 'program'])
            self.assertTrue((Path(found['include']) / 'pulsebridge.hpp').is_file())
            self.assertTrue(os.access(found['program'], os.X_OK))
            self.assertEqual(Path(found['library']), binding.LIBRARY)
            with mock.patch.object(binding, 'LIBRARY', self.path / 'missing.so'):
                with self.assertRaisesRegex(SystemExit, 'no native runtime: not_installed'):
                    run()


@unittest.skipUnless(NATIVE, 'native runtime not built')
class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.library = binding.installed()[0]

    def test_invalid_configurations_start_nothing(self):
        before = native_threads()
        for name, value in (('response_timeout_ns', 0), ('sample_capacity', 0), ('transport', 99),
                            ('required_capabilities', 1 << 40)):
            settings = binding.Runtime.config(self.library)
            settings.transport = binding.SYNTHETIC
            settings.generation, settings.session_id = 1, b'0' * 36
            setattr(settings, name, value)
            with self.subTest(name), self.assertRaises(OSError) as caught:
                binding.Runtime(self.library, settings)
            self.assertIn(caught.exception.errno, (errno.EINVAL, errno.ENOTSUP))
        self.assertEqual(native_threads(), before)

    def test_refused_calls_are_errors_and_leave_the_session_running(self):
        class Short(ctypes.Structure):
            _fields_ = [('version', ctypes.c_uint32)]
        with Client(config(), engine='native') as client:
            runtime = client._native._runtime
            with mock.patch.object(binding, '_Metrics', Short):
                with self.assertRaisesRegex(RuntimeError, 'refused a snapshot'):
                    runtime.metrics()
            with self.assertRaisesRegex(RuntimeError, 'refused a read'):
                runtime.read(1, 2, .1)  # More than there is room for.
            self.assertGreater(client.read_sample().index, 0)

    def test_no_call_reaches_the_runtime_of_another_process(self):
        with Client(config(), engine='native') as client:
            runtime = client._native._runtime
            calls = (runtime.status, runtime.metrics, runtime.observe, runtime.capture_status, runtime.start,
                     lambda: runtime.stop(True), lambda: runtime.wait(0), lambda: runtime.capture_stop(True),
                     lambda: runtime.capture_wait(0), lambda: runtime.events(0), lambda: runtime.read(1, 1, 0))
            with mock.patch.object(binding.os, 'getpid', lambda: -1):
                for number, call in enumerate(calls):
                    with self.subTest(number), self.assertRaisesRegex(InvalidStateError, 'fork'):
                        call()
                with mock.patch.object(runtime._library, 'request_stop') as stop, \
                        mock.patch.object(runtime._library, 'destroy') as destroy:
                    runtime.__del__()
                stop.assert_not_called()
                destroy.assert_not_called()  # The parent still uses it.
            self.assertGreater(client.read_sample().index, 0)

    def end_sessions(self):
        self.addCleanup(setattr, binding, '_exiting', False)
        binding._end_sessions()

    def test_the_end_of_the_process_completes_a_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            client = Client(config(), engine='native').open()
            self.addCleanup(client.close)
            client.start_capture(Path(directory) / 'x', config=CaptureConfig(flush_interval_s=30, flush_records=60000))
            client.read_samples(50, 5, min_count=50)
            self.end_sessions()
            self.assertEqual(client._native._runtime.status().state, binding.TERMINAL)
            self.assertTrue(CaptureReader(Path(directory) / 'x').verify().complete)
            self.assertGreaterEqual(len(records(Path(directory) / 'x')), 10)  # Some rows were queued before the capture began.

    def test_the_end_of_the_process_cancels_what_does_not_end(self):
        client = Client(config(), engine='native').open()
        self.addCleanup(client.close)
        runtime = client._native._runtime
        runtime._library = calls = Calls(self.library, late=('wait',))
        self.end_sessions()
        runtime._library = self.library
        self.assertEqual(calls.log, [('request_stop', 0), ('wait',), ('request_stop', 1), ('wait',)])

    def test_a_forgotten_session_is_cancelled_when_it_does_not_end_and_always_given_back(self):
        client = Client(config(), engine='native').open()
        runtime = client._native._runtime
        before = native_threads()
        calls = Calls(self.library, late=('wait',))
        runtime._library = calls
        try:
            runtime.__del__()
        finally:  # Freed, or refused while the threads ran. A failure below must not free it a second time.
            runtime._handle.value = client._native._runtime = None
        self.assertEqual(calls.log, [('request_stop', 0), ('wait',), ('request_stop', 1), ('wait',), ('destroy',)])
        # The real library frees the session only once its threads are gone.
        deadline = time.monotonic() + 5
        while native_threads() >= before and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertLess(native_threads(), before)


@unittest.skipUnless(NATIVE, 'native runtime not built')
class SessionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)

    def test_before_the_first_open_nothing_is_reported_as_measured(self):
        client = Client(config(), engine='native')
        self.assertEqual((client.metrics().accepted, client.metrics().requests), (0, 0))
        o = client.observability()
        self.assertEqual((o.lifecycle, o.health, o.health_evidence['connected'], any(o.counters.values())),
                         ('closed', 'stopped', False, False))
        snapshot = client._runtime_snapshot()
        self.assertEqual({snapshot[name] for name in ('queue', 'epochs', 'timing', 'capture')}, {None})
        for call in (client.read_sample, lambda: client.start_capture(self.path / 'x')):
            with self.assertRaises(InvalidStateError):
                call()
        client.close()
        self.assertEqual((client.status.state, os.listdir(self.path)), ('closed', []))

    def test_a_second_open_is_refused_and_the_session_goes_on(self):
        with Client(config(), engine='native') as client:
            with self.assertRaises(InvalidStateError):
                client._native.open(1)
            self.assertEqual((client.status.state, client.status.generation), ('open', 1))
            self.assertEqual(client.read_sample().index, 1)

    def test_close_from_another_thread_cancels_a_handshake(self):
        master, slave = os.openpty()  # A device that never answers.
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        client = Client(ClientConfig(port=os.ttyname(slave), profile='fast', boot_wait=0), engine='native')
        errors = []

        def start():
            try:
                client.open(30)
            except BaseException as error:
                errors.append(error)
        thread = threading.Thread(target=start)
        thread.start()
        deadline = time.monotonic() + 5
        while client._native._runtime is None and time.monotonic() < deadline:
            time.sleep(.001)
        opening = client.observability()
        begin = time.monotonic()
        client._native.close(5)
        thread.join(10)
        self.assertLess(time.monotonic() - begin, 5)
        self.assertFalse(thread.is_alive())
        self.assertEqual((opening.lifecycle, opening.health, opening.health_evidence['connected']),
                         ('opening', 'starting', False))
        self.assertEqual([type(error) for error in errors], [ConnectionError])
        self.assertEqual(client.status.state, 'closed')

    def test_a_session_that_does_not_end_blocks_a_restart_until_it_has(self):
        client = Client(config(), engine='native').open()
        runtime = client._native._runtime
        runtime._library, real = Calls(runtime._library, late=('wait',)), runtime._library
        try:
            begin = time.monotonic()
            with self.assertRaises(ShutdownError):
                client.close(timeout=.2)
            self.assertLess(time.monotonic() - begin, 2)
            self.assertEqual(client.status.state, 'closing')
            with self.assertRaises(InvalidStateError):
                client._native.open(1)
        finally:
            runtime._library = real
        client.close()
        self.assertEqual((client.status.state, client.failure), ('closed', None))
        with client:
            self.assertEqual((client.read_sample().index, client.status.generation), (1, 2))

    def test_the_failed_open_of_a_stuck_session_says_so(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        client = Client(ClientConfig(port=os.ttyname(slave), profile='fast', boot_wait=0), engine='native')
        with mock.patch.object(binding.Runtime, 'wait', lambda *_: False), self.assertRaises(ConnectionError):
            client._native.open(.2)
        self.assertEqual(client.status.state, 'closing')
        client.close()
        self.assertEqual(client.status.state, 'closed')

    def test_a_close_meant_for_an_earlier_session_changes_nothing(self):
        with Client(config(), engine='native') as client:
            client._native.close(1, generation=0)
            self.assertEqual((client.status.state, client.read_sample().index), ('open', 1))

    def test_a_refused_capture_leaves_no_file_and_no_writer(self):
        with Client(config(), engine='native') as client:
            cases = ((dict(config=object()), TypeError), (dict(config=CaptureConfig(
                max_file_bytes=32768, max_record_bytes=1024)), ValueError))
            for options, error in cases:
                with self.subTest(error), self.assertRaises(error):
                    client.start_capture(self.path / 'x', **options)
            with self.assertRaises(FileNotFoundError):
                client.start_capture(self.path / 'missing' / 'x')
            self.assertEqual(os.listdir(self.path), [])
            self.assertFalse(client._native._runtime.capture_status().writer_alive)
            capture = client.start_capture(self.path / 'x', config=CaptureConfig(stage_timing=True))
            with self.assertRaisesRegex(InvalidStateError, 'writer'):
                client.start_capture(self.path / 'y')
            with self.assertRaises(InvalidStateError):
                capture._offer_sample({}, 'software_fixture', 1)
            client.read_samples(20, 5, min_count=20)
            self.assertEqual(capture.stop().state, 'complete')
            self.assertEqual(os.listdir(self.path), ['x'])
            written = len(records(self.path / 'x'))
            self.assertGreaterEqual(written, 10)  # Some samples were already queued when it began.
            self.assertEqual(capture.stage_timing()['stages']['write']['count'] > 0, True)
            self.assertEqual(capture.wake_counters()['policy'], capture.config.resolved_wake()[0])
            self.assertEqual(capture.native_counters()['os_error'], 0)

    def test_a_capture_that_drains_too_slowly_is_reported_and_still_finishes(self):
        with Client(config(), engine='native') as client:
            capture = client.start_capture(self.path / 'x')
            client.read_samples(20, 5, min_count=20)
            runtime = client._native._runtime
            runtime._library, real = Calls(runtime._library, late=('capture_wait',)), runtime._library
            try:
                begin = time.monotonic()
                status = capture.stop(timeout=.15)
                self.assertLess(time.monotonic() - begin, 2)
            finally:
                runtime._library = real
            self.assertIn(status.shutdown_error, ('drain_timeout', 'cleanup_timeout'))
            self.assertFalse(status.complete and status.shutdown_error is None)
            self.assertFalse(capture.wait(timeout=10).writer_alive)
            # The deadline that was missed stays in the record; the file itself is whole.
            self.assertEqual(capture.status().shutdown_error, status.shutdown_error)
        self.assertTrue(CaptureReader(self.path / 'x').verify().integrity_verified)

    def test_progress_of_another_version_is_refused(self):
        with Client(config(), engine='native') as client:
            capture = client.start_capture(self.path / 'x')
            with mock.patch('pi.native_session.PROGRESS_VERSION', 99), self.assertRaisesRegex(RuntimeError, 'progress'):
                capture.progress()
            self.assertEqual(capture.progress()['writer_alive'], True)
            capture.stop()

    def test_event_waits_are_bounded_and_see_later_events(self):
        with Client(config(rate=10, warmup_rate=10), engine='native') as client:
            events = client.events()
            for bad in (-1, float('nan'), float('inf'), True, '1'):
                with self.subTest(bad), self.assertRaises(ValueError):
                    events.get(bad)
            with contextlib.suppress(EventTimeout):
                while True:
                    events.get(0)
            begin = time.monotonic()
            with self.assertRaises(EventTimeout):
                events.get(.25)
            self.assertTrue(.2 < time.monotonic() - begin < 2)
            seen = events.status().delivered
            later = threading.Timer(.2, client.close)
            later.start()
            event = events.get(10)
            later.join(10)
            self.assertEqual(event.kind, 'session_stopping')
            self.assertEqual(events.status().delivered, seen + 1)


if __name__ == '__main__':
    unittest.main()

"""Stage times, connection epochs and the internal snapshot of the Python session (V8.5 A5)."""
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pi import Client, ClientConfig  # noqa: E402
from pi.app import arguments  # noqa: E402
from pi.engine import State  # noqa: E402
from pi.runtime_observation import EPOCH_HISTORY, STAGE_SAMPLING, EpochLedger, StageTimes  # noqa: E402
from pi.session import SampleBuffer  # noqa: E402
from pi.transport import SerialWorker  # noqa: E402


class StageTimesTests(unittest.TestCase):
    def test_each_boundary_belongs_to_its_stage(self):
        times = StageTimes()
        times.record(1000, 1010, 1110, 2110)
        times.record(5000, 5030, 5230, 8230)
        s = times.snapshot()
        found = {name: (v['count'], v['min_ns'], v['mean_ns'], v['max_ns'], v['missing']) for name, v in s['stages'].items()}
        self.assertEqual(found, dict(validate=(2, 10, 20, 30, 0), process=(2, 100, 150, 200, 0),
                                     accept=(2, 1000, 2000, 3000, 0)))
        self.assertEqual((s['samples'], s['sampled'], s['clock_anomalies']), (2, 2, 0))

    def test_missing_is_not_zero(self):
        times = StageTimes()
        times.record(1000, 1010, 1110, None)
        times.record(1000, None, 1110, 1200)  # Without T1, neither stage beside it can be known.
        s = times.snapshot()['stages']
        self.assertEqual([(s[n]['count'], s[n]['missing']) for n in ('validate', 'process', 'accept')], [(1, 1), (1, 1), (1, 1)])
        empty = StageTimes().snapshot()['stages']['accept']
        self.assertEqual((empty['count'], empty['min_ns'], empty['mean_ns'], empty['max_ns'], empty['p50_upper_ns']),
                         (0, None, None, None, None))

    def test_a_clock_that_goes_back_gives_no_duration(self):
        times = StageTimes()
        times.record(1000, 999, 1110, 1105)
        s = times.snapshot()
        self.assertEqual(s['clock_anomalies'], 2)
        self.assertEqual([v['count'] for v in s['stages'].values()], [0, 1, 0])
        self.assertEqual([v['missing'] for v in s['stages'].values()], [0, 0, 0])

    def test_percentiles_bound_an_independent_sort(self):
        import random
        rng, times, values = random.Random(5), StageTimes(), []
        for _ in range(5000):
            ns = int(rng.lognormvariate(9, 2))
            values.append(ns)
            times.record(0, ns, None, None)
        values.sort()
        stage = times.snapshot()['stages']['validate']
        for label, fraction in (('p50', .5), ('p95', .95), ('p99', .99), ('p999', .999)):
            exact = values[-(-int(5000 * fraction * 1000) // 1000) - 1]
            self.assertTrue(exact <= stage[label + '_upper_ns'] <= 2 * exact + 1, label)
        self.assertEqual((stage['min_ns'], stage['max_ns'], stage['mean_ns']), (values[0], values[-1], sum(values) / 5000))

    def test_too_few_samples_have_no_percentile(self):
        for count, known in ((0, ()), (1, ('p50',)), (19, ('p50',)), (20, ('p50', 'p95')), (99, ('p50', 'p95')),
                             (100, ('p50', 'p95', 'p99')), (999, ('p50', 'p95', 'p99')),
                             (1000, ('p50', 'p95', 'p99', 'p999'))):
            times = StageTimes()
            for _ in range(count):
                times.record(0, 5, None, None)
            stage = times.snapshot()['stages']['validate']
            self.assertEqual(tuple(p for p in ('p50', 'p95', 'p99', 'p999') if stage[p + '_upper_ns'] is not None), known)

    def test_sampling_is_fixed_and_reported(self):
        for every, sampled in ((0, 0), (1, 100), (7, 15), (1000, 1)):
            times = StageTimes(every)
            for i in range(100):
                times.record(0, i, i, i)
            s = times.snapshot()
            self.assertEqual((s['every'], s['samples'], s['sampled'], s['stages']['validate']['count']), (every, 100, sampled, sampled))
        for bad in (-1, True, 1.5, 1_000_001, None):
            with self.assertRaises(ValueError):
                StageTimes(bad)

    def test_the_default_sampling_visits_every_place_in_a_batch(self):
        for batch in (16, 64):
            self.assertEqual({i % batch for i in range(0, STAGE_SAMPLING * batch, STAGE_SAMPLING)}, set(range(batch)))

    def test_an_enormous_duration_stays_in_the_last_bucket(self):
        times = StageTimes()
        times.record(0, 1 << 200, None, None)
        self.assertEqual(times.snapshot()['stages']['validate']['count'], 1)

    def test_a_snapshot_is_never_half_a_sample(self):
        times, stop, problems = StageTimes(), threading.Event(), []

        def watch():
            while not stop.is_set():
                s = times.snapshot()
                if [v['count'] + v['missing'] for v in s['stages'].values()] != [s['sampled']] * 3:
                    problems.append(s)
        thread = threading.Thread(target=watch)
        thread.start()
        for i in range(20000):
            times.record(0, i, i, None if i % 3 else i)
        stop.set()
        thread.join()
        self.assertEqual(problems, [])


class EpochTests(unittest.TestCase):
    def setUp(self):
        self.now, self.totals = 0, dict(requests=0, crc=0)
        self.ledger = EpochLedger(lambda: dict(self.totals), lambda: self.now)

    def test_epochs_and_the_time_between_them_divide_the_totals(self):
        self.totals['requests'] = 3  # Before the first handshake.
        self.ledger.begin(11)
        self.totals['requests'] = 10
        self.now = 50
        self.ledger.end('timeout')
        self.totals['crc'] = 2  # Between two epochs.
        self.ledger.begin(12)
        self.totals['requests'] = 14
        self.now = 80
        s = self.ledger.snapshot()
        self.assertEqual((s['epochs'], s['current']['epoch'], s['current']['nonce'], s['current']['duration_ns']), (2, 2, 12, 30))
        self.assertEqual(s['recent'][0]['counters'], dict(requests=7, crc=0))
        self.assertEqual(s['recent'][0]['ended'], 'timeout')
        self.assertEqual(s['current']['counters'], dict(requests=4, crc=0))
        self.assertEqual(s['outside'], dict(requests=3, crc=2))
        self.assertEqual(s['cumulative'], dict(requests=14, crc=2))

    def test_the_history_is_bounded_and_the_sum_still_exact(self):
        for nonce in range(1000):
            self.ledger.begin(nonce)
            self.totals['requests'] += 3
            self.ledger.end('failure')
        s = self.ledger.snapshot()
        self.assertEqual((s['epochs'], len(s['recent']), s['current']), (1000, EPOCH_HISTORY, None))
        self.assertEqual((s['cumulative']['requests'], s['outside']['requests']), (3000, 0))

    def test_repeated_ends_and_begins_count_once(self):
        self.ledger.end('stopped')
        self.ledger.begin(1)
        self.totals['requests'] = 5
        self.ledger.begin(2)
        self.ledger.end('stopped')
        self.ledger.end('stopped')
        s = self.ledger.snapshot()
        self.assertEqual([(e['epoch'], e['ended'], e['counters']['requests']) for e in s['recent']],
                         [(1, 'replaced', 5), (2, 'stopped', 0)])

    def test_a_clock_that_goes_back_gives_no_negative_duration(self):
        self.now = 100
        self.ledger.begin(1)
        self.now = 40
        self.ledger.end('stopped')
        self.assertEqual(self.ledger.snapshot()['recent'][0]['duration_ns'], 0)

    def test_an_error_kind_that_appears_later_is_counted(self):
        self.ledger.begin(1)
        self.totals['io_errors'] = 1
        self.assertEqual(self.ledger.snapshot()['current']['counters']['io_errors'], 1)


class WorkerEpochTests(unittest.TestCase):
    def test_a_lost_link_ends_its_epoch_and_a_new_one_begins(self):
        with tempfile.TemporaryDirectory() as directory:
            args = arguments(['--quiet', '--log', 'off', '--rate', '0', '--warmup-rate', '0'])
            args.run_dir = Path(directory)
            state, stop, opened = State(), threading.Event(), []
            worker = SerialWorker(state, args, stop)
            self.addCleanup(worker.close_outputs)

            def connect(*_):
                if len(opened) == 2:
                    stop.set()
                opened.append(Mock(is_open=True))
                return opened[-1]
            with patch('pi.transport.choose_port', return_value='/dev/mock'), \
                    patch('pi.transport.open_connection', side_effect=connect), patch('pi.transport.ports', return_value=[]), \
                    patch.object(stop, 'wait', side_effect=lambda timeout: stop.is_set()), patch.object(worker, 'negotiate'), \
                    patch.object(worker, 'exchange', return_value=None):
                worker.start()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            s = worker.epochs.snapshot()
        self.assertEqual([(e['epoch'], e['ended']) for e in s['recent']], [(1, 'timeout'), (2, 'timeout')])
        self.assertIsNone(s['current'])
        for name, total in s['cumulative'].items():
            self.assertEqual(total, s['outside'][name] + sum(e['counters'][name] for e in s['recent']), name)

    def ended_by(self, error, stop_first):
        with tempfile.TemporaryDirectory() as directory:
            args = arguments(['--quiet', '--log', 'off', '--rate', '0', '--warmup-rate', '0'])
            args.run_dir = Path(directory)
            stop = threading.Event()
            worker = SerialWorker(State(), args, stop)
            self.addCleanup(worker.close_outputs)

            def exchange(_):
                if stop_first:
                    stop.set()
                raise error

            def wait(timeout):
                if worker.epochs.number:  # The wait before a reconnect: one connection is enough.
                    stop.set()
                return stop.is_set()
            with patch('pi.transport.choose_port', return_value='/dev/mock'), \
                    patch('pi.transport.open_connection', return_value=Mock(is_open=True)), \
                    patch('pi.transport.ports', return_value=[]), patch.object(stop, 'wait', side_effect=wait), \
                    patch.object(worker, 'negotiate'), patch.object(worker, 'exchange', side_effect=exchange):
                worker.start()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            return [e['ended'] for e in worker.epochs.snapshot()['recent']], worker.failure

    def test_a_link_error_ends_the_epoch_as_a_failure(self):
        self.assertEqual(self.ended_by(OSError('unplugged'), False), (['failure'], None))

    def test_a_fatal_error_ends_the_epoch_as_a_failure(self):
        error = RuntimeError('defect')
        self.assertEqual(self.ended_by(error, False), (['failure'], error))

    def test_an_error_after_the_stop_ends_the_epoch_as_stopped(self):
        self.assertEqual(self.ended_by(OSError('closed'), True), (['stopped'], None))

    def test_a_reader_cannot_change_the_history(self):
        ledger = EpochLedger(lambda: {'requests': 3})
        ledger.begin(1)
        ledger.end('failure')
        ledger.snapshot()['recent'][0]['counters']['requests'] = 999
        self.assertEqual(ledger.snapshot()['recent'][0]['counters']['requests'], 0)


class RenewalTests(unittest.TestCase):
    def worker(self, directory):
        args = arguments(['--quiet', '--log', 'off'])
        args.run_dir = Path(directory)
        worker = SerialWorker(State(), args, threading.Event())
        self.addCleanup(worker.close_outputs)
        worker._last_read_duration_ns = 0  # Set by the read that is replaced here.
        return worker

    def test_an_idle_renewal_is_a_new_epoch_with_a_new_nonce(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(directory)
            self.addCleanup(worker.event_file.close)
            worker._begin_epoch()
            first, worker.request_id = worker.nonce, 9
            worker.last_exchange = time.monotonic() - 60
            worker.args.timeout = .01
            with patch.object(worker, '_configure'), patch.object(worker, '_reset'), patch.object(worker, 'negotiate'), \
                    patch.object(worker, '_write', side_effect=lambda _, data: len(data)), patch.object(worker, '_read', return_value=b''):
                worker.exchange(Mock())
            s = worker.epochs.snapshot()
        self.assertEqual((s['epochs'], s['recent'][0]['ended'], s['recent'][0]['nonce']), (2, 'idle_renewal', first))
        self.assertEqual((s['current']['nonce'], worker.request_id), (worker.nonce, 1))
        self.assertNotEqual(worker.nonce, first)
        self.assertEqual((s['recent'][0]['counters']['requests'], s['current']['counters']['requests']), (0, 1))

    def test_a_stop_during_the_renewal_begins_no_epoch(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(directory)
            self.addCleanup(worker.event_file.close)
            worker._begin_epoch()
            worker.last_exchange = time.monotonic() - 60
            with patch.object(worker, '_configure'), patch.object(worker, '_reset'), \
                    patch.object(worker, '_write', side_effect=lambda _, data: len(data)), \
                    patch.object(worker, 'negotiate', side_effect=lambda _: worker.stop.set()):
                worker.exchange(Mock())
            s = worker.epochs.snapshot()
        self.assertEqual((s['epochs'], s['current'], s['recent'][0]['ended']), (1, None, 'idle_renewal'))


class BufferAccounting(unittest.TestCase):
    def test_a_sample_after_close_is_counted_as_refused(self):
        buffer = SampleBuffer(2)
        buffer.close()
        self.assertIsNone(buffer.publish(Mock(lock=threading.Lock()), {'sequence': 1}, {}, 'custom'))
        self.assertEqual((buffer.refused, buffer.dropped), (1, 0))

    def test_a_refused_offer_has_no_admission_time(self):
        for answer in (True, False):
            buffer = SampleBuffer(2)
            # None: the row has no immutable form, and the buffer passes the row itself on.
            buffer._capture = Mock(_snapshot=Mock(return_value=None), _offer_sample=Mock(return_value=answer))
            accepted_ns = buffer.publish(MagicMock(), {'sequence': 1}, {}, 'custom')
            self.assertEqual(accepted_ns is not None, answer)


class SnapshotTests(unittest.TestCase):
    def wait(self, client, count):
        limit = time.monotonic() + 20
        while client.metrics().accepted < count:
            self.assertLess(time.monotonic(), limit)
            time.sleep(.005)

    def test_the_snapshot_follows_the_session(self):
        client = Client(ClientConfig(backend='simulator', boot_wait=0))
        before = client._runtime_snapshot()
        self.assertEqual((before['version'], before['connected'], before['timing'], before['epochs'], before['capture']),
                         (1, False, None, None, None))
        # Every sample is timed here, so that the counts can be compared exactly.
        with (tempfile.TemporaryDirectory() as directory, patch('pi.runtime_observation.STAGE_SAMPLING', 1), client):
            capture = client.start_capture(Path(directory) / 'c')
            start = client.metrics().accepted
            self.wait(client, start + 30)
            live = client._runtime_snapshot()
            self.assertTrue(live['connected'])
            self.assertEqual(live['capture']['state'], 'recording')
            capture.stop(timeout=10)
            limit = time.monotonic() + 10
            while True:  # The worker records the times of a sample just after it was admitted.
                s = client._runtime_snapshot()
                if (s['timing']['stages']['accept']['count'] == s['capture']['progress']['admitted'] - 1
                        or time.monotonic() > limit):
                    break
                time.sleep(.005)
            self.assertGreater(s['snapshot_ns'], live['snapshot_ns'])
            self.assertEqual((s['epochs']['epochs'], s['epochs']['current']['epoch']), (1, 1))
            p, timing = s['capture']['progress'], s['timing']
            self.assertEqual(p['flushed'], p['written'])
            self.assertIsNone(p['durable'])
            self.assertEqual(timing['clock_anomalies'], 0)
            # Every admitted sample has T3; the others are missing, not zero.
            self.assertEqual(timing['stages']['accept']['count'], p['admitted'] - 1)
            self.assertEqual(timing['stages']['accept']['count'] + timing['stages']['accept']['missing'], timing['sampled'])
            generation = s['generation']
        closed = client._runtime_snapshot()
        self.assertFalse(closed['connected'])
        self.assertEqual(closed['generation'], generation)
        with client:  # A new session cannot inherit the old capture, epochs or times.
            again = client._runtime_snapshot()
            self.assertGreater(again['generation'], generation)
            self.assertIsNone(again['capture'])
            self.assertEqual(again['epochs']['epochs'], 1)
            self.assertEqual(again['timing']['every'], STAGE_SAMPLING)

    def test_readers_that_stall_do_not_stop_the_session(self):
        with Client(ClientConfig(backend='simulator', boot_wait=0)) as client:
            kept = [client._runtime_snapshot() for _ in range(200)]  # Held, never consumed.
            stop, problems = threading.Event(), []

            def read():
                try:
                    while not stop.is_set():
                        s = client._runtime_snapshot()
                        q = s['queue']
                        assert q['queued'] <= q['capacity'] and q['queued'] <= q['high_water']
                except BaseException as error:
                    problems.append(error)
            threads = [threading.Thread(target=read) for _ in range(3)]
            for thread in threads:
                thread.start()
            start = client.metrics().accepted
            self.wait(client, start + 50)
            stop.set()
            for thread in threads:
                thread.join(10)
            self.assertEqual(problems, [])
            self.assertEqual(len(kept), 200)


if __name__ == '__main__':
    unittest.main()

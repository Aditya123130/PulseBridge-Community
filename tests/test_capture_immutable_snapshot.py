"""Private capture-active representation equivalence, not performance acceptance."""
from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

import pi.capture as capture
from pi.capture import CaptureHandle
from pi.capture_format import CaptureReader
from pi.engine import State
from pi.session import SampleBuffer
from pi.sdk_models import Sample


class ImmutableSnapshotTests(unittest.TestCase):
    def row(self, **updates):
        payload = json.loads((Path(__file__).parent/'fixtures/capture-v1-golden.jsonl').read_bytes().splitlines()[1])['data']['payload']
        row = dict(payload)
        row['movement_pct'] = row.pop('movement_micro_pct') / 1_000_000
        row['latency_us'] = row.pop('latency_ns') / 1000
        row['decision'] = 'WARMUP'
        row.pop('source_kind')
        row.update(updates)
        return row

    def factory(self):
        factory = getattr(capture, '_snapshot_from_row', None)
        self.assertIsNotNone(factory, 'private immutable snapshot factory is absent')
        return factory

    def make(self, root, name='capture', generation=1):
        handle = CaptureHandle(Path(root)/name, session_id=str(uuid.UUID(int=1)), generation=generation)
        self.addCleanup(lambda: handle.stop(timeout=2, cancel=True))
        return handle

    def public(self, row):
        return Sample.from_row(row, row['_source_kind'], row['_generation'])

    def balanced(self, status):
        self.assertEqual(status.offered, status.admitted + status.rejected)
        self.assertEqual(status.admitted, status.written + status.failed + status.discarded + status.pending)

    def test_snapshot_is_detached_and_immutable_including_generation(self):
        row = self.row(source='original')
        snapshot = self.factory()(row, 'custom', 1)
        self.assertIsNotNone(snapshot)
        before = snapshot.values
        row['source'] = 'changed'
        row['movement_pct'] = 99
        self.assertEqual(snapshot.values, before)
        self.assertIn('original', snapshot.values)
        for name, value in [('values', ()), ('capture_values', ()), ('generation', 2)]:
            with self.assertRaises((FrozenInstanceError, AttributeError, TypeError)):
                setattr(snapshot, name, value)
        with self.assertRaises(TypeError):
            snapshot.values[0] = 2

    def test_unsupported_mutable_or_custom_primitives_use_original_fallback(self):
        class Text(str):
            pass
        factory = self.factory()
        for key, value in [('source', []), ('source', Text('x')), ('movement_pct', float('nan')), ('request_id', True)]:
            with self.subTest(key=key, value=type(value)):
                self.assertIsNone(factory(self.row(**{key: value}), 'custom', 1))

    def test_snapshot_validates_immutable_values_directly(self):
        factory = self.factory()
        cases = (
            (self.row(symbol="漢😀"), "custom", True),
            (self.row(nonce=(1 << 32) - 1), "custom", True),
            (self.row(nonce=1 << 32), "custom", False),
            (self.row(source="é" * 2049), "custom", False),
            (self.row(request_started_ns=(1 << 64) - 1, received_ns=0), "custom", False),
            (self.row(), "unsupported", False),
        )
        for row, source_kind, valid in cases:
            with self.subTest(source_kind=source_kind, valid=valid):
                with patch.object(capture, '_sample_payload_valid',
                                  side_effect=AssertionError('temporary mapping validation')):
                    snapshot = factory(row, source_kind, 1)
                self.assertIsNotNone(snapshot)
                self.assertIs(snapshot.capture_valid, valid)
                self.assertIs(capture._sample_payload_valid(
                    capture._CapturePayload(snapshot).to_dict()), valid)

    def test_exact_file_bytes_match_original_dictionary_path(self):
        factory = self.factory()
        with tempfile.TemporaryDirectory() as root, patch.object(capture.uuid, 'uuid4', return_value=uuid.UUID(int=2)), patch.object(capture.time, 'monotonic_ns', return_value=1000):
            left = self.make(root, 'left')
            right = self.make(root, 'right')
            for row in [self.row(symbol='漢😀', source='a\n\\"', movement_pct=-.0000005), self.row(index=2**64-1, movement_pct=1.0000005, nonce=2**32-1)]:
                self.assertTrue(left._offer_sample(row, 'custom', 1))
                self.assertTrue(right._offer_sample(factory(row, 'custom', 1), 'custom', 1))
            self.assertTrue(left.stop(timeout=2).complete)
            self.assertTrue(right.stop(timeout=2).complete)
            self.assertEqual(left.path.read_bytes(), right.path.read_bytes())
            self.assertEqual(tuple(CaptureReader(left.path).records()), tuple(CaptureReader(right.path).records()))

    def test_application_full_does_not_drop_capture_records(self):
        self.factory()
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root)
            b = SampleBuffer(1, 1); b._capture = h
            state = State(0, 1)
            for _ in range(2): b.publish(state, self.row(), {}, 'custom')
            result = self.public(b.get(1))
            self.assertEqual(result.index, 1)
            self.assertEqual(b.dropped, 1)
            status = h.stop(timeout=2); self.balanced(status)
            self.assertEqual([r.payload['index'] for r in CaptureReader(h.path).records() if r.kind == 'sample'], [1, 2])

    def test_capture_invalid_public_valid_still_delivers(self):
        self.factory()
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            b.publish(State(0, 1), self.row(source='x'*4097), {}, 'custom')
            self.assertEqual(self.public(b.get(1)).source, 'x'*4097)
            status = h.stop(timeout=2); self.balanced(status)
            self.assertEqual(status.primary_error, 'invalid_record')

    def test_capture_valid_public_invalid_preserves_delayed_constructor_error(self):
        self.factory()
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            b.publish(State(0, 1), self.row(latency_us=-.0001), {}, 'custom')
            with self.assertRaises(ValueError): self.public(b.get(1))
            status = h.stop(timeout=2); self.assertTrue(status.complete); self.balanced(status)
            records = [r for r in CaptureReader(h.path).records() if r.kind == 'sample']
            self.assertEqual(records[0].payload['latency_ns'], 0)

    def test_source_and_application_changes_cannot_change_capture(self):
        self.factory()
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            row = self.row(source='original'); b.publish(State(0, 1), row, {}, 'custom')
            row['source'] = 'replaced'
            sample = self.public(b.get(1)); self.assertEqual(sample.source, 'original')
            with self.assertRaises(FrozenInstanceError): sample.source = 'application'
            self.assertTrue(h.stop(timeout=2).complete)
            record = next(r for r in CaptureReader(h.path).records() if r.kind == 'sample')
            self.assertEqual(record.payload['source'], 'original')

    def test_stale_snapshot_cannot_be_retargeted_to_new_generation(self):
        snapshot = self.factory()(self.row(), 'custom', 1)
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root, generation=2)
            before = h.status().offered
            self.assertFalse(h._offer_sample(snapshot, 'custom', 2))
            self.assertEqual(h.status().offered, before)
            self.assertTrue(h.stop(timeout=2).complete)

    def test_disabled_path_has_no_snapshot_factory_or_capture_lock_work(self):
        self.factory()
        class CountingRow(dict):
            copies = 0
            def copy(self):
                self.copies += 1
                return super().copy()
        row = CountingRow(self.row()); b = SampleBuffer(2, 1)
        with patch.object(capture, '_snapshot_from_row', side_effect=AssertionError('disabled snapshot allocation')):
            b.publish(State(0, 1), row, {}, 'custom')
        self.assertEqual(row.copies, 1)
        self.assertEqual(self.public(b.get(1)).generation, 1)

    def test_snapshot_allocation_failure_falls_back_without_transport_failure(self):
        self.factory()
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            with patch.object(capture, '_snapshot_from_row', side_effect=MemoryError('snapshot-only allocation')):
                b.publish(State(0, 1), self.row(), {}, 'custom')
            self.assertEqual(self.public(b.get(1)).index, 1)
            self.assertTrue(h.stop(timeout=2).complete)

    def test_cancel_keeps_only_one_inflight_sample_and_retires_queued(self):
        factory = self.factory(); entered, release = threading.Event(), threading.Event()
        original = CaptureHandle._line
        def line(owner, body):
            if body.get('kind') == 'sample' and body['seq'] == 2:
                entered.set()
                if not release.wait(3): raise OSError('fixture release missing')
            return original(owner, body)
        with tempfile.TemporaryDirectory() as root, patch.object(CaptureHandle, '_line', line):
            h = self.make(root)
            try:
                self.assertTrue(h._offer_sample(factory(self.row(), 'custom', 1), 'custom', 1))
                self.assertTrue(entered.wait(2))
                for index in [2, 3]: self.assertTrue(h._offer_sample(factory(self.row(index=index), 'custom', 1), 'custom', 1))
                self.assertTrue(h.stop(timeout=0, cancel=True).writer_alive)
            finally: release.set()
            status = h.wait(timeout=2); self.balanced(status)
            self.assertEqual((status.written, status.discarded, status.pending), (2, 2, 0))
            self.assertFalse(status.writer_alive)

    def test_stopped_handle_does_not_gain_reservations_or_block_application(self):
        self.factory()
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); self.assertTrue(h.stop(timeout=2).complete)
            before = h.status(); b = SampleBuffer(2, 1); b._capture = h
            b.publish(State(0, 1), self.row(), {}, 'custom')
            self.assertEqual(self.public(b.get(1)).index, 1)
            self.assertEqual(h.status(), before)

    def test_capture_projection_uses_the_same_detached_primitive_values(self):
        class ChangedAfterRead(dict):
            def __getitem__(self, key):
                value = super().__getitem__(key)
                if key == 'source': self['source'] = 'changed-after-read'
                return value
        snapshot = self.factory()(ChangedAfterRead(self.row(source='original')), 'custom', 1)
        self.assertEqual(snapshot.values[6], 'original')
        self.assertEqual(snapshot.capture_values[5], snapshot.values[6])

    def test_capture_reservation_includes_one_inflight_and_rejects_independently(self):
        from pi.capture_models import CaptureConfig
        factory = self.factory(); entered, release = threading.Event(), threading.Event()
        original = CaptureHandle._line
        def line(owner, body):
            if body.get('kind') == 'sample':
                entered.set()
                if not release.wait(3): raise OSError('fixture release missing')
            return original(owner, body)
        with tempfile.TemporaryDirectory() as root, patch.object(CaptureHandle, '_line', line):
            h = CaptureHandle(Path(root)/'capture', session_id=str(uuid.UUID(int=1)), generation=1, config=CaptureConfig(max_pending_records=2))
            self.addCleanup(lambda: h.stop(timeout=2, cancel=True))
            try:
                self.assertTrue(h._offer_sample(factory(self.row(), 'custom', 1), 'custom', 1))
                self.assertTrue(entered.wait(2))
                self.assertTrue(h._offer_sample(factory(self.row(index=2), 'custom', 1), 'custom', 1))
                before = h.status()
                self.assertEqual(before.pending, 2)
                self.assertGreater(before.pending_bytes, 0)
                b = SampleBuffer(1, 1); b._capture = h
                b.publish(State(0, 1), self.row(index=3), {}, 'custom')
                self.assertEqual(self.public(b.get(1)).index, 1)
                self.assertEqual(h.status().primary_error, 'queue_limit')
            finally: release.set()
            status = h.wait(timeout=2); self.balanced(status)
            self.assertEqual((status.failed, status.discarded, status.pending), (0, 1, 0))
            self.assertEqual(status.pending_bytes, 0)

    def test_writer_failure_retires_snapshot_without_corrupting_application(self):
        self.factory(); entered, release = threading.Event(), threading.Event()
        original = CaptureHandle._line
        def line(owner, body):
            if body.get('kind') == 'sample':
                entered.set()
                if not release.wait(3): raise OSError('fixture release missing')
                raise OSError('deterministic writer failure')
            return original(owner, body)
        with tempfile.TemporaryDirectory() as root, patch.object(CaptureHandle, '_line', line):
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            try:
                b.publish(State(0, 1), self.row(), {}, 'custom')
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.public(b.get(1)).index, 1)
            finally: release.set()
            status = h.stop(timeout=2); self.balanced(status)
            self.assertEqual((status.failed, status.pending, status.pending_bytes), (1, 0, 0))
            self.assertEqual(status.primary_error, 'write_failed')

    def test_application_owner_allocation_failure_does_not_lose_capture(self):
        self.factory()
        import pi.session as session
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            with patch.object(session, '_QueuedSample', side_effect=MemoryError('app owner allocation')):
                with self.assertRaises(MemoryError): b.publish(State(0, 1), self.row(), {}, 'custom')
            self.assertTrue(h.stop(timeout=2).complete)
            self.assertEqual(len([r for r in CaptureReader(h.path).records() if r.kind == 'sample']), 1)

    def test_public_constructor_validation_is_executed_on_consumption(self):
        self.factory()
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            b.publish(State(0, 1), self.row(), {}, 'custom')
            with patch.object(Sample, '__post_init__', side_effect=ValueError('constructor oracle')):
                with self.assertRaisesRegex(ValueError, 'constructor oracle'): self.public(b.get(1))
            self.assertTrue(h.stop(timeout=2).complete)

    def test_all_snapshot_owners_are_released_after_delivery_drain_and_close(self):
        self.factory()
        import gc
        from pi._sample_snapshot import _SampleSnapshot
        gc.collect()
        before = {id(v) for v in gc.get_objects() if type(v) is _SampleSnapshot}
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            b.publish(State(0, 1), self.row(), {}, 'custom')
            self.public(b.get(1))
            self.assertTrue(h.stop(timeout=2).complete)
            b.close()
            gc.collect()
            self.assertEqual({id(v) for v in gc.get_objects() if type(v) is _SampleSnapshot}, before)

    def test_cancel_before_reservation_and_empty_shutdown_keep_accounting(self):
        factory = self.factory()
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); h.stop(timeout=2, cancel=True)
            before = h.status()
            self.assertFalse(h._offer_sample(factory(self.row(), 'custom', 1), 'custom', 1))
            self.assertEqual(h.status(), before)
            self.balanced(before)

    def test_capture_payload_allocation_failure_keeps_both_owner_accounts(self):
        self.factory()
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            with patch.object(capture._CapturePayload, '__init__', side_effect=MemoryError('payload wrapper allocation')):
                b.publish(State(0, 1), self.row(), {}, 'custom')
            self.assertEqual(self.public(b.get(1)).index, 1)
            status = h.stop(timeout=2); self.assertTrue(status.complete); self.balanced(status)

    def test_writer_materialization_allocation_failure_is_retired_once(self):
        self.factory()
        # A valid sample is encoded from its snapshot (_sample_canonical, O2), not via to_dict.
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            with patch.object(capture, '_sample_canonical', side_effect=MemoryError('writer payload allocation')):
                b.publish(State(0, 1), self.row(), {}, 'custom')
                self.assertEqual(self.public(b.get(1)).index, 1)
                status = h.stop(timeout=2)
            self.balanced(status)
            self.assertEqual((status.failed, status.pending, status.pending_bytes), (1, 0, 0))
            self.assertEqual(status.primary_error, 'write_failed')

    def test_capture_active_order_is_proved_before_application_admission(self):
        self.factory()
        from pi._sample_snapshot import _SampleSnapshot
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); b = SampleBuffer(2, 1); b._capture = h
            original = b.push
            def push(row, source_kind):
                self.assertIs(type(row), _SampleSnapshot)
                self.assertEqual(h.status().admitted, 2)
                self.assertEqual(b._offered, 0)
                return original(row, source_kind)
            with patch.object(b, 'push', push): b.publish(State(0, 1), self.row(), {}, 'custom')
            self.assertEqual(self.public(b.get(1)).index, 1)
            self.assertTrue(h.stop(timeout=2).complete)

    def test_application_queue_residence_time_remains_owner_local(self):
        self.factory()
        class Observations:
            def __init__(self): self.times = []
            def increment(self, *args): pass
            def timing(self, *args): self.times.append(args)
        with tempfile.TemporaryDirectory() as root:
            h = self.make(root); obs = Observations(); b = SampleBuffer(2, 1, obs); b._capture = h
            with patch.object(capture.time, 'monotonic_ns', return_value=1000): b.publish(State(0, 1), self.row(), {}, 'custom')
            with patch.object(capture.time, 'monotonic_ns', return_value=1500): self.public(b.get(1))
            self.assertEqual(obs.times, [('queue_residence', 500)])
            self.assertTrue(h.stop(timeout=2).complete)

    def test_projection_boundary_table_matches_original_strict_schema_and_size(self):
        import copy
        from pi.capture_format import _payload, encode_line, ZERO_HASH
        from pi.capture_models import CaptureFormatError
        from pi._sample_snapshot import _CapturePayload
        factory = self.factory()
        changes = [('index', -1), ('index', 2**64-1), ('index', 2**64),
                   ('request_id', True), ('request_id', 2**32-1), ('request_id', 2**32),
                   ('movement_pct', -0.0000005), ('movement_pct', 1.0000005),
                   ('movement_pct', 1e100), ('movement_pct', float('inf')),
                   ('latency_us', -0.0001), ('latency_us', -1), ('latency_us', 2**64),
                   ('source', '漢'*1365), ('source', '漢'*1366), ('source', '😀'*1024),
                   ('source', '😀'*1025), ('source', '\ud800'), ('nonce', 2**32),
                   ('request_started_ns', 2**64), ('received_ns', 0), ('classified_ns', 0)]
        for key, value in changes:
            with self.subTest(key=key, value=repr(value)[:25]):
                row = self.row(**{key: value}); before = copy.deepcopy(row)
                snapshot = factory(row, 'custom', 1)
                fields = ('index', 'request_id', 'sequence', 'boot_id', 'symbol', 'source',
                          'request_started_ns', 'received_ns', 'classified_ns', 'nonce')
                try:
                    original = {k: row[k] for k in fields}
                    original.update(source_kind='custom', movement_micro_pct=round(row['movement_pct']*1_000_000), latency_ns=round(row['latency_us']*1000))
                except (TypeError, ValueError, OverflowError): original = {'invalid': None}
                valid = capture._bounded_payload(original)
                if valid:
                    try: _payload(dict(kind='sample', payload=original))
                    except CaptureFormatError: valid = False
                if snapshot is not None:
                    self.assertEqual(snapshot.capture_valid, valid)
                    if valid:
                        for seq in [9, 10, 99, 100, 2**64-1]:
                            body = dict(kind='sample', seq=seq, logical_ns=999, capture_id=str(uuid.UUID(int=2)), session_id=str(uuid.UUID(int=1)), generation=1, payload=original)
                            encoded = encode_line(body, ZERO_HASH)[0]
                            immutable = dict(body, payload=_CapturePayload(snapshot))
                            self.assertEqual(capture._record_size(immutable), len(encoded))
                            self.assertEqual(dict(immutable['payload'].items()), original)
                else: self.assertFalse(valid)
                if type(value) is float and value != value: continue
                self.assertEqual(row, before)

    def test_application_snapshot_mapping_is_fixed_and_owner_metadata_is_separate(self):
        factory = self.factory()
        from pi._sample_snapshot import _QueuedSample, _SampleSnapshot
        snapshot = factory(self.row(), 'custom', 1)
        for queued_ns in [None, 1000]:
            row = _QueuedSample(snapshot, queued_ns)
            self.assertEqual(len(row), 14 + (queued_ns is not None))
            self.assertEqual(len(tuple(row)), len(row))
            self.assertEqual(row['_generation'], 1)
            with self.assertRaises(KeyError): row['unrelated_analysis_state']
            if queued_ns is None:
                with self.assertRaises(KeyError): row['_queued_ns']
            else: self.assertEqual(row['_queued_ns'], 1000)
            with self.assertRaises(FrozenInstanceError): row.queued_ns = 2000
        self.assertIsNone(factory(self.row(), [], 1))
        self.assertIsNone(factory(self.row(), 'custom', True))
        with patch.object(_SampleSnapshot, '__init__', side_effect=MemoryError('snapshot allocation')):
            self.assertIsNone(factory(self.row(), 'custom', 1))

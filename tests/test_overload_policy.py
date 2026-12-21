"""V8.5 M12: overload policy across the SDK handoff and the capture.

The SDK handoff drops new samples when full and counts them; the capture
rejects a record it cannot queue and ends visibly. Neither blocks acquisition,
and no sample leaves either population uncounted. docs/V85_OVERLOAD_AND_RESOURCE_POLICY.md
"""
from pathlib import Path
import tempfile
import time
import unittest

from pi import Client, ClientConfig
from pi.capture_format import CaptureReader
from pi.capture_models import CaptureConfig, CaptureIncompleteError
from pi.capture_selection import capture_engines

POLICIES = (dict(wake_policy='immediate'),
            dict(wake_policy='batch', wake_batch_records=64, wake_budget_s=.01),
            dict(wake_policy='adaptive', wake_batch_records=64, wake_budget_s=.01))


def engines():
    yield 'python'
    if capture_engines()['native']:
        yield 'native'


class OverloadPolicyTests(unittest.TestCase):
    def overload(self, engine, policy, *, until_rejected=False, **limits):
        with tempfile.TemporaryDirectory() as d, \
                Client(ClientConfig(backend='simulator', profile='fast', boot_wait=0), sample_capacity=4) as client:
            config = CaptureConfig(**{'max_pending_records': 1, **limits, **policy})
            handle = client.start_capture(Path(d) / 'capture.jsonl', config=config, engine=engine)
            deadline = time.monotonic() + 5
            while (client.metrics().dropped == 0 or (until_rejected and handle.status().rejected == 0)) \
                    and time.monotonic() < deadline:
                time.sleep(.01)  # Nobody reads: the handoff must fill and drop.
            mid = client.metrics()
            ended = handle.stop(timeout=5)
            accepted_at_end = client.metrics().accepted
            deadline = time.monotonic() + 5
            while client.metrics().accepted <= accepted_at_end and time.monotonic() < deadline:
                time.sleep(.01)
            after = client.metrics()
            rows, refused = [], False
            try:
                for record in CaptureReader(handle.path).records():
                    rows.append(record)
            except CaptureIncompleteError:
                refused = True  # The footer says incomplete; the records before it stand.
        return mid, ended, after, accepted_at_end, rows, refused

    def test_every_sample_is_counted_and_acquisition_outlives_the_capture(self):
        # A one-record capture queue: whether it overflows depends on the writer and
        # the sample rate, so the accounting is checked either way. The overflow
        # itself is forced in the next test, and with a full pipe per engine and
        # policy in test_capture_engines (stalled writer).
        for engine in engines():
            for policy in POLICIES:
                with self.subTest(engine=engine, policy=policy['wake_policy']):
                    self.check(*self.overload(engine, policy))

    def test_a_rejected_record_ends_the_capture_and_acquisition_goes_on(self):
        # 400 pending bytes hold the lifecycle record (282) but no sample (about 550),
        # so the first sample is rejected whatever the writer does. The record limit stays out of
        # the way, and a writer that has not run yet leaves the lifecycle record discarded.
        for engine in engines():
            for policy in POLICIES:
                with self.subTest(engine=engine, policy=policy['wake_policy']):
                    result = self.overload(engine, policy, until_rejected=True,
                                           max_pending_bytes=400, max_pending_records=8)
                    ended = result[1]
                    self.assertEqual((ended.primary_error, ended.admitted, ended.rejected), ('byte_limit', 1, 1))
                    self.check(*result)

    def check(self, mid, ended, after, accepted_at_end, rows, refused):
        # SDK handoff: drop newest, count it, keep acquiring.
        self.assertGreater(mid.dropped, 0)
        self.assertEqual(after.accepted, after.delivered + after.queued + after.dropped + after.discarded)
        self.assertLessEqual(after.queued, 4)
        self.assertGreater(after.accepted, accepted_at_end, 'acquisition stopped with the capture')
        # Capture: every offer is admitted or rejected; every admission has one outcome.
        self.assertEqual(ended.offered, ended.admitted + ended.rejected)
        self.assertEqual(ended.admitted, ended.written + ended.failed + ended.discarded + ended.pending)
        self.assertEqual(ended.pending, 0)
        self.assertLessEqual(ended.high_water_records, 1)
        if ended.rejected:
            self.assertIn(ended.primary_error, ('queue_limit', 'byte_limit'))
            self.assertFalse(ended.complete)
        else:
            self.assertTrue(ended.complete, ended)
        # What was written verifies as a gap-free prefix, and an incomplete capture says so.
        self.assertEqual([r.seq for r in rows], list(range(1, len(rows) + 1)))
        self.assertEqual(len(rows), ended.written)
        self.assertEqual(refused, not ended.complete)


if __name__ == '__main__':
    unittest.main()

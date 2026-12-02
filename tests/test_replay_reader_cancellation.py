from pathlib import Path
import threading
import unittest
import pi.capture_models as models
from pi.capture_format import CaptureReader


class ReplayReaderCancellationTests(unittest.TestCase):
    def test_reader_cancellation_before_first_bounded_line(self):
        self.assertTrue(hasattr(models, 'CaptureCancelledError'), 'reader cancellation exception missing')
        event = threading.Event(); event.set()
        fixture = Path(__file__).parent / 'fixtures/capture-v1-golden.jsonl'
        with self.assertRaises(models.CaptureCancelledError):
            CaptureReader(fixture).verify(cancel_event=event)

    def test_cancel_after_first_output_prevents_exhaustion_success(self):
        self.assertTrue(hasattr(models, 'CaptureCancelledError'), 'reader cancellation exception missing')
        event = threading.Event()
        fixture = Path(__file__).parent / 'fixtures/capture-v1-golden.jsonl'
        iterator = CaptureReader(fixture).records(cancel_event=event)
        self.addCleanup(iterator.close)
        self.assertEqual(next(iterator).seq, 1)
        event.set()
        with self.assertRaises(models.CaptureCancelledError):
            next(iterator)

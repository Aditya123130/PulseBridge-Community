"""Exercise actual stream growth and cumulative selection resource limits."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from pi.capture_tools import inspect_capture, export_records
from pi.capture_format import CaptureReader
from pi.research_models import ResearchError
from replay_fixtures import capture


class StreamingLimits(unittest.TestCase):
    def test_source_growth_after_stat_is_bounded_during_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            source = capture(Path(directory) / 'capture', (1,))
            real = os.fdopen
            class GrowingSource:
                def __init__(self, wrapped):
                    self.wrapped = wrapped
                    self.grown = False
                def __getattr__(self, name):
                    return getattr(self.wrapped, name)
                def read(self, size):
                    if not self.grown:
                        self.grown = True
                        with source.open('ab') as output:
                            output.truncate(32 * 1024 * 1024 + 1)
                    return self.wrapped.read(size)
            with patch('pi.capture_tools.os.fdopen', lambda *a, **k: GrowingSource(real(*a, **k))):
                with self.assertRaises(ResearchError) as error:
                    inspect_capture(source)
            self.assertEqual(error.exception.code, 'capture_input_limit')

    def test_valid_capture_selection_cumulative_byte_limit_publishes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def expand(bodies):
                for body in bodies[1:-1]:
                    body['payload']['symbol'] = 'x' * 4096
            source = capture(root / 'capture', range(1800), bad=expand)
            self.assertEqual(CaptureReader(source).verify().records, 1800)
            with self.assertRaises(ResearchError) as error:
                export_records(source, root / 'selected')
            self.assertEqual(error.exception.code, 'export_byte_limit')
            self.assertFalse((root / 'selected').exists())


if __name__ == '__main__':
    unittest.main()

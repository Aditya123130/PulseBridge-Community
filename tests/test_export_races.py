import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from pi.exports import write_export
from pi.research_models import ResearchError


class ExportRaceTests(unittest.TestCase):
    def test_replaced_destination_never_reports_success_or_deletes_replacement(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/'result';original_write=os.write
            def replace(fd,data):
                count=original_write(fd,data);target.unlink();target.write_bytes(b'unrelated replacement');return count
            with patch('pi.exports.os.write',replace),self.assertRaises(ResearchError):write_export(target,b'approved result')
            self.assertEqual(target.read_bytes(),b'unrelated replacement')

    def test_fstat_failure_retains_unidentified_created_file_until_retry(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/'result';original_stat=os.fstat
            with patch('pi.exports.os.fstat',side_effect=OSError('injected')),self.assertRaises(ResearchError) as error:
                write_export(target,b'result')
            self.assertIsNotNone(error.exception.owner)
            self.assertTrue(target.exists())
            self.assertTrue(error.exception.owner.close(timeout=.5))
            self.assertFalse(target.exists())


if __name__=='__main__':unittest.main()

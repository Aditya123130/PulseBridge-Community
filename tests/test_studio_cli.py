"""Separate opt-in Studio launcher; legacy CLI stays unchanged."""

from pathlib import Path
import contextlib, io, tempfile, unittest
import runpy,sys
from unittest.mock import patch
from pi import studio


class StudioCLITests(unittest.TestCase):
    def test_module_entry_help_exits_without_starting_runtime(self):
        with patch.object(sys,'argv',['studio','--help']),contextlib.redirect_stdout(io.StringIO()),self.assertRaises(SystemExit) as result:
            runpy.run_module('pi.studio',run_name='__main__')
        self.assertEqual(result.exception.code,0)

    def test_launcher_retains_broker_until_pending_cleanup_completes(self):
        original=studio.StudioServer.server_close;calls=[]
        def close(server):
            original(server);calls.append(True)
            server.cleanup_result={'incomplete':len(calls)==1}
        with tempfile.TemporaryDirectory() as root,patch('pi.studio.getpass.getpass',return_value='a'*43),patch.object(studio.StudioServer,'serve_forever',side_effect=KeyboardInterrupt),patch.object(studio.StudioServer,'server_close',close),patch('pi.studio.time.sleep'),contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(studio.main(['--capture-root',root,'--port','0']),0)
        self.assertEqual(len(calls),2);self.assertIn('remains owned',errors.getvalue())

    def test_help_documents_loopback_and_capture_root(self):
        with (
            contextlib.redirect_stdout(io.StringIO()) as output,
            self.assertRaises(SystemExit) as result,
        ):
            studio.main(["--help"])
        self.assertEqual(result.exception.code, 0)
        self.assertIn("--capture-root", output.getvalue())
        self.assertIn("loopback", output.getvalue())

    def test_actual_simulator_start_and_shutdown_on_interrupt(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch("pi.studio.getpass.getpass", return_value="a" * 43),
            patch(
                "pi.studio.StudioServer.serve_forever", side_effect=KeyboardInterrupt
            ),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(studio.main(["--capture-root", root, "--port", "0"]), 0)
        self.assertIn("127.0.0.1", output.getvalue())
        self.assertNotIn("a" * 43, output.getvalue())

    def test_invalid_token_and_directory_are_not_success(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch("pi.studio.getpass.getpass", return_value="short"),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(studio.main(["--capture-root", root]), 2)
        with (
            patch("pi.studio.getpass.getpass", return_value="a" * 43),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(
                studio.main(["--capture-root", "/nonexistent-public-studio-root"]), 2
            )


if __name__ == "__main__":
    unittest.main()

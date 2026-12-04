"""CLI forwarding and diagnostic failure paths without physical-port claims."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pi import cli, doctor, software_benchmark


class CommandPaths(unittest.TestCase):
    def test_cli_version_and_run_forwarding(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as stopped:
                cli.main(["--version"])
        self.assertEqual(stopped.exception.code, 0)
        self.assertIn("8.4.0.dev1", output.getvalue())
        with patch("pi.app.main", return_value=7) as application:
            self.assertEqual(cli.main(["run", "--list-ports"]), 7)
            application.assert_called_once_with(["--list-ports"])

    def test_cli_forwards_doctor_and_benchmark_help(self):
        for command, module in (("doctor", "pi.doctor.main"), ("benchmark", "pi.software_benchmark.main")):
            with self.subTest(command=command), patch(module, return_value=2) as target:
                self.assertEqual(cli.main([command, "--help"]), 2)
                target.assert_called_once_with(["--help"])

    def test_simulation_cleanup_even_when_application_raises(self):
        fixture = Mock()
        fixture.start.return_value = "/dev/pts/test"
        with patch("pi.simulator.ProtocolSimulator", return_value=fixture), patch("pi.app.main", side_effect=ValueError("test failure")) as application:
            with self.assertRaisesRegex(ValueError, "test failure"):
                cli.main(["simulate", "--port", "/dev/forbidden"])
        fixture.close.assert_called_once()
        self.assertEqual(application.call_args.args[0][-6:],
                         ["--port", "/dev/pts/test", "--protocol", "3", "--board-profile", "1"])
        self.assertTrue(application.call_args.kwargs["software_fixture"])

    def test_doctor_without_probe_never_opens_port(self):
        with patch.object(doctor, "ports", return_value=[]), patch.object(doctor, "choose_port", return_value="/dev/ttyUSB0"), patch.object(doctor.os, "access", return_value=True), patch.object(doctor, "open_connection") as connection, contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(doctor.main(["--board-profile", "1"]), 0)
        connection.assert_not_called()
        self.assertIn("rerun with --probe", output.getvalue())

    def test_doctor_reports_missing_port_and_permissions(self):
        for error in (FileNotFoundError("no USB"), PermissionError("dialout")):
            with self.subTest(error=type(error).__name__), patch.object(doctor, "ports", return_value=[]), patch.object(doctor, "choose_port", side_effect=error), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(doctor.main(["--board-profile", "1"]), 1)
                self.assertIn("FAIL:", output.getvalue())
        with patch.object(doctor, "ports", return_value=[]), patch.object(doctor, "choose_port", return_value="/dev/test"), patch.object(doctor.os, "access", return_value=False), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(doctor.main(["--board-profile", "1"]), 1)
            self.assertIn("dialout", output.getvalue())

    def test_doctor_requires_explicit_profile(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
            doctor.main([])
        self.assertEqual(stopped.exception.code, 2)

    def test_software_benchmark_cli_validates_bounds(self):
        for options in (["--samples", "0"], ["--repeats", "0"]):
            with tempfile.TemporaryDirectory() as directory:
                with contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as stopped:
                    software_benchmark.main(["--out", str(Path(directory)/"benchmark.json"), *options])
                self.assertEqual(stopped.exception.code, 2)
                self.assertIn("samples=100..1000000 and repeats=1..30", errors.getvalue())
                self.assertFalse((Path(directory)/"benchmark.json").exists())

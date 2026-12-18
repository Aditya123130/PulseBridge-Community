"""Machine-readable SDK CLI helpers preserve legacy command dispatch."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch
from pi.cli import main


class SDKCLITests(unittest.TestCase):
    def invoke(self, arguments):
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            code = main(arguments)
        return code, output.getvalue(), error.getvalue()

    def test_config_json_preserves_zero_and_override_precedence(self):
        with patch.dict("os.environ", {"PULSEBRIDGE_RATE": "30"}, clear=True):
            code, output, error = self.invoke(["config", "--rate", "0"])
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output)["rate"], 0)
        self.assertEqual(error, "")

    def test_exported_build_switch_does_not_break_commands(self):
        with patch.dict("os.environ", {"PULSEBRIDGE_BUILD_NATIVE": "1", "PULSEBRIDGE_RATE": "30"}, clear=True):
            code, output, error = self.invoke(["config"])
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output)["rate"], 30)

    def test_config_error_is_machine_output_safe(self):
        code, output, error = self.invoke(["config", "--timeout", "nan"])
        self.assertEqual(code, 2)
        self.assertEqual(output, "")
        self.assertIn("timeout", error)

    def test_device_enumeration_never_opens_serial(self):
        with patch("serial.tools.list_ports.comports", return_value=[]), patch("serial.Serial") as serial:
            code, output, error = self.invoke(["devices"])
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output), [])
        serial.assert_not_called()

    def test_legacy_run_dispatch_is_unchanged(self):
        with patch("pi.app.main", return_value=7) as app:
            code = main(["run", "--quiet"])
        self.assertEqual(code, 7)
        app.assert_called_once_with(["--quiet"])

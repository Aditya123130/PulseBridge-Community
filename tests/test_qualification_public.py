"""Public configuration, immutable identity and exact sample accounting."""
import json
from pathlib import Path
import tempfile
import unittest

from pi import ClientConfig, ConfigurationError, Sample, DiagnosticResult
from pi.engine import State
from pi.session import SampleBuffer


def row():
    return dict(index=1, nonce=0x12345678, request_id=2, sequence=3,
                boot_id="53494D33", symbol="TCS", movement_pct=.25,
                source="SYNTHETIC", latency_us=5.0,
                request_started_ns=100, received_ns=102, classified_ns=105,
                decision="STAY", history_n=0)


class PublicQualification(unittest.TestCase):
    def test_conversion_retains_wire_session_and_generation_identity(self):
        sample = Sample.from_row(row(), "physical_usb", generation=7)
        self.assertEqual(sample.nonce, 0x12345678)
        self.assertEqual(sample.generation, 7)
        self.assertEqual(json.loads(json.dumps(sample.__dict__))["sequence"], 3)

    def test_missing_or_invalid_nonce_and_timestamp_order_are_rejected(self):
        missing = row()
        missing.pop("nonce")
        with self.assertRaises(KeyError):
            Sample.from_row(missing, "custom")
        for changes in ({"nonce": True}, {"nonce": -1}, {"nonce": 2**32},
                        {"classified_ns": 101}, {"received_ns": 99},
                        {"latency_us": -1}):
            with self.subTest(changes=changes), self.assertRaises((ValueError, TypeError)):
                Sample.from_row({**row(), **changes}, "custom")

    def test_exact_delivery_overflow_discard_and_generation_accounting(self):
        state = State()
        buffer = SampleBuffer(2, generation=7)
        for seq in (1, 2, 3):
            buffer.publish(state, {**row(), "sequence": seq}, {}, "physical_usb")
        first = buffer.get(.1)
        self.assertEqual((first["sequence"], first["_generation"]), (1, 7))
        metrics = buffer.snapshot(state)
        self.assertEqual((metrics.accepted, metrics.queued, metrics.dropped,
                          metrics.delivered, metrics.discarded), (3, 1, 1, 1, 0))
        buffer.close()
        metrics = buffer.snapshot(state)
        self.assertEqual((metrics.accepted, metrics.queued, metrics.dropped,
                          metrics.delivered, metrics.discarded), (3, 0, 1, 1, 1))
        self.assertIsNone(buffer.get(.1))
        self.assertEqual(metrics.accepted, metrics.queued + metrics.dropped +
                         metrics.delivered + metrics.discarded)

    def test_configuration_sources_cover_every_field_without_side_effects(self):
        settings = dict(backend="simulator", port="/dev/test", profile="demo",
                        board_profile=4, timeout=1.25, rate=0,
                        warmup_rate=12, threshold=3, boot_wait=0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(settings))
            parsed = ClientConfig.from_sources(path, environ={})
            for key, expected in settings.items():
                self.assertEqual(getattr(parsed, key), expected)
            env = {"PULSEBRIDGE_" + key.upper(): value if isinstance(value, str)
                   else json.dumps(value) for key, value in settings.items()}
            self.assertEqual(ClientConfig.from_sources(environ=env), parsed)
            self.assertEqual(ClientConfig.from_sources(path, environ=env,
                             overrides={"rate": 9}).rate, 9)
            path.write_text(" " * 65537)
            with self.assertRaises(ConfigurationError):
                ClientConfig.from_sources(path, environ={})

    def test_invalid_source_shapes_are_structured_configuration_errors(self):
        for changes in ({"overrides": []}, {"overrides": {1: "bad"}},
                        {"environ": {"PULSEBRIDGE_UNKNOWN": "x"}},
                        {"environ": {1: "bad"}}, {"environ": []},
                        {"config_file": 3}):
            with self.subTest(changes=changes), self.assertRaises(ConfigurationError):
                ClientConfig.from_sources(**changes)
        with self.assertRaises(ConfigurationError):
            ClientConfig.from_sources(environ={"PULSEBRIDGE_RATE": "oops"})

    def test_build_time_switch_is_not_client_configuration(self):
        # Regression: an exported PULSEBRIDGE_BUILD_NATIVE (the documented source-build
        # switch) made every command fail with invalid_configuration.
        for value in ("1", "0", "yes"):
            with self.subTest(value=value):
                self.assertEqual(ClientConfig.from_sources(environ={"PULSEBRIDGE_BUILD_NATIVE": value}),
                                 ClientConfig.from_sources(environ={}))
        with self.assertRaises(ConfigurationError):
            ClientConfig.from_sources(environ={"PULSEBRIDGE_BUILD_NATIVE": "1", "PULSEBRIDGE_UNKNOWN": "x"})

    def test_diagnostic_float_and_invalid_model_metadata_are_validated(self):
        result = DiagnosticResult(True, {"duration": 1.25, "empty": [], "none": None})
        self.assertEqual(result.details["duration"], 1.25)
        self.assertEqual(result.details["empty"], ())
        with self.assertRaises(TypeError):
            DiagnosticResult(True, [])


class PublicCLIQualification(unittest.TestCase):
    def test_discovery_failure_keeps_stdout_machine_readable_and_returns_failure(self):
        import contextlib
        import io
        from unittest.mock import patch
        from pi.cli import main
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("serial.tools.list_ports.comports", side_effect=PermissionError("enumeration denied")):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                self.assertEqual(main(["devices"]), 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("enumeration denied", stderr.getvalue())

    def test_module_entrypoint_version_exits_without_starting_devices(self):
        import contextlib
        import io
        import runpy
        import sys
        from unittest.mock import patch
        output = io.StringIO()
        with patch.dict(sys.modules):
            sys.modules.pop("pi.cli", None)
            with patch("sys.argv", ["pulsebridge", "--version"]), contextlib.redirect_stdout(output):
                with self.assertRaises(SystemExit) as caught:
                    runpy.run_module("pi.cli", run_name="__main__")
        self.assertEqual(caught.exception.code, 0)
        self.assertEqual(output.getvalue().strip(), "PulseBridge Community 8.5.0.dev1")

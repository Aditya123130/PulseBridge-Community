"""Public SDK values detach runtime state and preserve source identity."""
import dataclasses
import unittest

from pi.sdk_models import (
    Sample, DeviceInfo, SessionStatus, Metrics, DiagnosticResult,
)


def row():
    return dict(nonce=1, index=4, request_id=8, sequence=9, boot_id="53494D33",
                symbol="DEMO", movement_pct=-1.25, source="SYNTHETIC",
                latency_us=12.5, request_started_ns=100,
                received_ns=110, classified_ns=120)


class SDKModelTests(unittest.TestCase):
    def test_sample_detaches_and_preserves_both_provenances(self):
        original = row()
        sample = Sample.from_row(original, "physical_usb")
        original["movement_pct"] = 99
        self.assertEqual(sample.movement_pct, -1.25)
        self.assertEqual(sample.source, "SYNTHETIC")
        self.assertEqual(sample.source_kind, "physical_usb")
        self.assertEqual(sample.request_id, 8)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            sample.sequence = 10

    def test_sample_requires_identity_and_rejects_bad_values(self):
        for field, invalid in (("index", True), ("request_id", -1),
                               ("latency_us", float("nan")),
                               ("movement_pct", float("inf")),
                               ("symbol", []), ("received_ns", "110")):
            with self.subTest(field=field):
                data = row()
                data[field] = invalid
                with self.assertRaises((TypeError, ValueError)):
                    Sample.from_row(data, "software_fixture")
        data = row()
        del data["boot_id"]
        with self.assertRaises(KeyError):
            Sample.from_row(data, "software_fixture")

    def test_sample_rejects_unknown_source_kind(self):
        with self.assertRaises(ValueError):
            Sample.from_row(row(), "automatic")

    def test_diagnostics_are_deeply_detached_and_immutable(self):
        details = {"device": {"flags": [1, {"state": "ready"}]}}
        diagnostic = DiagnosticResult(True, details)
        details["device"]["flags"][1]["state"] = "changed"
        self.assertEqual(diagnostic.details["device"]["flags"][1]["state"], "ready")
        with self.assertRaises(TypeError):
            diagnostic.details["new"] = 1
        with self.assertRaises(TypeError):
            diagnostic.details["device"]["flags"][1]["state"] = "changed"
        self.assertIsInstance(diagnostic.details["device"]["flags"], tuple)

    def test_diagnostics_reject_unsupported_and_cyclic_values(self):
        for value in (object(), {1: "key"}, {"value": float("nan")}):
            with self.subTest(value=value):
                with self.assertRaises((TypeError, ValueError)):
                    DiagnosticResult(False, {"bad": value})
        cyclic = []
        cyclic.append(cyclic)
        with self.assertRaises(ValueError):
            DiagnosticResult(False, {"cycle": cyclic})

    def test_status_detaches_cleanup_errors(self):
        errors = ["output close failed"]
        status = SessionStatus("closed", 2, False, "receiver failed", errors)
        errors.append("new")
        self.assertEqual(status.cleanup_errors, ("output close failed",))
        self.assertEqual(status.fatal_error, "receiver failed")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            status.state = "open"

    def test_device_and_metrics_are_frozen(self):
        device = DeviceInfo("/dev/ttyUSB0", "USB", "usb:1")
        self.assertEqual(device.source_kind, "physical_usb")
        metrics = Metrics(accepted=10, queued=2, dropped=3, requests=12,
                          errors=1, reconnects=0)
        self.assertEqual(metrics.dropped, 3)
        for value, field, replacement in ((device, "port", "other"),
                                           (metrics, "queued", 0)):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(value, field, replacement)


    def test_metadata_models_cannot_retain_mutable_or_invalid_scalars(self):
        cases = (
            lambda: DeviceInfo([]),
            lambda: DeviceInfo("port", source_kind="unknown"),
            lambda: SessionStatus([], 1, False),
            lambda: SessionStatus("closed", True, False),
            lambda: SessionStatus("closed", 1, False, fatal_error=[]),
            lambda: SessionStatus("closed", 1, False, cleanup_errors=[[]]),
            lambda: Metrics(True, 0, 0, 0, 0, 0),
            lambda: Metrics(0, -1, 0, 0, 0, 0),
            lambda: DiagnosticResult([], {}),
        )
        for create in cases:
            with self.assertRaises((TypeError, ValueError)):
                create()

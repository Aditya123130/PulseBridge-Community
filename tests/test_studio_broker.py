"""Actual SDK controls behind bounded scoped browser ownership."""

from pathlib import Path
import tempfile, unittest
from unittest.mock import patch
from pi import Client, ClientConfig
from pi.studio_broker import StudioBroker
from pi.studio_models import StudioError
from replay_fixtures import capture


class StudioBrokerTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        capture(self.root / "golden.jsonl", (1, 2, 3))
        capture(self.root / "incomplete.jsonl", (1,), complete=False)
        (self.root / "corrupt.jsonl").write_text("not a capture\n")
        self.client = Client(ClientConfig(backend="simulator", boot_wait=0))
        self.client.open()
        self.addCleanup(self.client.close)
        self.now = 10.0
        self.broker = StudioBroker(self.client, self.root, clock=lambda: self.now)
        self.addCleanup(self.broker.shutdown)
        self.session = self.broker.open_session()["session_token"]
        self.request = 0
        self.capture_id = next(
            i["id"]
            for i in self.broker.status(self.session)["captures"]
            if i["name"] == "golden.jsonl"
        )

    def act(self, action, args=None, session=None, request_id=None):
        self.request += 1
        session = session or self.session
        if args is None:
            experiment = self.broker.status(session)["experiment"]
            args = {"experiment_id": experiment["id"]} if experiment else {}
        return self.broker.act(session, request_id or str(self.request), action, args)

    def prepare(self, campaign=None):
        return self.act("prepare", dict(capture_id=self.capture_id, campaign=campaign))

    def test_real_acquisition_and_strict_capture_status(self):
        status = self.broker.status(self.session)
        self.assertEqual(status["acquisition"]["source_kind"], "software_fixture")
        self.assertNotIn(self.session, str(status))
        self.act("inspect", {"capture_id": self.capture_id})
        info = self.broker.status(self.session)["capture_inspection"]
        self.assertEqual(info["state"], "complete_verified")
        self.assertEqual(info["summary"]["records"], 3)
        for name, expected in [
            ("incomplete.jsonl", "incomplete"),
            ("corrupt.jsonl", "invalid"),
        ]:
            key = next(i["id"] for i in status["captures"] if i["name"] == name)
            self.act("inspect", {"capture_id": key})
            self.assertEqual(
                self.broker.status(self.session)["capture_inspection"]["state"],
                expected,
            )

    def test_actual_step_read_completion_and_close_cleanup(self):
        self.prepare()
        for _ in range(3):
            self.act("step")
            self.act("read")
        self.act("step")
        self.act("read")  # Real iterator exhaustion, not inferred from record count.
        status = self.broker.status(self.session)
        self.assertTrue(status["experiment"]["status"]["complete"])
        self.assertEqual([o["original_sequence"] for o in status["outputs"]], [1, 2, 3])
        self.act("close")
        self.assertIsNone(self.broker.status(self.session)["experiment"])
        self.prepare()
        self.assertEqual(
            self.broker.status(self.session)["experiment"]["status"]["state"], "ready"
        )

    def test_fault_dispositions_preserve_original_and_derived_evidence(self):
        self.prepare(dict(model="alter", seed="42", movement_delta="250000"))
        self.act("step")
        self.act("read")
        status = self.broker.status(self.session)
        event = status["outputs"][0]
        self.assertTrue(event["derived"])
        self.assertEqual(event["original_payload"]["movement_micro_pct"], -1250000)
        self.assertEqual(event["payload"]["movement_micro_pct"], -1000000)
        self.assertEqual(status["experiment"]["status"]["source_altered"], 1)
        self.assertIn(
            "intentional_fault",
            [f["rule_id"] for f in status["diagnostics"]["findings"]],
        )

    def test_idempotent_read_never_drains_twice(self):
        self.prepare()
        self.act("step")
        self.act("step")
        owner = self.broker.status(self.session)["experiment"]["id"]
        args = {"experiment_id": owner}
        first = self.act("read", args, request_id="same")
        second = self.act("read", args, request_id="same")
        self.assertEqual(first, second)
        self.assertEqual(
            self.broker.status(self.session)["experiment"]["status"]["delivered"], 2
        )
        with self.assertRaises(StudioError):
            self.act("step", args, request_id="same")

    def test_stale_owner_control_cannot_touch_replacement(self):
        self.prepare()
        old = self.broker.status(self.session)["experiment"]["id"]
        self.act("close")
        self.prepare()
        with self.assertRaises(StudioError):
            self.act("start", {"experiment_id": old})
        self.assertEqual(
            self.broker.status(self.session)["experiment"]["status"]["state"], "ready"
        )

    def test_browser_ownership_isolation_and_limits(self):
        self.prepare()
        other = self.broker.open_session()["session_token"]
        self.assertIsNone(self.broker.status(other)["experiment"])
        with self.assertRaises(StudioError):
            self.act(
                "read",
                {"experiment_id": self.broker.status(self.session)["experiment"]["id"]},
                session=other,
            )
        for _ in range(2):
            self.broker.open_session()
        with self.assertRaises(StudioError):
            self.broker.open_session()

    def test_invalid_config_paths_transitions_and_unknown_fields(self):
        for campaign in (
            {"model": "delay"},
            {"max_outputs": 50001},
            {"seed": True},
            {"movement_delta": "3", "model": "none"},
            {"script": "x"},
        ):
            with self.subTest(campaign=campaign), self.assertRaises(StudioError):
                self.prepare(campaign)
        with self.assertRaises(StudioError):
            self.act("inspect", {"capture_id": "../secret"})
        with self.assertRaises(StudioError):
            self.act("shell", {})
        with self.assertRaises(StudioError):
            self.act("prepare", {"capture_id": self.capture_id, "extra": 1})
        self.prepare()
        with self.assertRaises(StudioError):
            self.prepare()
        with self.assertRaises(StudioError):
            self.act(
                "advance",
                {
                    "experiment_id": self.broker.status(self.session)["experiment"][
                        "id"
                    ],
                    "logical_ns": "-1",
                },
            )

    def test_expired_and_closed_sessions_never_resurrect(self):
        self.prepare()
        self.now += 121
        self.broker.sweep()
        with self.assertRaises(StudioError):
            self.broker.status(self.session)
        self.broker.shutdown()
        with self.assertRaises(StudioError):
            self.broker.open_session()
        self.assertEqual(self.client.observability().lifecycle, "open")

    def test_version_and_installed_engines_come_from_the_process(self):
        from pi.version import __version__
        from pi.capture_selection import capture_engines
        from pi.dataplane_selection import data_planes
        status = self.broker.status(self.session)
        self.assertEqual(status["software"], {"version": __version__, "development": ".dev" in __version__})
        self.assertEqual(status["engines"], {"scope": "installed_in_server_process",
                                             "data_plane": data_planes(), "capture": capture_engines()})
        with patch("pi.capture_selection.capture_engines", side_effect=OSError("probe failed")):
            self.assertIsNone(self.broker.status(self.session)["engines"])

    def test_findings_page_and_unknown_values_are_not_invented(self):
        status = self.broker.status(self.session, offset=100)
        self.assertEqual(status["diagnostics"]["findings"], [])
        self.assertFalse(status["capabilities"]["capture_creation"])
        with self.assertRaises(StudioError):
            self.broker.status(self.session, offset=True)

    def test_tighter_campaign_source_budget_is_never_raised(self):
        with self.assertRaises(StudioError):
            self.prepare(dict(model="omit", max_source_records=1))
        self.assertIsNotNone(self.broker.status(self.session)["experiment"])

    def test_constructor_failure_retains_then_releases_private_copy(self):
        with patch(
            "pi.studio_broker.ReplaySession",
            side_effect=RuntimeError("constructor injected"),
        ):
            with self.assertRaises(StudioError):
                self.prepare()
        self.broker.shutdown()
        self.assertFalse(self.broker.shutdown()["incomplete"])
        self.assertEqual(len(self.broker.catalog._owners), 0)

    def test_clock_callback_never_executes_under_broker_mutex(self):
        def clock():
            acquired = self.broker._lock.acquire(blocking=False)
            self.assertTrue(acquired)
            if acquired:
                self.broker._lock.release()
            return self.now

        self.broker._clock = clock
        self.broker.status(self.session)
        self.broker.sweep()

    def test_evicted_request_id_cannot_be_reexecuted(self):
        self.prepare()
        self.act("step")
        owner = self.broker.status(self.session)["experiment"]["id"]
        self.act("read", {"experiment_id": owner}, request_id="evicted")
        for index in range(17):
            self.act("pause", {"experiment_id": owner}, request_id=f"fill-{index}")
        with self.assertRaises(StudioError):
            self.act("read", {"experiment_id": owner}, request_id="evicted")

    def test_repeated_constructor_failure_does_not_exhaust_copy_slots(self):
        with patch(
            "pi.studio_broker.ReplaySession", side_effect=RuntimeError("injected")
        ):
            for _ in range(6):
                with self.assertRaises(StudioError):
                    self.prepare()
                self.assertEqual(len(self.broker.catalog._owners), 0)

    def test_command_budget_still_permits_cleanup(self):
        self.prepare()
        owner = self.broker.status(self.session)["experiment"]["id"]
        for index in range(255):
            self.act("pause", {"experiment_id": owner}, request_id=f"quota-{index}")
        self.act("cancel", {"experiment_id": owner})
        self.act("close", {"experiment_id": owner})
        self.act("logout", {})
        with self.assertRaises(StudioError):
            self.broker.status(self.session)

    def test_sweep_failure_does_not_skip_session_retirement_or_shutdown_report(self):
        with patch.object(
            self.broker.catalog,
            "sweep",
            side_effect=StudioError("capture_cleanup_pending", 503),
        ):
            report = self.broker.shutdown(timeout=0)
        self.assertTrue(report["incomplete"])
        self.assertEqual(report["pending_sessions"], 0)
        self.assertFalse(self.broker.shutdown()["incomplete"])


if __name__ == "__main__":
    unittest.main()

"""Independent comparison oracles: literal populations, real SDK execution.

Expected counts are hand calculated here, never obtained from comparison helpers.
A missing new module is feature absence, not a semantic mutation detection.
"""
import importlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

from pi import FaultCampaign
from replay_fixtures import capture


class ComparisonReferenceTests(unittest.TestCase):
    def setUp(self):
        for module in ("pi.research_models", "pi.experiment", "pi.comparison"):
            self.assertIsNotNone(
                importlib.util.find_spec(module), "Phase7 feature missing: " + module
            )
        self.comparison = importlib.import_module("pi.comparison")
        self.experiment = importlib.import_module("pi.experiment")
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = capture(Path(self.folder.name) / "three-records", (42, 42, 100))

    def run_experiment(self, model="none", **kwargs):
        return self.experiment.execute_experiment(
            self.path, campaign=FaultCampaign(model=model, seed=7, **kwargs)
        )

    def test_complete_omission_uses_original_source_denominator(self):
        baseline = self.run_experiment()
        omitted = self.run_experiment("omit")
        report = self.comparison.compare_results(baseline, omitted)
        self.assertEqual(
            report["source_counts"]["omitted"], {"left": 0, "right": 3, "delta": 3}
        )
        self.assertEqual(
            report["output_counts"]["delivered"], {"left": 3, "right": 0, "delta": -3}
        )
        self.assertEqual(
            report["source_omission"],
            {
                "left": {"numerator": 0, "denominator": 3},
                "right": {"numerator": 3, "denominator": 3},
            },
        )
        self.assertEqual(
            report["relative_delivered"], {"numerator": -3, "denominator": 3}
        )
        self.assertFalse(report["configuration_equal"])
        self.assertFalse(report["output_equivalent"])

    def test_duplicate_outputs_do_not_equal_duplicated_source_population(self):
        baseline = self.run_experiment()
        duplicated = self.run_experiment("duplicate", extra_copies=2)
        report = self.comparison.compare_results(baseline, duplicated)
        # Three distinct inputs each produce two additional outputs: 3 + 6 = 9.
        self.assertEqual(
            report["source_counts"]["duplicated"], {"left": 0, "right": 3, "delta": 3}
        )
        self.assertEqual(
            report["output_counts"]["duplicates"], {"left": 0, "right": 6, "delta": 6}
        )
        self.assertEqual(
            report["output_counts"]["delivered"], {"left": 3, "right": 9, "delta": 6}
        )
        self.assertEqual(
            report["duplicate_amplification"]["right"],
            {"numerator": 6, "denominator": 3},
        )
        self.assertEqual(
            report["relative_delivered"], {"numerator": 6, "denominator": 3}
        )

    def test_alteration_changes_value_fingerprint_without_changing_delivery_count(self):
        baseline = self.run_experiment()
        altered = self.run_experiment("alter", movement_delta=250000)
        report = self.comparison.compare_results(baseline, altered)
        self.assertEqual(
            report["source_counts"]["altered"], {"left": 0, "right": 3, "delta": 3}
        )
        self.assertEqual(
            report["output_counts"]["delivered"], {"left": 3, "right": 3, "delta": 0}
        )
        self.assertEqual(
            report["source_counts"]["omitted"], {"left": 0, "right": 0, "delta": 0}
        )
        self.assertFalse(report["logical_equal"])
        self.assertFalse(report["output_equivalent"])

    def test_equivalent_independent_runs_exclude_execution_and_campaign_uuids(self):
        first = self.run_experiment()
        second = self.run_experiment()
        self.assertNotEqual(first.result_id, second.result_id)
        self.assertNotEqual(first.experiment_id, second.experiment_id)
        self.assertNotEqual(
            first.to_dict()["configuration"]["parameters"]["campaign_id"],
            second.to_dict()["configuration"]["parameters"]["campaign_id"],
        )
        report = self.comparison.compare_results(first, second)
        self.assertEqual(report["classification"], "controlled")
        self.assertEqual(report["reasons"], [])
        self.assertTrue(report["configuration_equal"])
        self.assertTrue(report["logical_equal"])
        self.assertTrue(report["output_equivalent"])
        self.assertEqual(
            report["relative_delivered"], {"numerator": 0, "denominator": 3}
        )
        self.assertEqual(report, self.comparison.compare_results(first, second))

    def test_identical_result_is_controlled_and_deterministic(self):
        first = self.run_experiment()
        report = self.comparison.compare_results(first, first)
        self.assertEqual(report["classification"], "controlled")
        self.assertEqual(report["reasons"], [])
        self.assertTrue(report["logical_equal"])
        self.assertTrue(report["output_equivalent"])
        self.assertEqual(report["left_result_id"], first.result_id)
        self.assertEqual(report["right_result_id"], first.result_id)
        self.assertEqual(report, self.comparison.compare_results(first, first))

    def test_empty_actual_experiments_do_not_invent_denominators(self):
        self.path = capture(Path(self.folder.name) / "empty", ())
        first = self.run_experiment()
        second = self.run_experiment()
        report = self.comparison.compare_results(first, second)
        self.assertEqual(
            report["source_counts"]["eligible"], {"left": 0, "right": 0, "delta": 0}
        )
        self.assertEqual(
            report["output_counts"]["delivered"], {"left": 0, "right": 0, "delta": 0}
        )
        self.assertEqual(report["source_omission"], {"left": None, "right": None})
        self.assertEqual(report["duplicate_amplification"], {"left": None, "right": None})
        self.assertIsNone(report["relative_delivered"])
        self.assertTrue(report["output_equivalent"])




class LiteralResultComparisonReferenceTests(unittest.TestCase):
    def setUp(self):
        for module in ("pi.research_models", "pi.comparison"):
            self.assertIsNotNone(
                importlib.util.find_spec(module), "Phase7 feature missing: " + module
            )
        self.models = importlib.import_module("pi.research_models")
        self.compare = importlib.import_module("pi.comparison").compare_results

    def load(self, data):
        from research_reference_fixtures import seal_result
        return self.models.ExperimentResult.from_dict(seal_result(data))

    def data(self):
        from research_reference_fixtures import three_record_result
        return three_record_result()

    def test_literal_omission_matches_three_originals_and_zero_outputs(self):
        left = self.data()
        right = self.data()
        right["configuration"]["parameters"]["model"] = "omit"
        right["source_counts"].update(unmodified=0, omitted=3)
        right["output_counts"].update(eligible=0, admitted=0, delivered=0)
        right["output"].update(observed=0, sha256="3" * 64)
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["source_omission"]["left"], {"numerator": 0, "denominator": 3})
        self.assertEqual(report["source_omission"]["right"], {"numerator": 3, "denominator": 3})
        self.assertEqual(report["relative_delivered"], {"numerator": -3, "denominator": 3})
        self.assertEqual(report["source_counts"]["eligible"], {"left": 3, "right": 3, "delta": 0})
        self.assertEqual(report["output_counts"]["eligible"], {"left": 3, "right": 0, "delta": -3})

    def test_literal_generated_duplicates_have_distinct_denominator_and_population(self):
        left = self.data()
        right = self.data()
        right["configuration"]["parameters"].update(model="duplicate", extra_copies=2)
        right["source_counts"].update(unmodified=0, duplicated=3)
        right["output_counts"].update(eligible=9, admitted=9, delivered=9, duplicates=6)
        right["output"].update(observed=9, sha256="3" * 64)
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["source_counts"]["duplicated"]["right"], 3)
        self.assertEqual(report["output_counts"]["duplicates"]["right"], 6)
        self.assertEqual(report["duplicate_amplification"]["right"], {"numerator": 6, "denominator": 3})
        self.assertEqual(report["relative_delivered"], {"numerator": 6, "denominator": 3})

    def test_literal_alteration_preserves_count_and_changes_logical_fingerprint(self):
        left = self.data()
        right = self.data()
        right["configuration"]["parameters"].update(model="alter", movement_delta=250000)
        right["source_counts"].update(unmodified=0, altered=3)
        right["output"]["sha256"] = "3" * 64
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["source_counts"]["altered"], {"left": 0, "right": 3, "delta": 3})
        self.assertEqual(report["output_counts"]["delivered"], {"left": 3, "right": 3, "delta": 0})
        self.assertFalse(report["logical_equal"])
        self.assertFalse(report["output_equivalent"])

    def test_large_valid_counters_retain_exact_integer_delta(self):
        left = self.data()
        right = self.data()
        for data, count in ((left, 18446744073709551617), (right, 18446744073709551619)):
            data["source"]["records"] = count
            data["source_counts"].update(eligible=count, unmodified=count)
            data["output_counts"].update(eligible=count, admitted=count, delivered=count)
            data["output"]["observed"] = count
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(
            report["output_counts"]["delivered"],
            {"left": 18446744073709551617, "right": 18446744073709551619, "delta": 2},
        )
        self.assertEqual(
            report["relative_delivered"],
            {"numerator": 2, "denominator": 18446744073709551617},
        )

    def test_unknown_metrics_remain_null_with_no_fabricated_delta(self):
        left = self.data()
        right = self.data()
        right["source"]["records"] = None
        right["source_counts"] = dict.fromkeys(
            ("eligible", "unvisited", "unmodified", "omitted", "altered", "duplicated")
        )
        right["output_counts"] = dict.fromkeys(
            ("eligible", "not_executed", "admitted", "delivered", "discarded", "pending", "duplicates")
        )
        right["execution"].update(state="cancelled", complete=False, exhausted=False)
        right["output"].update(observed=0, complete=False, sha256=None)
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["source_counts"]["eligible"], {"left": 3, "right": None, "delta": None})
        self.assertEqual(report["output_counts"]["delivered"], {"left": 3, "right": None, "delta": None})
        self.assertIsNone(report["source_omission"]["right"])
        self.assertIsNone(report["duplicate_amplification"]["right"])
        self.assertIsNone(report["relative_delivered"])
        self.assertIsNone(report["output_equivalent"])
        self.assertEqual(report["classification"], "descriptive")

    def test_source_identity_mismatch_cannot_be_a_controlled_experiment(self):
        left = self.data()
        right = self.data()
        right["source"].update(
            sha256="4" * 64, capture_id="11111111-1111-4111-8111-000000000011",
            workload_id="unrelated-workload",
        )
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["classification"], "descriptive")
        self.assertTrue(report["reasons"])

    def test_clock_domain_mismatch_is_explicitly_non_equivalent(self):
        left = self.data()
        right = self.data()
        right["source"]["clock_domain"] = "host_monotonic"
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["classification"], "descriptive")
        self.assertTrue(report["reasons"])

    def test_simulated_and_live_provenance_never_becomes_controlled(self):
        left = self.data()
        right = self.data()
        left["source"]["device_provenance"] = "simulated"
        right["source"]["device_provenance"] = "live"
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["classification"], "descriptive")
        self.assertTrue(report["reasons"])

    def test_different_configuration_is_descriptive_even_when_output_hash_matches(self):
        left = self.data()
        right = self.data()
        right["configuration"]["parameters"]["seed"] = 18
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["classification"], "descriptive")
        self.assertFalse(report["configuration_equal"])
        self.assertTrue(report["output_equivalent"])
        self.assertFalse(report["logical_equal"])
        self.assertTrue(report["reasons"])

    def test_cancelled_experiment_is_not_controlled_or_output_equivalent(self):
        left = self.data()
        right = self.data()
        right["source_counts"].update(unvisited=2, unmodified=1)
        right["output_counts"].update(not_executed=2, admitted=1, delivered=1)
        right["execution"].update(state="cancelled", complete=False, exhausted=False)
        right["output"].update(observed=1, complete=False)
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["classification"], "descriptive")
        self.assertIsNone(report["output_equivalent"])
        self.assertEqual(report["output_counts"]["delivered"], {"left": 3, "right": 1, "delta": -2})
        self.assertTrue(report["reasons"])

    def test_incomplete_undelivered_population_retains_pending_and_discarded(self):
        left = self.data()
        right = self.data()
        right["output_counts"].update(delivered=1, discarded=1, pending=1)
        right["execution"].update(state="exhausted", complete=False, cleanup_complete=False)
        right["output"].update(observed=1, complete=False)
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["classification"], "descriptive")
        self.assertEqual(report["output_counts"]["pending"], {"left": 0, "right": 1, "delta": 1})
        self.assertEqual(report["output_counts"]["discarded"], {"left": 0, "right": 1, "delta": 1})
        self.assertIsNone(report["output_equivalent"])

    def test_unsupported_schema_rejects_before_comparison(self):
        data = self.data()
        data["schema_version"] = 2
        with self.assertRaises(self.models.ResearchError):
            self.models.ExperimentResult.from_dict(data)

    def test_equivalent_literal_execution_ids_do_not_change_meaning(self):
        left = self.data()
        right = self.data()
        right.update(
            result_id="11111111-1111-4111-8111-000000000004",
            experiment_id="11111111-1111-4111-8111-000000000005",
        )
        right["configuration"]["parameters"]["campaign_id"] = "11111111-1111-4111-8111-000000000006"
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["classification"], "controlled")
        self.assertTrue(report["configuration_equal"])
        self.assertTrue(report["logical_equal"])
        self.assertTrue(report["output_equivalent"])

    def test_different_measurement_units_are_unavailable_not_a_numeric_delta(self):
        left = self.data()
        right = self.data()
        left["measurements"] = {
            "processing": {
                "value": 7, "unit": "ns", "population": "three-records",
                "clock_domain": "host_monotonic", "samples": 3,
            }
        }
        right["measurements"] = {
            "processing": {
                "value": 7, "unit": "ms", "population": "three-records",
                "clock_domain": "host_monotonic", "samples": 3,
            }
        }
        report = self.compare(self.load(left), self.load(right))
        self.assertIn("processing", report["measurements"])
        self.assertIsNone(report["measurements"]["processing"]["delta"])



    def test_each_workload_identity_dimension_prevents_false_controlled_comparison(self):
        # Each single changed field must independently make controlled A/B invalid.
        cases = (
            ("sha256", "4" * 64),
            ("capture_id", "11111111-1111-4111-8111-000000000011"),
            ("session_id", "another-acquisition-session"),
            ("generation", 2),
            ("workload_id", "another-workload"),
            ("configuration_digest", "5" * 64),
        )
        for field, value in cases:
            with self.subTest(field=field):
                left = self.data()
                right = self.data()
                right["source"][field] = value
                report = self.compare(self.load(left), self.load(right))
                self.assertEqual(report["classification"], "descriptive")
                self.assertTrue(report["reasons"])

    def test_unknown_configuration_is_explicitly_descriptive(self):
        left = self.data()
        right = self.data()
        right["configuration"] = None
        report = self.compare(self.load(left), self.load(right))
        self.assertEqual(report["classification"], "descriptive")
        self.assertFalse(report["configuration_equal"])
        self.assertTrue(report["reasons"])

class CaptureComparisonReferenceTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(
            importlib.util.find_spec("pi.comparison"), "Phase7 feature missing: pi.comparison"
        )
        self.comparison = importlib.import_module("pi.comparison")
        self.models = importlib.import_module("pi.research_models")
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.left = capture(Path(self.folder.name) / "left", (42, 42, 100))

    def test_identical_strict_capture_has_three_equal_records(self):
        report = self.comparison.compare_captures(self.left, self.left)
        self.assertEqual(report["classification"], "controlled")
        self.assertEqual(report["equal_payloads"], 3)
        self.assertEqual(report["different_payloads"], 0)
        self.assertEqual(report["left_only"], 0)
        self.assertEqual(report["right_only"], 0)
        self.assertEqual(report["logical_time_differences"], 0)

    def test_one_payload_mutation_is_explicit_descriptive_difference(self):
        def change(bodies):
            bodies[2]["payload"]["movement_micro_pct"] = -1000000
        right = capture(Path(self.folder.name) / "changed", (42, 42, 100), bad=change)
        with self.assertRaises(self.models.ResearchError):
            self.comparison.compare_captures(self.left, right)
        report = self.comparison.compare_captures(self.left, right, descriptive=True)
        self.assertEqual(report["classification"], "descriptive")
        self.assertTrue(report["reasons"])
        self.assertEqual(report["equal_payloads"], 2)
        self.assertEqual(report["different_payloads"], 1)
        self.assertEqual(report["left_only"], 0)
        self.assertEqual(report["right_only"], 0)
        self.assertEqual(report["logical_time_differences"], 0)

    def test_missing_suffix_is_one_left_only_record_not_equal_population(self):
        right = capture(Path(self.folder.name) / "shorter", (42, 42))
        report = self.comparison.compare_captures(self.left, right, descriptive=True)
        self.assertEqual(report["classification"], "descriptive")
        self.assertEqual(report["left_records"], 3)
        self.assertEqual(report["right_records"], 2)
        self.assertEqual(report["equal_payloads"], 2)
        self.assertEqual(report["different_payloads"], 0)
        self.assertEqual(report["left_only"], 1)
        self.assertEqual(report["right_only"], 0)

    def test_empty_strict_capture_keeps_all_unmatched_records_visible(self):
        right = capture(Path(self.folder.name) / "empty", ())
        report = self.comparison.compare_captures(self.left, right, descriptive=True)
        self.assertEqual(report["left_records"], 3)
        self.assertEqual(report["right_records"], 0)
        self.assertEqual(report["equal_payloads"], 0)
        self.assertEqual(report["different_payloads"], 0)
        self.assertEqual(report["left_only"], 3)
        self.assertEqual(report["right_only"], 0)
        empty = self.comparison.compare_captures(right, right)
        self.assertEqual(empty["equal_payloads"], 0)
        self.assertEqual(empty["different_payloads"], 0)
        self.assertEqual(empty["left_only"], 0)
        self.assertEqual(empty["right_only"], 0)

    def test_logical_time_difference_is_separate_from_payload_equality(self):
        right = capture(Path(self.folder.name) / "later", (42, 43, 100))
        report = self.comparison.compare_captures(self.left, right, descriptive=True)
        self.assertEqual(report["equal_payloads"], 3)
        self.assertEqual(report["different_payloads"], 0)
        self.assertEqual(report["logical_time_differences"], 1)
        self.assertEqual(report["left_only"], 0)
        self.assertEqual(report["right_only"], 0)

    def test_incomplete_and_corrupt_sources_are_rejected_before_comparison(self):
        incomplete = capture(Path(self.folder.name) / "incomplete", complete=False)
        corrupt = capture(Path(self.folder.name) / "corrupt")
        content = corrupt.read_bytes()
        corrupt.write_bytes(content.replace(b"event-2", b"event-X", 1))
        for path in (incomplete, corrupt):
            with self.subTest(path=path.name), self.assertRaises((ValueError, self.models.ResearchError)):
                self.comparison.compare_captures(self.left, path, descriptive=True)


if __name__ == "__main__":
    unittest.main()

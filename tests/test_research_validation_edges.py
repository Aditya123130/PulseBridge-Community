"""Independent strict-boundary and ownership regressions for Phase 7 evidence."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from pi import FaultCampaign, FaultSession, ReplayConfig, ReplaySession, ReplaySource
from pi.comparison import compare_captures, compare_results
from pi.diagnostic_models import DiagnosticObservation
from pi.experiment import ResultCollector, execute_experiment, result_from_observation
from pi.research_models import (
    ExperimentResult, ResearchError, canonical_json, configuration_fingerprint,
    parse_json,
)
from replay_fixtures import capture
from research_reference_fixtures import seal_result, three_record_result


class StrictPrimitiveBoundaryTests(unittest.TestCase):
    def test_exact_unsigned128_magnitude_and_negative_delta_roundtrip(self):
        bound = (1 << 128) - 1
        for value in (0, bound, -bound):
            with self.subTest(value=value):
                self.assertEqual(parse_json(canonical_json(value)), value)
        for value in (bound + 1, -bound - 1):
            with self.subTest(value=value), self.assertRaises(ResearchError):
                parse_json(str(value).encode('ascii'))

    def test_encoded_byte_boundary_counts_json_quotes_and_unicode_escapes(self):
        self.assertEqual(len(canonical_json('x' * 65534, max_bytes=65536)), 65536)
        with self.assertRaises(ResearchError):
            canonical_json('x' * 65535, max_bytes=65536)
        self.assertEqual(canonical_json('é', max_bytes=8), b'"\\u00e9"')
        with self.assertRaises(ResearchError):
            canonical_json('é', max_bytes=7)

    def test_eight_mebibyte_json_boundary_is_encoded_bytes(self):
        # 128 strings: 256 quotes + 127 commas + 2 brackets = 385 bytes.
        values = ['x' * 65536] * 127 + ['x' * 65151]
        encoded = canonical_json(values)
        self.assertEqual(len(encoded), 8 * 1024 * 1024)
        self.assertEqual(parse_json(encoded), values)
        with self.assertRaises(ResearchError):
            canonical_json(values[:-1] + ['x' * 65152])
        with self.assertRaises(ResearchError):
            parse_json(encoded + b' ')

    def test_invalid_public_byte_limits_and_input_types_reject_coherently(self):
        for limit in (True, 0, -1, 8 * 1024 * 1024 + 1, 1.0, None):
            with self.subTest(limit=limit):
                with self.assertRaises(ResearchError):
                    canonical_json({}, max_bytes=limit)
                with self.assertRaises(ResearchError):
                    parse_json(b'{}', max_bytes=limit)
        for raw in ('{}', bytearray(b'{}'), None, 1):
            with self.subTest(raw=raw), self.assertRaises(ResearchError):
                parse_json(raw)

    def test_bounded_invalid_type_corpus_never_executes_user_objects(self):
        class Opaque:
            def __str__(self):
                raise AssertionError('untrusted conversion executed')
        for value in (Opaque(), {1: 2}, {'x': Opaque()}, b'abc', {1, 2},
                      [0] * 10001, dict.fromkeys(map(str, range(129))),
                      '\ud800', 'x' * 65537, float('nan'), float('-inf')):
            with self.subTest(type=type(value).__name__), self.assertRaises(ResearchError):
                canonical_json(value)
        for raw in (b'1e9999', b'"\\ud800"', b'0' * 100, b'"unterminated',
                    b'340282366920938463463374607431768211456'):
            with self.subTest(raw=raw), self.assertRaises(ResearchError):
                parse_json(raw)


class ResultValidationEdgeTests(unittest.TestCase):
    def reject_change(self, path, value):
        data = three_record_result()
        target = data
        for name in path[:-1]:
            target = target[name]
        target[path[-1]] = value
        with self.assertRaises(ResearchError):
            ExperimentResult.from_dict(seal_result(data))

    def test_result_field_type_and_identity_rejections(self):
        for path, value in (
            (('kind',), 'future-engine'), (('result_id',), 'not-a-uuid'),
            (('experiment_id',), 'AAAAAAAA-1111-4111-8111-000000000002'),
            (('source', 'sha256'), 'G' * 64),
            (('source', 'generation'), True), (('source', 'records'), -1),
            (('source', 'session_id'), ''), (('source', 'mode'), 'raw-uart'),
            (('source', 'clock_domain'), 'physical_latency'),
            (('source', 'device_provenance'), 'authenticated'),
            (('execution', 'state'), 'invented'), (('execution', 'complete'), 1),
            (('execution', 'primary_error'), '/private/path'),
            (('output', 'sha256'), '0'), (('output', 'observed'), 4),
            (('output', 'complete'), 1), (('sdk_version',), ''),
            (('diagnostics', 'fingerprint'), '0'),
            (('diagnostics', 'findings'), [{}]),
            (('diagnostics', 'accounting'), {'unknown': 0}),
            (('diagnostics', 'findings'), [{}] * 33),
        ):
            with self.subTest(path=path, value=value):
                self.reject_change(path, value)
        for value in (None, [], 'result'):
            with self.assertRaises(ResearchError):
                ExperimentResult.from_dict(value)
        data = three_record_result()
        del data['sdk_version']
        with self.assertRaises(ResearchError):
            ExperimentResult.from_dict(data)

    def test_accounting_errors_cannot_be_resealed_into_valid_evidence(self):
        for path, value in (
            (('source_counts', 'omitted'), 1),
            (('output_counts', 'delivered'), 2),
            (('output_counts', 'eligible'), 4),
            (('output_counts', 'duplicates'), 4),
            (('execution', 'exhausted'), False),
            (('output', 'sha256'), None),
            (('source', 'capture_id'), None),
        ):
            with self.subTest(path=path):
                self.reject_change(path, value)

    def test_duplicate_population_requires_configured_extra_copies(self):
        data = three_record_result()
        data['configuration']['parameters'].update(model='duplicate', extra_copies=2)
        data['source_counts'].update(unmodified=0, duplicated=3)
        # Self-consistent output sums still cannot disguise wrong campaign yield.
        data['output_counts'].update(eligible=6, admitted=6, delivered=6, duplicates=3)
        data['output']['observed'] = 6
        with self.assertRaises(ResearchError):
            ExperimentResult.from_dict(seal_result(data))

    def test_original_and_returned_data_are_detached_and_immutable(self):
        data = three_record_result()
        result = ExperimentResult.from_dict(data)
        data['source_counts']['eligible'] = 999
        copy = result.to_dict()
        copy['configuration']['parameters']['seed'] = 999
        self.assertEqual(result.to_dict()['source_counts']['eligible'], 3)
        self.assertEqual(result.to_dict()['configuration']['parameters']['seed'], 17)
        with self.assertRaises(TypeError):
            result._data['source_counts']['eligible'] = 999

    def test_integrity_fields_are_checked_independently_of_structure(self):
        for field in ('configuration_sha256', 'logical_sha256'):
            data = three_record_result()
            data[field] = '0' * 64
            with self.subTest(field=field), self.assertRaises(ResearchError):
                ExperimentResult.from_dict(data)

    def test_measurement_limits_types_and_samples(self):
        metric = dict(value=1, unit='ns', population='observed',
                      clock_domain='host_monotonic', samples=1)
        for key, value in (('value', True), ('samples', -1), ('unit', ''),
                           ('population', 'x' * 129), ('value', float('inf'))):
            changed = {**metric, key: value}
            with self.subTest(key=key, value=value):
                self.reject_change(('measurements',), {'latency': changed})
        self.reject_change(('measurements',), {str(n): metric for n in range(17)})

    def test_actual_sdk_configuration_allowlist_and_nested_limits(self):
        for engine, params in (
            ('replay', {'max_pending_records': 1, 'reader_limits': {'max_depth': 8}}),
            ('fault', {'model': 'none', 'seed': 4, 'replay_config': {'max_pending_records': 1}}),
            ('diagnostic', {'max_findings': 32}),
            ('acquisition', {'backend': 'simulator', 'boot_wait': 0}),
            ('capture', {}),
        ):
            with self.subTest(engine=engine):
                self.assertEqual(len(configuration_fingerprint(dict(engine=engine, parameters=params))), 64)
                with self.assertRaises(ResearchError):
                    configuration_fingerprint(dict(engine=engine, parameters={**params, 'unknown': 1}))
        for config in (
            dict(engine='future', parameters={}), dict(engine='replay', parameters=[]),
            dict(engine='fault', parameters={'replay_config': []}),
            dict(engine='replay', parameters={'reader_limits': {'max_depth': 0}}),
            dict(engine='acquisition', parameters={'port': '/private/path'}),
        ):
            with self.subTest(config=config), self.assertRaises(ResearchError):
                configuration_fingerprint(config)


class AdditionalComparisonEdges(unittest.TestCase):
    def test_missing_compatible_and_overflowed_measurements_remain_explicit(self):
        left, right = three_record_result(), three_record_result()
        def metric(value):
            return dict(value=value, unit='ns', population='three-records',
                        clock_domain='host_monotonic', samples=3)
        left['measurements'] = {'missing': metric(1), 'elapsed': metric(7), 'huge': metric(-1e308)}
        right['measurements'] = {'elapsed': metric(10), 'huge': metric(1e308)}
        report = compare_results(ExperimentResult.from_dict(seal_result(left)),
                                 ExperimentResult.from_dict(seal_result(right)))
        self.assertEqual(report['measurements']['elapsed']['delta'], 3)
        self.assertIsNone(report['measurements']['missing']['delta'])
        self.assertFalse(report['measurements']['missing']['compatible'])
        self.assertIsNone(report['measurements']['huge']['delta'])

    def test_invalid_comparison_inputs_and_policy_reject_before_opening(self):
        result = ExperimentResult.from_dict(three_record_result())
        for other in (None, result.to_dict(), 'result'):
            with self.assertRaises(ResearchError):
                compare_results(result, other)
        with self.assertRaises(ResearchError):
            compare_captures('does-not-exist', 'does-not-exist', descriptive=1)

    def test_missing_prefix_on_left_has_right_only_population(self):
        with tempfile.TemporaryDirectory() as directory:
            empty = capture(Path(directory) / 'empty', ())
            full = capture(Path(directory) / 'full', (1, 2))
            report = compare_captures(empty, full, descriptive=True)
            self.assertEqual(report['right_only'], 2)
            self.assertEqual(report['left_only'], 0)
            self.assertEqual(report['equal_payloads'], 0)


class ActualSdkOwnershipEdges(unittest.TestCase):
    def test_invalid_timeout_campaign_and_cancellation_are_structured_errors(self):
        for timeout in (True, 0, -1, 301, float('nan'), float('inf'), '20'):
            with self.subTest(timeout=timeout), self.assertRaises(ResearchError):
                execute_experiment('not-opened', timeout=timeout)
        with self.assertRaises(ResearchError):
            execute_experiment('not-opened', cancel_event=object())
        with self.assertRaises(ResearchError):
            ResultCollector(campaign={})
        with self.assertRaises(ResearchError):
            ResultCollector(config={})
        with self.assertRaises(ResearchError):
            ResultCollector().add({})
        with self.assertRaises(ResearchError):
            result_from_observation({})

    def test_collector_finish_rejects_another_run_even_after_valid_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            path = capture(Path(directory) / 'source', (1, 2))
            one, two = ReplaySession(ReplaySource(path)), ReplaySession(ReplaySource(path))
            try:
                for run in (one, two):
                    run.prepare(); run.start()
                collector = ResultCollector()
                collector.add(one.read(2))
                with self.assertRaises(ResearchError):
                    collector.finish(two.status())
            finally:
                for run in (one, two):
                    self.assertEqual(run.close().state, 'closed')

    def test_fault_collector_rejects_wrong_campaign_at_finish(self):
        with tempfile.TemporaryDirectory() as directory:
            path = capture(Path(directory) / 'source', (1,))
            campaign = FaultCampaign(seed=5)
            run = FaultSession(ReplaySource(path), campaign=campaign)
            try:
                run.prepare(); run.start()
                while run.read(2) is not None:
                    pass
                with self.assertRaises(ResearchError):
                    ResultCollector(FaultCampaign(seed=5)).finish(run.status())
                with self.assertRaises(ResearchError):
                    ResultCollector().finish(run.status())
            finally:
                self.assertEqual(run.close().state, 'closed')

    def test_actual_cancellation_preserves_partial_output_and_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = capture(Path(directory) / 'source', range(1, 101))
            run = ReplaySession(ReplaySource(path), config=ReplayConfig(max_pending_records=1))
            collector = ResultCollector(config=ReplayConfig(max_pending_records=1))
            try:
                run.prepare(); run.start()
                collector.add(run.read(2))
                run.cancel()
                status = run.status()
            finally:
                self.assertEqual(run.close().state, 'closed')
            result = collector.finish(status, cleanup_complete=True).to_dict()
            self.assertFalse(result['execution']['complete'])
            self.assertFalse(result['output']['complete'])
            self.assertEqual(result['output']['observed'], 1)
            self.assertTrue(result['execution']['cleanup_complete'])

    def test_diagnostic_logical_clock_never_turns_into_host_staleness(self):
        observation = DiagnosticObservation(
            kind='replay', source_id='literal-logical-source', generation=1,
            timestamp_ns=1, provenance='decoded_replay', clock_domain='logical',
            values={'complete': True, 'state': 'completed'},
        )
        data = result_from_observation(observation).to_dict()
        self.assertEqual(data['source']['clock_domain'], 'logical')
        self.assertNotIn('stale', [finding['rule_id'] for finding in data['diagnostics']['findings']])

    def test_fault_collector_rejects_event_from_another_campaign(self):
        with tempfile.TemporaryDirectory() as directory:
            path = capture(Path(directory) / 'source', (1,))
            campaign = FaultCampaign(seed=5)
            run = FaultSession(ReplaySource(path), campaign=campaign)
            try:
                run.prepare(); run.start()
                event = run.read(2)
                collector = ResultCollector(campaign)
                for altered in (
                    replace(event, campaign_id=FaultCampaign().campaign_id),
                    replace(event, spec_sha256='0' * 64),
                ):
                    with self.assertRaises(ResearchError):
                        collector.add(altered)
                with self.assertRaises(ResearchError):
                    ResultCollector().add(event)
                collector.add(event)
                self.assertIsNone(run.read(2))
                result = collector.finish(run.status(), cleanup_complete=False).to_dict()
                self.assertEqual(result['output']['observed'], 1)
                self.assertTrue(result['output']['complete'])
            finally:
                self.assertEqual(run.close().state, 'closed')



class RunnerFailureOwnershipEdges(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = capture(Path(self.folder.name) / 'source', (1, 2, 3))

    def test_missing_source_is_generic_failure_after_cleanup(self):
        with self.assertRaises(ResearchError) as raised:
            execute_experiment(Path(self.folder.name) / 'missing-private-source')
        self.assertEqual(raised.exception.code, 'experiment_failed')
        self.assertIsNone(raised.exception.owner)
        self.assertNotIn('missing-private-source', str(raised.exception))

    def test_expired_execution_deadline_cleans_actual_run(self):
        with self.assertRaises(ResearchError) as raised:
            execute_experiment(self.path, timeout=1e-8)
        self.assertIn(raised.exception.code, ('experiment_timeout', 'experiment_failed', 'cleanup_pending'))
        if raised.exception.code == 'cleanup_pending':
            self.assertIsNotNone(raised.exception.owner)
            self.assertTrue(raised.exception.owner.close(timeout=2))
        else:
            self.assertIsNone(raised.exception.owner)

    def test_read_timeout_is_retried_and_real_outputs_are_still_consumed(self):
        from unittest.mock import patch
        from pi.replay_models import ReplayTimeout
        original = ReplaySession.read
        first = True
        def delayed(run, timeout=5):
            nonlocal first
            if first:
                first = False
                raise ReplayTimeout('injected finite read wait')
            return original(run, timeout)
        with patch.object(ReplaySession, 'read', delayed):
            result = execute_experiment(self.path).to_dict()
        self.assertEqual(result['output']['observed'], 3)
        self.assertTrue(result['execution']['complete'])
        self.assertTrue(result['execution']['cleanup_complete'])

    def test_interruption_during_read_preserves_cancelled_partial_result(self):
        from unittest.mock import patch
        original = ReplaySession.read
        calls = 0
        def interrupt(run, timeout=5):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise KeyboardInterrupt
            return original(run, timeout)
        with patch.object(ReplaySession, 'read', interrupt):
            result = execute_experiment(self.path).to_dict()
        self.assertEqual(result['output']['observed'], 1)
        self.assertEqual(result['execution']['state'], 'cancelled')
        self.assertFalse(result['execution']['complete'])
        self.assertFalse(result['output']['complete'])
        self.assertTrue(result['execution']['cleanup_complete'])

    def test_late_cancel_event_is_not_reported_as_completed(self):
        import threading
        from unittest.mock import patch
        original = ReplaySession.read
        cancel = threading.Event()
        def stop_after_first(run, timeout=5):
            event = original(run, timeout)
            cancel.set()
            return event
        with patch.object(ReplaySession, 'read', stop_after_first):
            result = execute_experiment(self.path, cancel_event=cancel).to_dict()
        self.assertEqual(result['output']['observed'], 1)
        self.assertFalse(result['execution']['complete'])
        self.assertTrue(result['execution']['cleanup_complete'])

    def test_close_error_retains_actual_owner_for_successful_retry(self):
        from unittest.mock import patch
        from pi.replay_models import ReplayError
        original = ReplaySession.close
        first = True
        def failed_once(run, timeout=5):
            nonlocal first
            if first:
                first = False
                raise ReplayError('injected cleanup failure')
            return original(run, timeout)
        with patch.object(ReplaySession, 'close', failed_once):
            with self.assertRaises(ResearchError) as raised:
                execute_experiment(self.path)
            self.assertEqual(raised.exception.code, 'cleanup_pending')
            self.assertTrue(raised.exception.owner.close(timeout=2))

    def test_unexpected_close_exception_keeps_retryable_actual_owner(self):
        from unittest.mock import patch
        original = ReplaySession.close
        first = True
        actual_runs = []
        def failed_once(run, timeout=5):
            nonlocal first
            if first:
                first = False
                actual_runs.append(run)
                raise RuntimeError('injected dependency cleanup failure')
            return original(run, timeout)
        try:
            with patch.object(ReplaySession, 'close', failed_once):
                with self.assertRaises(ResearchError) as raised:
                    execute_experiment(self.path)
                self.assertEqual(raised.exception.code, 'cleanup_pending')
                self.assertIsNotNone(raised.exception.owner)
                self.assertTrue(raised.exception.owner.close(timeout=2))
        finally:
            # Release the actual SDK owner even if a regression leaks the error.
            for run in actual_runs:
                self.assertEqual(original(run, timeout=2).state, 'closed')

    def test_prepared_source_absence_rejects_without_inventing_provenance(self):
        run = ReplaySession(ReplaySource(self.path))
        try:
            with self.assertRaises(ResearchError) as raised:
                ResultCollector().finish(run.status())
            self.assertEqual(raised.exception.code, 'source_not_validated')
        finally:
            self.assertEqual(run.close().state, 'closed')


if __name__ == '__main__':
    unittest.main()

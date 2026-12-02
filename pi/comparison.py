"""Population-aware descriptive/controlled comparisons, without causal scores."""
import math
from typing import Any
from .research_models import ExperimentResult, ResearchError, SOURCE_COUNTS, OUTPUT_COUNTS


def _delta(left, right):
    return dict(left=left, right=right, delta=None if left is None or right is None else right-left)


def _fraction(numerator, denominator):
    if numerator is None or denominator is None or denominator == 0:
        return None
    return dict(numerator=numerator, denominator=denominator)


def compare_results(left, right):
    if type(left) is not ExperimentResult or type(right) is not ExperimentResult:
        raise ResearchError('invalid_comparison_input')
    a, b = left.to_dict(), right.to_dict()
    reasons = []
    for name in ('sha256', 'capture_id', 'session_id', 'generation', 'workload_id', 'configuration_digest', 'mode', 'protocol_version', 'clock_domain', 'device_provenance'):
        if a['source'][name] != b['source'][name]:
            reasons.append('source_' + name + '_differs')
    if a['source']['sha256'] is None or b['source']['sha256'] is None:
        reasons.append('workload_not_verified')
    configuration_equal = (a['configuration_sha256'] is not None and
                           a['configuration_sha256'] == b['configuration_sha256'])
    if not configuration_equal:
        reasons.append('configuration_unknown_or_differs')
    if a['kind'] != b['kind']:
        reasons.append('experiment_kind_differs')
    if any(not value['execution']['complete'] or not value['execution']['cleanup_complete']
           or not value['output']['complete'] for value in (a, b)):
        reasons.append('incomplete_or_unobserved_population')
    if a['source_counts']['eligible'] != b['source_counts']['eligible']:
        reasons.append('source_population_differs')
    if a['kind'] not in ('replay', 'fault') or b['kind'] not in ('replay', 'fault'):
        reasons.append('observation_comparison_is_descriptive')
    same_workload = all(a['source'][name] == b['source'][name] for name in ('sha256', 'capture_id', 'session_id', 'generation', 'clock_domain'))
    output_equivalent = None
    if same_workload and a['source']['sha256'] is not None and all(value['output']['complete'] for value in (a,b)):
        output_equivalent = (a['output']['sha256'] == b['output']['sha256'] and
                             a['output_counts']['delivered'] == b['output_counts']['delivered'])
    measurements = {}
    for name in sorted(set(a['measurements']) | set(b['measurements'])):
        ma, mb = a['measurements'].get(name), b['measurements'].get(name)
        compatible = ma is not None and mb is not None and all(ma[key] == mb[key] for key in ('unit', 'population', 'clock_domain'))
        values = _delta(ma['value'] if ma else None, mb['value'] if mb else None)
        if not compatible or values['delta'] is not None and type(values['delta']) is float and not math.isfinite(values['delta']):
            values['delta'] = None
        values.update(compatible=bool(compatible), left_definition=ma, right_definition=mb,
                      reason=None if compatible else 'missing_or_incompatible_definition')
        measurements[name] = values
    result = dict(schema_version=1, left_result_id=left.result_id, right_result_id=right.result_id,
        classification='controlled' if not reasons else 'descriptive', reasons=reasons,
        configuration_equal=configuration_equal, logical_equal=left.logical_sha256 == right.logical_sha256,
        output_equivalent=output_equivalent,
        source_counts={name:_delta(a['source_counts'][name], b['source_counts'][name]) for name in SOURCE_COUNTS},
        output_counts={name:_delta(a['output_counts'][name], b['output_counts'][name]) for name in OUTPUT_COUNTS},
        source_omission={side:_fraction(value['source_counts']['omitted'], value['source_counts']['eligible']) for side,value in [('left',a),('right',b)]},
        duplicate_amplification={side:_fraction(value['output_counts']['duplicates'], value['source_counts']['eligible']) for side,value in [('left',a),('right',b)]},
        relative_delivered=_fraction(None if a['output_counts']['delivered'] is None or b['output_counts']['delivered'] is None else b['output_counts']['delivered']-a['output_counts']['delivered'],a['output_counts']['delivered']),
        measurements=measurements,
        limitations=['Checksums and declared metadata do not authenticate origin.',
                     'Controlled means compatible recorded workload/configuration, not statistical or physical causation.',
                     'Unknown or zero-baseline relative values are unavailable; latency populations are never averaged.'])
    return result


def compare_captures(leftpath, rightpath, *, descriptive=False, cancel_event=None):
    from .capture_tools import _snapshot
    from .capture_format import CaptureReader
    from .exports import _cancel
    if type(descriptive) is not bool:
        raise ResearchError('invalid_comparison_policy')
    with _snapshot(leftpath, cancel_event) as left, _snapshot(rightpath, cancel_event) as right:
        a, b = CaptureReader(left.path), CaptureReader(right.path)
        sa, sb = a.verify(cancel_event=cancel_event), b.verify(cancel_event=cancel_event)
        same = left.sha256 == right.sha256
        if not same and not descriptive:
            raise ResearchError('incompatible_workload')
        report: dict[str, Any] = dict(schema_version=1, classification='controlled' if same else 'descriptive',
                      reasons=[] if same else ['different_capture_bytes_positional_alignment_only'],
                      left_sha256=left.sha256, right_sha256=right.sha256,
                      equal_payloads=0, different_payloads=0, left_only=0, right_only=0,
                      logical_time_differences=0, left_records=sa.records, right_records=sb.records)
        if sa.records > 1000000 or sb.records > 1000000:
            raise ResearchError('comparison_record_limit')
        ai, bi = a.records(cancel_event=cancel_event), b.records(cancel_event=cancel_event)
        try:
            x, y = next(ai, None), next(bi, None)
            while x is not None or y is not None:
                _cancel(cancel_event)
                if y is None or x is not None and x.seq < y.seq:
                    report['left_only'] += 1
                    x = next(ai, None)
                elif x is None or y.seq < x.seq:
                    report['right_only'] += 1
                    y = next(bi, None)
                else:
                    equal = x.kind == y.kind and x.payload == y.payload
                    report['equal_payloads' if equal else 'different_payloads'] += 1
                    report['logical_time_differences'] += int(x.logical_ns != y.logical_ns)
                    x, y = next(ai, None), next(bi, None)
        finally:
            ai.close(); bi.close()
        return report

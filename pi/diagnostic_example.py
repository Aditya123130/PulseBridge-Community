"""Run with python -m pulsebridge.diagnostic_example; synthetic evidence only."""
from .diagnostic_models import DiagnosticObservation
from .diagnostics import DiagnosticEngine


def main():
    observation=DiagnosticObservation('acquisition','example-simulator',1,100,'simulated',
        dict(capacity=10,occupancy=9,dropped=0,discarded=0,decode_failures=0,integrity_failures=0))
    result=DiagnosticEngine().evaluate(observation,now_ns=100)
    for finding in result.findings:
        print(finding.rule_id,finding.severity,finding.provenance,finding.explanation)
        print('evidence=',finding.evidence,'threshold=',finding.threshold)
        print('limitations=',finding.limitations,'action=',finding.action)
    print('root_cause_confirmed=False',result.fingerprint)
    return 0


if __name__=='__main__':raise SystemExit(main())

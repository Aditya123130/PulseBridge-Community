"""Run python -m pulsebridge.fault_example COMPLETE_CAPTURE.jsonl."""
import argparse
from .fault_models import FaultCampaign
from .faults import FaultSession
from .replay_source import ReplaySource


def main(argv=None):
    parser=argparse.ArgumentParser(description='Repeat an explicit decoded fault experiment')
    parser.add_argument('capture')
    args=parser.parse_args(argv)
    campaign=FaultCampaign(model='duplicate',seed=42,probability_ppm=500000,extra_copies=1)
    results=[]
    for _ in range(2):
        with FaultSession(ReplaySource(args.capture),campaign=campaign) as session:
            session.start()
            projection=[]
            while (event:=session.read(5)) is not None:
                projection.append((event.original.seq,event.copy_index,event.effective_ns,dict(event.payload)))
            status=session.status()
            if not status.complete:
                raise RuntimeError('incomplete experimental output')
            results.append((projection,status.plan_decision_sha256))
    print(f'derived=True source_records={status.source_eligible} outputs={status.delivered} duplicates={status.duplicates_admitted} equivalent={results[0]==results[1]}')
    return 0


if __name__=='__main__':
    raise SystemExit(main())

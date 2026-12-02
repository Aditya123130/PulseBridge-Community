"""Run with python -m pulsebridge.replay_example COMPLETE_CAPTURE.jsonl."""
import argparse
from .replay import ReplaySession
from .replay_source import ReplaySource


def main(argv=None):
    parser=argparse.ArgumentParser(description='Replay a strictly verified decoded capture')
    parser.add_argument('capture')
    args=parser.parse_args(argv)
    with ReplaySession(ReplaySource(args.capture)) as replay:
        replay.start()
        while (event := replay.read(5)) is not None:
            print(f'seq={event.record.seq} logical_ns={event.record.logical_ns} elapsed_ns={event.elapsed_ns}')
        result=replay.status()
        print(f'records={result.delivered} complete={result.complete}')
    return 0


if __name__=='__main__':
    raise SystemExit(main())

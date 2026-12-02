"""Hand-authored logical populations; codec only provides transport integrity."""
import json
from pathlib import Path
from pi.capture_format import encode_line, ZERO_HASH

GOLDEN = Path(__file__).parent / 'fixtures/capture-v1-golden.jsonl'


def capture(path, times=(42, 42, 1000000000000), *, complete=True, bad=None):
    original = [json.loads(line)['data'] for line in GOLDEN.read_bytes().splitlines()]
    header = original[0]
    bodies = [header]
    for index, stamp in enumerate(times, 1):
        body = dict(original[1], seq=index, logical_ns=stamp)
        body['payload'] = dict(original[1]['payload'], index=index, symbol=f'event-{index}')
        bodies.append(body)
    footer = dict(original[-1], offered=len(times), admitted=len(times), written=len(times), complete=complete)
    bodies.append(footer)
    if bad is not None:
        bad(bodies)
    previous = ZERO_HASH
    with Path(path).open('wb') as out:
        for body in bodies:
            line, previous = encode_line(body, previous)
            out.write(line)
    return Path(path)

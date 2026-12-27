#!/usr/bin/env python3
"""Explicit-state model of the capture queue and lifecycle (V8.5 M14).

The model abstracts one capture as the Python engine implements it in
pi/capture.py: producer offers, the writer's take, write, discard and footer
steps, stop and cancel, and the failure paths. Every interleaving of these
steps is explored, up to a bound on offers, and these invariants are checked in
every reachable state and across every transition:

  ownership   every admitted record is in exactly one place: queued, in flight,
              written, failed or discarded
  occupancy   pending records never exceed max_pending_records
  accounting  offered = admitted + rejected and
              admitted = written + failed + discarded + pending
  admission   nothing is admitted after admission closed
  terminal    a terminated capture has nothing pending, one of the four final
              states, and a "complete" state only with a footer that matches
              the final counts and reports no rejection, loss or cancel
  stability   nothing observable changes after termination; once the footer
              content is decided, the cancel flag agrees with it
  progress    every reachable state can still reach termination

Planted defects (--mutation NAME) each break one rule and must be reported, so
a passing run is known to be able to fail. The model checks the stated model,
not the whole product: timing, byte limits, files, the shutdown and cleanup
codes (so the "incomplete" state) and the native engine's batch swap are
outside it. Their behaviour is covered by the engine tests, the C++
fault program and the cross-engine differential.
"""
import argparse
from collections import deque
import json
from typing import NamedTuple
import sys

MUTATIONS = {
    'discard_keeps_record': 'discard counts a record but leaves it queued',
    'admit_at_capacity': 'admission compares with > instead of >=',
    'admit_after_close': 'an offer is admitted after admission closed',
    'cancel_after_decided': 'a cancel still counts after the footer content was decided',
    'fail_without_discard': 'a write failure terminates without discarding the queue',
}


class State(NamedTuple):
    offered: int
    rejected: int
    admitted: int
    queue: tuple
    inflight: int | None
    written: frozenset
    failed: frozenset
    discarded: frozenset
    closed: bool
    cancelled: bool
    decided: bool
    primary: str | None
    footer: tuple | None      # (offered, admitted, rejected, written, failed, discarded, pending, complete, cancelled)
    terminated: bool
    complete: bool


START = State(0, 0, 0, (), None, frozenset(), frozenset(), frozenset(),
              False, False, False, None, None, False, False)


def pending(s):
    return len(s.queue) + (s.inflight is not None)


def counts(s):
    return (s.offered, s.admitted, s.rejected, len(s.written), len(s.failed), len(s.discarded), pending(s))


def label(s, mutation=None):
    """CaptureHandle.status(): the state an observer sees."""
    if not s.terminated:
        return 'recording' if not s.closed else 'stopping'
    if s.primary:
        return 'failed'
    return 'complete' if s.complete else 'cancelled' if s.cancelled else 'incomplete'


def fail(s, code):
    """_fail_locked: the first failure is primary; admission closes."""
    return s._replace(primary=s.primary or code, closed=True)


def discard(s, mutation=None):
    """_discard_locked."""
    if mutation == 'discard_keeps_record':
        return s._replace(discarded=s.discarded | set(s.queue))
    return s._replace(queue=(), discarded=s.discarded | set(s.queue))


def steps(s, config, mutation=None):
    """Every enabled step from s, as (name, next state)."""
    if s.terminated:
        # Stop and cancel stay callable after termination and must change nothing.
        yield 'stop', s
        yield 'cancel', s
        return
    # Producer: offer() is a no-op once admission closed (it is not counted).
    if s.offered < config['offers'] and (not s.closed or mutation == 'admit_after_close'):
        o = s._replace(offered=s.offered + 1)
        full = pending(s) > config['max_pending'] if mutation == 'admit_at_capacity' else pending(s) >= config['max_pending']
        if full:
            yield 'offer_rejected_queue_limit', fail(o._replace(rejected=o.rejected + 1), 'queue_limit')
        else:
            n = o.admitted + 1
            yield 'offer_admitted', o._replace(admitted=n, queue=o.queue + (n,))
        yield 'offer_rejected_invalid', fail(o._replace(rejected=o.rejected + 1), 'invalid_record')
    # Owner: stop, or stop with cancel (_request_stop).
    yield 'stop', s._replace(closed=True)
    late = mutation == 'cancel_after_decided'
    yield 'cancel', s._replace(closed=True, cancelled=s.cancelled or late or not s.decided)
    # Writer (_consume), one step per lock section.
    if s.decided:
        # Footer content fixed; writing it succeeds or fails, then the writer ends.
        yield 'footer_written', s._replace(closed=True, terminated=True,
                                           complete=bool(s.footer[7] and not s.primary))
        yield 'footer_write_failed', fail(s, 'write_failed')._replace(terminated=True, complete=False)
        return
    if s.inflight is not None:
        yield 'write_ok', s._replace(inflight=None, written=s.written | {s.inflight})
        f = fail(s._replace(inflight=None, failed=s.failed | {s.inflight}), 'write_failed')
        if mutation != 'fail_without_discard':
            f = discard(f, mutation)
        yield 'write_failed', f._replace(terminated=True, complete=False)
        return
    if (s.cancelled or s.primary) and s.queue:
        yield 'discard', discard(s, mutation)
    elif s.queue:
        yield 'take', s._replace(queue=s.queue[1:], inflight=s.queue[0])
    elif s.closed:
        complete = not (s.primary or s.cancelled or s.rejected or s.discarded or s.failed)
        yield 'decide_footer', s._replace(decided=True, footer=counts(s) + (complete, s.cancelled))
    else:
        yield 'duration_limit', fail(s, 'duration_limit')


def violations(s, mutation=None, config=None):
    """State invariants; returns a list of broken rules."""
    out = []
    places = [set(s.queue), {s.inflight} - {None}, s.written, s.failed, s.discarded]
    held = sum(len(p) for p in places)
    union = set().union(*places)
    if held != len(union) or len(s.queue) != len(set(s.queue)):
        out.append('ownership: a record is in two places')
    if union != set(range(1, s.admitted + 1)):
        out.append('ownership: an admitted record is missing or unknown')
    if pending(s) > config['max_pending']:
        out.append('occupancy: pending exceeds max_pending_records')
    if s.offered != s.admitted + s.rejected:
        out.append('accounting: offered != admitted + rejected')
    if s.admitted != len(s.written) + len(s.failed) + len(s.discarded) + pending(s):
        out.append('accounting: admitted != written + failed + discarded + pending')
    if s.terminated:
        state = label(s, mutation)
        if pending(s):
            out.append('terminal: records still pending after termination')
        if state not in ('complete', 'cancelled', 'failed', 'incomplete'):
            out.append('terminal: not a final state')
        if s.complete:
            if s.footer is None or s.footer[:7] != counts(s) or not s.footer[7]:
                out.append('terminal: complete without a matching complete footer')
            if s.rejected or s.failed or s.discarded or s.cancelled or s.primary:
                out.append('terminal: complete despite rejection, loss, cancel or failure')
        if s.footer is not None and s.footer[7] and not s.primary and state != 'complete':
            out.append('terminal: a written complete footer is reported as ' + state)
    if s.footer is not None and s.cancelled != s.footer[8]:
        out.append('terminal: the cancel flag disagrees with the decided footer')
    return out


def transition_violations(a, b, mutation=None):
    out = []
    if a.closed and b.admitted > a.admitted:
        out.append('admission: record admitted after admission closed')
    if a.terminated and (label(a, mutation), counts(a)) != (label(b, mutation), counts(b)):
        out.append('stability: observable state changed after termination')
    if a.decided and b.footer != a.footer:
        out.append('terminal: footer changed after it was decided')
    return out


def explore(config, mutation=None):
    seen, edges = {START: None}, {}
    queue, found, transitions = deque([START]), [], 0
    for rule in violations(START, mutation, config):
        found.append((rule, [START]))
    while queue and len(found) < 5:
        s = queue.popleft()
        edges[s] = []
        for name, t in steps(s, config, mutation):
            transitions += 1
            edges[s].append(t)
            # A broken transition is shown as the path to s plus this step; t may
            # have been reached first by a different path.
            for rule in transition_violations(s, t, mutation):
                found.append((rule, trace(seen, s) + [name]))
            if t not in seen:
                seen[t] = (s, name)
                for rule in violations(t, mutation, config):
                    found.append((rule, trace(seen, t)))
                queue.append(t)
    # Progress: every state reaches a terminated state.
    reverse = {}
    for s, outs in edges.items():
        for t in outs:
            reverse.setdefault(t, []).append(s)
    good = {s for s in seen if s.terminated}
    work = deque(good)
    while work:
        for p in reverse.get(work.popleft(), ()):
            if p not in good:
                good.add(p)
                work.append(p)
    stuck = [s for s in edges if s not in good]
    if stuck and not found:
        found.append(('progress: a state cannot reach termination', trace(seen, stuck[0])))
    finals = {}
    for s in seen:
        if s.terminated:
            finals[label(s, mutation)] = finals.get(label(s, mutation), 0) + 1
    return dict(states=len(seen), transitions=transitions, terminal_states=finals,
                violations=[dict(rule=r, trace=t) for r, t in found[:5]])


def trace(seen, s):
    path = []
    while seen[s] is not None:
        s, name = seen[s]
        path.append(name)
    return list(reversed(path))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--offers', type=int, default=4, help='offers per explored history (default 4)')
    parser.add_argument('--max-pending', type=int, default=2, help='queue bound (default 2)')
    parser.add_argument('--mutation', choices=sorted(MUTATIONS))
    parser.add_argument('--controls', action='store_true', help='also run every planted defect; each must be found')
    args = parser.parse_args(argv)
    config = dict(offers=args.offers, max_pending=args.max_pending)
    result = dict(config=config, model=explore(config, args.mutation), mutation=args.mutation)
    good = not result['model']['violations']
    if args.controls:
        result['controls'] = {}
        for name in MUTATIONS:
            found = explore(config, name)['violations']
            result['controls'][name] = dict(detected=bool(found), rule=found[0]['rule'] if found else None,
                                            trace=found[0]['trace'] if found else None)
            good = good and bool(found)
    print(json.dumps(result, indent=2))
    return 0 if (good if args.mutation is None else not good) else 1


if __name__ == '__main__':
    sys.exit(main())

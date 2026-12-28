#!/usr/bin/env python3
"""Explicit-state model of the native runtime's lifecycle (V8.5 A1, captures of a running session A6).

The model transcribes the lock sections of native/runtime/runtime.cpp: the host's
start, stop, cancel, read, capture and destroy calls, the acquisition thread's steps, and the
capture writer, which decides its footer by itself. Every interleaving is explored for
a bounded number of samples, with and without a capture, and these rules are checked
in every reachable state and on every transition:

  order       the state only moves forward, by the edges of the transition table
  start       start returns once, with 0 exactly if the session ran; a stop that came
              first wins
  admission   nothing is admitted outside the running state
  accounting  samples = queued + delivered + discarded, and
              offered = written + discarded + failed + pending for the capture
  reason      the first cause that ended the session is never replaced
  finality    from finalizing on, stop and cancel change nothing; terminal is stable
  outcome     complete, cancelled, failed and incomplete mean what the C ABI says
  file        a session that never ran, or a capture that never started, leaves no file
  live        a capture starts only while running and after the writer before it ended;
              one that the host cancelled does not make the session incomplete
  destroy     only a runtime that was never started, or is terminal, is destroyed
  progress    from every state the session can end and a waiting start can return

Planted defects (--mutation NAME) each break one rule and must be reported, so a
passing run is known to be able to fail. Outside the model: time, the host queue's
capacity, memory and the wire. The C++ check and the differential tests cover those.
"""
import argparse
from collections import deque
import json
from typing import NamedTuple
import sys

MUTATIONS = {
    'run_after_stop': 'the session runs although a stop came before it was running',
    'start_twice': 'a second start is accepted',
    'admit_after_stop': 'the exchange under way when a stop arrives is admitted',
    'reason_replaced': 'a later cause replaces the first one',
    'cancel_while_finalizing': 'a cancel still counts while finalizing',
    'finalize_with_pending': 'finalizing begins before the capture queue is empty',
    'discard_not_counted': 'a cancel empties the host queue without counting',
    'file_left_behind': 'a stop that wins over start leaves the capture file',
    'start_never_returns': 'a failed start does not wake the caller',
    'destroy_while_running': 'destroy does not check the state',
    'failure_reported_complete': 'a session error with a complete capture is reported as complete',
    'live_replaces_writer': 'a capture starts while the writer before it still runs',
    'live_starts_after_stop': 'a capture that was being created when a stop came is started',
    'live_destroy_while_creating': 'destroy does not wait for a capture that is being created',
    'live_file_left': 'a capture that came too late leaves its file',
    'live_cancel_is_loss': 'a capture that the host cancelled makes the session incomplete',
}
CREATED, RUNNING, STOPPING, FINALIZING, TERMINAL = range(5)
NAMES = ('created', 'running', 'stopping', 'finalizing', 'terminal')
TABLE = {(CREATED, RUNNING), (CREATED, TERMINAL), (RUNNING, STOPPING), (STOPPING, FINALIZING), (FINALIZING, TERMINAL)}
FAILURES = ('open_failed', 'handshake_failed', 'capture_start_failed', 'thread_failed', 'link_lost')


class State(NamedTuple):
    state: int = CREATED
    # The acquisition thread: None, opening, open, ready, file, run, finish, drain, join, end.
    thread: str | None = None
    starting: bool = False
    start: str | None = None       # start's result: ok, EIO, ECANCELED
    stop: bool = False
    cancel: bool = False
    reason: str | None = None
    outcome: str | None = None
    destroyed: bool = False
    samples: int = 0
    queued: int = 0
    delivered: int = 0
    discarded: int = 0
    # The capture: None, or its writer's state: recording, closed, ended.
    capture: str | None = None
    file: bool = False
    offered: int = 0
    pending: int = 0
    written: int = 0
    failed: int = 0
    dropped: int = 0               # Discarded by the capture.
    capture_cancel: bool = False
    capture_error: bool = False
    decided: str | None = None     # The footer: complete or cancelled.
    host_cancel: bool = False      # The host cancelled this capture, not the session.
    # pb_rt_capture_start: calls so far, and the one under way: None, creating, created, late.
    lives: int = 0
    live: str | None = None
    live_file: bool = False        # Its file, until the session owns the capture.


def capture_state(s):
    if s.capture is None:
        return 'none'
    if s.capture != 'ended':
        return s.capture
    if s.capture_error:
        return 'failed'
    return s.decided


def capture_stop(s, cancel):
    if s.capture in (None, 'ended') or s.decided:
        return s
    return s._replace(capture='closed', capture_cancel=s.capture_cancel or cancel)


def discard_queue(s, mutation):
    counted = 0 if mutation == 'discard_not_counted' else s.queued
    return s._replace(queued=0, discarded=s.discarded + counted)


def begin_stopping(s, mutation):
    s = capture_stop(s._replace(state=STOPPING), s.cancel)
    return discard_queue(s, mutation) if s.cancel else s


def request_stop(s, cancel, mutation):
    """Runtime::request_stop."""
    late = mutation == 'cancel_while_finalizing' and cancel and s.state == FINALIZING
    if s.state >= FINALIZING and not late:
        return s
    if s.cancel if cancel else (s.stop or s.state == STOPPING):
        return s
    cause = 'cancel' if cancel else 'stop'
    s = s._replace(stop=True, cancel=s.cancel or cancel,
                   reason=cause if s.reason is None or mutation == 'reason_replaced' else s.reason)
    if s.state == CREATED and not s.starting:
        return s._replace(state=TERMINAL, outcome='cancelled')
    if s.state == RUNNING:
        return begin_stopping(s, mutation)
    if s.state == STOPPING:
        return discard_queue(capture_stop(s, True), mutation)
    return s


def finish(s, reason, mutation):
    """The first lock section of Runtime::finish."""
    s = s._replace(reason=s.reason or reason, thread='drain' if s.state != CREATED else 'end')
    return begin_stopping(s, mutation) if s.state == RUNNING else s


def end(s, mutation):
    """The last lock section of Runtime::finish."""
    ran = s.state != CREATED
    if s.reason in FAILURES and not (mutation == 'failure_reported_complete' and s.decided == 'complete'):
        outcome = 'failed'
    elif not ran:
        outcome = 'cancelled'
    elif capture_state(s) == 'complete' or (not s.cancel and (s.capture is None or (
            s.host_cancel and capture_state(s) == 'cancelled' and mutation != 'live_cancel_is_loss'))):
        outcome = 'complete'
    else:
        outcome = 'cancelled' if s.cancel else 'incomplete'
    result = s.start
    if not ran and mutation != 'start_never_returns':
        result = 'ECANCELED' if outcome == 'cancelled' else 'EIO'
    return s._replace(state=TERMINAL, outcome=outcome, start=result, thread=None)


def steps(s, config, mutation=None):
    """Every enabled step from s, as (name, next state)."""
    if s.destroyed:
        return
    # Host calls.
    if (s.state == CREATED and not s.starting) or (mutation == 'start_twice' and s.state <= RUNNING and s.start):
        yield 'start', s._replace(starting=True, start=None, thread='opening')
        yield 'start_no_thread', s._replace(starting=True, start='EIO', reason='thread_failed', state=TERMINAL,
                                            outcome='failed')
    yield 'stop', request_stop(s, False, mutation)
    yield 'cancel', request_stop(s, True, mutation)
    if s.queued:
        yield 'read', s._replace(queued=s.queued - 1, delivered=s.delivered + 1)
    idle = (s.state == CREATED and not s.starting) or s.state == TERMINAL
    if (idle and (s.live is None or mutation == 'live_destroy_while_creating')) or mutation == 'destroy_while_running':
        yield 'destroy', s._replace(destroyed=True)
    # Captures of the running session. One call at a time: the others return EBUSY.
    if s.state == RUNNING and s.live is None and s.lives < config.get('lives', 0) and (
            s.capture in (None, 'ended') or mutation == 'live_replaces_writer'):
        yield 'live_start', s._replace(live='creating', lives=s.lives + 1)
    if s.live == 'creating':
        yield 'live_create_fails', s._replace(live=None)
        yield 'live_created', s._replace(live='created', live_file=True)
    elif s.live == 'created':
        if s.state == RUNNING or mutation == 'live_starts_after_stop':
            yield 'live_installed', s._replace(
                live=None, live_file=False, capture='recording', offered=1, pending=1, written=0, failed=0, dropped=0,
                capture_cancel=False, capture_error=False, decided=None, host_cancel=False)
        else:
            yield 'live_too_late', s._replace(live='late')
    elif s.live == 'late':
        yield 'live_abandoned', s._replace(live=None, live_file=s.live_file and mutation == 'live_file_left')
    if config.get('lives') and s.capture is not None and s.state < FINALIZING:
        yield 'capture_stop', capture_stop(s, False)
        yield 'capture_cancel', capture_stop(s, True)._replace(host_cancel=True)
    # The capture writer.
    if s.capture in ('recording', 'closed'):
        if s.decided:
            yield 'footer_written', s._replace(capture='ended')
            yield 'footer_failed', s._replace(capture='ended', capture_error=True)
        elif s.pending and (s.capture_cancel or s.capture_error):
            yield 'capture_discards', s._replace(pending=0, dropped=s.dropped + s.pending)
        elif s.pending:
            yield 'capture_writes', s._replace(pending=s.pending - 1, written=s.written + 1)
            yield 'capture_write_fails', s._replace(pending=0, failed=s.failed + 1, dropped=s.dropped + s.pending - 1,
                                                    capture='ended', capture_error=True)
        elif s.capture == 'closed':
            yield 'footer_decided', s._replace(decided='cancelled' if s.capture_cancel else 'complete')
    # The acquisition thread.
    if s.thread in ('opening', 'open', 'ready') and s.stop:
        yield 'start_interrupted', finish(s, None, mutation)
    if s.thread == 'opening':
        yield 'link_open', s._replace(thread='open')
        yield 'open_fails', finish(s, 'open_failed', mutation)
    elif s.thread == 'open':
        yield 'handshake', s._replace(thread='ready')
        yield 'handshake_fails', finish(s, 'handshake_failed', mutation)
    elif s.thread == 'ready':
        # The file and the engine are private to this thread until the session runs.
        yield 'capture_ready', s._replace(thread='file', file=config['capture'])
        if config['capture']:
            yield 'capture_fails', finish(s, 'capture_start_failed', mutation)
    elif s.thread == 'file':
        if s.stop and mutation != 'run_after_stop':
            left = s.file and mutation == 'file_left_behind'
            yield 'stop_wins', finish(s._replace(file=left), None, mutation)
        else:
            started = dict(capture='recording', offered=1, pending=1) if config['capture'] else {}
            yield 'run', s._replace(thread='run', state=RUNNING, start='ok', **started)
    elif s.thread == 'run':
        admits = s.state == RUNNING or (mutation == 'admit_after_stop' and s.state == STOPPING)
        if admits and s.samples < config['samples']:
            t = s._replace(samples=s.samples + 1, queued=s.queued + 1)
            if s.capture == 'recording':
                t = t._replace(offered=s.offered + 1, pending=s.pending + 1)
            yield 'sample', t
        if s.state == RUNNING:
            yield 'limit', finish(s, 'event_limit', mutation)
        yield 'link_lost', finish(s, 'link_lost', mutation)
        if s.stop:
            yield 'interrupted', finish(s, None, mutation)
    elif s.thread == 'drain':
        if s.pending == 0 or mutation == 'finalize_with_pending':
            yield 'finalize', s._replace(state=FINALIZING, thread='join')
    elif s.thread == 'join':
        if s.capture in (None, 'ended'):
            yield 'end', end(s, mutation)
    elif s.thread == 'end':
        yield 'end', end(s, mutation)


def violations(s, config):
    out = []
    if s.samples != s.queued + s.delivered + s.discarded:
        out.append('accounting: samples != queued + delivered + discarded')
    if s.offered != s.written + s.failed + s.dropped + s.pending:
        out.append('accounting: offered != written + failed + discarded + pending')
    if s.state >= FINALIZING and s.pending:
        out.append('finality: records are pending while finalizing')
    if s.destroyed and not (s.state == TERMINAL or (s.state == CREATED and not s.starting)):
        out.append('destroy: destroyed while active')
    if s.destroyed and s.live is not None:
        out.append('destroy: destroyed while a capture was being created')
    if s.live is None and s.live_file:
        out.append('file: a capture that never started left its file')
    if (s.outcome is None) != (s.state != TERMINAL):
        out.append('outcome: an outcome exists exactly in terminal')
    if s.state == TERMINAL:
        ran = s.start == 'ok'
        if s.starting and (s.start == 'EIO') != (not ran and s.outcome == 'failed') and s.start is not None:
            out.append('start: EIO must mean that the session failed to start')
        if s.start == 'ECANCELED' and s.outcome != 'cancelled':
            out.append('start: ECANCELED must mean cancelled')
        if not ran and s.file:
            out.append('file: a session that never ran left a capture file')
        if s.reason is None:
            out.append('outcome: no reason')
        if (s.reason in FAILURES) != (s.outcome == 'failed'):
            out.append('outcome: failed must mean a session error')
        if s.outcome == 'complete' and capture_state(s) not in ('none', 'complete') and not (
                s.host_cancel and capture_state(s) == 'cancelled'):
            out.append('outcome: complete with a capture that is not')
        if s.outcome == 'cancelled' and ran and not s.cancel:
            out.append('outcome: cancelled without a cancel')
        if s.outcome == 'incomplete' and capture_state(s) != 'failed':
            out.append('outcome: incomplete without a failed capture')
        if s.capture not in (None, 'ended'):
            out.append('outcome: terminal before the capture ended')
    return out


def observed(s):
    """What pb_rt_status shows, without the host queue that read may still empty."""
    return (s.state, s.outcome, s.reason, s.stop, s.cancel, s.start, s.samples, s.discarded, s.written, s.failed,
            s.dropped, capture_state(s))


def transition_violations(a, name, b):
    out = []
    if a.state != b.state and (a.state, b.state) not in TABLE:
        out.append(f'order: {NAMES[a.state]} to {NAMES[b.state]}')
    if name == 'start' and a.starting:
        out.append('start: accepted twice')
    if name == 'run' and a.stop:
        out.append('start: the session ran although a stop came first')
    if b.samples > a.samples and a.state != RUNNING:
        out.append('admission: a sample was admitted outside running')
    if name == 'live_installed' and a.state != RUNNING:
        out.append('live: a capture started outside running')
    if name == 'live_installed' and a.capture not in (None, 'ended'):
        out.append('live: a capture replaced one whose writer still runs')
    if a.reason is not None and a.reason != b.reason:
        out.append('reason: the first cause was replaced')
    if name in ('stop', 'cancel') and a.state >= FINALIZING and a != b:
        out.append('finality: a stop or cancel had an effect after the end was decided')
    if a.state == TERMINAL and observed(a) != observed(b):
        out.append('finality: terminal changed')
    return out


def explore(config, mutation=None):
    start = State()
    seen, reverse, table = {start: None}, {}, set()
    queue, found, transitions = deque([start]), [], 0
    while queue and len(found) < 5:
        s = queue.popleft()
        for name, t in steps(s, config, mutation):
            transitions += 1
            reverse.setdefault(t, []).append(s)
            if s.state != t.state:
                table.add((s.state, t.state))
            for rule in transition_violations(s, name, t):
                found.append((rule, trace(seen, s) + [name]))
            if t not in seen:
                seen[t] = (s, name)
                for rule in violations(t, config):
                    found.append((rule, trace(seen, t)))
                queue.append(t)
    if not found:
        good = {s for s in seen if (s.state == TERMINAL or s.destroyed) and (not s.starting or s.start is not None)}
        work = deque(good)
        while work:
            for p in reverse.get(work.popleft(), ()):
                if p not in good:
                    good.add(p)
                    work.append(p)
        stuck = [s for s in seen if s not in good]
        if stuck:
            found.append(('progress: the session cannot end or start cannot return', trace(seen, stuck[0])))
    outcomes = {}
    for s in seen:
        if s.state == TERMINAL:
            outcomes[s.outcome] = outcomes.get(s.outcome, 0) + 1
    return dict(states=len(seen), transitions=transitions, outcomes=outcomes,
                state_changes=sorted(f'{NAMES[a]} to {NAMES[b]}' for a, b in table),
                violations=[dict(rule=r, trace=t) for r, t in found[:5]])


def trace(seen, s):
    path = []
    while seen[s] is not None:
        s, name = seen[s]
        path.append(name)
    return list(reversed(path))


def controls(config):
    out = {}
    for name in MUTATIONS:
        found = explore(config, name)['violations']
        out[name] = dict(detected=bool(found), rule=found[0]['rule'] if found else None,
                         trace=found[0]['trace'] if found else None)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--samples', type=int, default=3, help='samples per explored session (default 3)')
    parser.add_argument('--mutation', choices=sorted(MUTATIONS))
    parser.add_argument('--controls', action='store_true', help='also run every planted defect; each must be found')
    args = parser.parse_args(argv)
    models = {name: explore(dict(samples=args.samples, capture=capture, lives=lives), args.mutation)
              for name, capture, lives in (('without_capture', False, 0), ('with_capture', True, 0),
                                           ('live_captures', False, 2), ('capture_then_live', True, 1))}
    result = dict(samples=args.samples, mutation=args.mutation, models=models)
    clean = not any(model['violations'] for model in models.values())
    good = clean if args.mutation is None else not clean
    if args.controls:
        result['controls'] = controls(dict(samples=args.samples, capture=True, lives=1))
        good = good and all(control['detected'] for control in result['controls'].values())
    print(json.dumps(result, indent=2))
    return 0 if good else 1


if __name__ == '__main__':
    sys.exit(main())

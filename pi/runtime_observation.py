"""Stage timing, connection epochs and the internal diagnostic snapshot (V8.5 A5, M11 and M12).

Everything here has a fixed size: histograms, one open epoch and a short history. The
acquisition thread writes with one short lock and does no I/O; a reader that is slow, or never
reads, cannot delay it. The snapshot is internal until the A6 API fixes its public form.

All times are of this host. T0 is the return of the read that completed the reply, not the time
at which the device sent it; the device's own clock (esp_us) is never subtracted from a host time.
"""
from collections import Counter, deque
import threading
import time

from ._interrupt import Guard
from .capture_models import STAGE_BUCKETS

SNAPSHOT_VERSION = 1
STAGES = ('validate', 'process', 'accept')  # T0 to T1, T1 to T2, T2 to T3
EPOCH_HISTORY = 8
# One sample in 17: timing each one cost about 5 us of the acquisition thread. 17 has no factor in common with
# batches of 2^n records, so the timed samples visit every place in a batch.
STAGE_SAMPLING = 17
_QUANTILES = (('p50', .5, 1), ('p95', .95, 20), ('p99', .99, 100), ('p999', .999, 1000))


class StageTimes:
    """Bit-length histograms of the sample stages, for every Nth sample; 0 turns timing off.

    A stage that would end before it began is a clock error. It is counted and gives no
    duration. A sample without an admission time (no capture, or a refusal) is "missing" from
    "accept"; it never counts as zero.
    """

    def __init__(self, every=1):
        if type(every) is not int or not 0 <= every <= 1_000_000:
            raise ValueError('stage sampling must be an integer from 0 to 1000000')
        self.every = every
        self._lock = Guard()
        self._offered = self._sampled = self._anomalies = 0
        # Per stage: count, sum, min, max, missing, buckets.
        self._stages = [[0, 0, 0, 0, 0, [0] * STAGE_BUCKETS] for _ in STAGES]

    def record(self, received_ns, validated_ns, processed_ns, accepted_ns):
        if not self.every or self._offered % self.every:
            self._offered += 1  # One thread records, so counting needs no lock.
            return
        with self._lock:
            self._offered += 1
            self._sampled += 1
            start = received_ns
            for stage, end in zip(self._stages, (validated_ns, processed_ns, accepted_ns)):
                if start is None or end is None:
                    stage[4] += 1
                elif end < start:
                    self._anomalies += 1
                else:
                    ns = end - start
                    if not stage[0] or ns < stage[2]:
                        stage[2] = ns
                    if ns > stage[3]:
                        stage[3] = ns
                    stage[0] += 1
                    stage[1] += ns
                    stage[5][min(ns.bit_length(), STAGE_BUCKETS - 1)] += 1
                start = end

    def snapshot(self):
        with self._lock:
            copies = [stage[:5] + [list(stage[5])] for stage in self._stages]
            result: dict[str, object] = dict(every=self.every, samples=self._offered, sampled=self._sampled,
                                             clock_anomalies=self._anomalies)
        result['stages'] = {name: _summary(*copy) for name, copy in zip(STAGES, copies)}
        return result


def _summary(count, total, least, longest, missing, buckets):
    out = dict(count=count, missing=missing, mean_ns=total / count if count else None,
               min_ns=least if count else None, max_ns=longest if count else None)
    for label, fraction, needed in _QUANTILES:
        value = None  # Too few samples: not reported, never zero.
        if count >= needed:
            rank, seen = max(1, -(-count * fraction // 1)), 0
            for bit, number in enumerate(buckets):
                seen += number
                if seen >= rank:
                    value = (1 << bit) - 1
                    break
        out[f'{label}_upper_ns'] = value
    return out


class EpochLedger:
    """What each connection epoch added to the session's counters.

    An epoch begins with a completed handshake and ends with a failure, an idle renewal or the
    stop. The session's cumulative counters stay the only ones that count; an epoch is the
    difference between two readings of them, so nothing is counted twice, and whatever happened
    between epochs, such as a failed handshake, shows as "outside".
    """

    def __init__(self, totals, clock=time.monotonic_ns):
        self._totals, self._clock = totals, clock
        self._lock = Guard()
        self.number = 0
        self._open = None  # number, nonce, started_ns, counters at the start
        self._ended = Counter()
        self._history = deque(maxlen=EPOCH_HISTORY)

    def begin(self, nonce):
        self.end('replaced')
        now, totals = self._clock(), self._totals()
        with self._lock:
            self.number += 1
            self._open = (self.number, nonce, now, totals)

    def end(self, reason):
        now, totals = self._clock(), self._totals()
        with self._lock:
            if self._open is None:
                return
            epoch = self._describe(self._open, now, totals)
            self._open = None
            self._ended.update(epoch['counters'])
            self._history.append(dict(epoch, ended=reason))

    @staticmethod
    def _describe(opened, now, totals) -> dict:
        number, nonce, started, base = opened
        return dict(epoch=number, nonce=nonce, started_ns=started, duration_ns=max(0, now - started),
                    ended=None, counters={name: totals[name] - base.get(name, 0) for name in totals})

    def snapshot(self):
        now = self._clock()
        with self._lock:  # The totals are read inside, so no epoch can end between the two.
            totals = self._totals()
            current = None if self._open is None else self._describe(self._open, now, totals)
            inside = {name: self._ended[name] + (current['counters'][name] if current else 0) for name in totals}
            return dict(epochs=self.number, current=current, recent=[dict(e, counters=dict(e['counters'])) for e in self._history],
                        history_capacity=EPOCH_HISTORY, cumulative=totals,
                        outside={name: totals[name] - inside[name] for name in totals})


def session_totals(state):
    """The cumulative session counters that epochs divide."""
    with state.lock:
        return dict(requests=state.requests, samples=state.total, sequence_gaps=state.sequence_gaps,
                    boot_changes=state.resets, **state.errors)

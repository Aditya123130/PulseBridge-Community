"""Bounded version-one JSONL inspection. Integrity is not authentication."""
import hashlib
import json
import math
import os
import stat
from pathlib import Path
import uuid

from .capture_models import (CaptureFormatError, CaptureIncompleteError,
                             CaptureLimitError, CaptureCancelledError, CaptureRecord, CaptureSummary,
                             ReaderLimits, RecoveryReport)
from .version import __version__

ZERO_HASH = '0' * 64
_WINDOWS = os.name == 'nt'
UNITS = {'movement_micro_pct': '1e-6 percent', 'latency_ns': 'nanoseconds'}


def _open_input(path):
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_NOFOLLOW', 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise CaptureFormatError('capture input must be a regular file')
        return os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _path_identity(path):
    """The identity of the file at path, comparable with _identity(os.fstat(...)) of an open file.

    On Windows, stat() of a path gives the creation time as st_ctime and fstat() the change
    time (Python 3.12 to 3.14), so an unchanged file seemed to differ (A4-F9). There the path
    is opened and both identities come from fstat().
    """
    if not _WINDOWS:
        return _identity(Path(path).stat())
    with _open_input(path) as f:
        return _identity(os.fstat(f.fileno()))


def _canonical_body(body):
    return json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                      allow_nan=False).encode('utf-8')


def encode_line(body, previous):
    return chain_line(_canonical_body(body), previous)


def chain_line(canonical, previous):
    """The record line for canonical body bytes, chained to the previous digest."""
    digest = hashlib.sha256(previous.encode('ascii') + b'\n' + canonical).hexdigest()
    # Sorted envelope keys and a hexadecimal digest have fixed JSON syntax.
    # Reuse the exact canonical bytes already hashed instead of traversing and
    # encoding the immutable body a second time.
    return b'{"data":' + canonical + b',"sha256":"' + digest.encode('ascii') + b'"}\n', digest


def make_header(capture_id, session_id, generation, config):
    return dict(kind='header', format='pulsebridge.capture', version=1,
                capture_id=capture_id, session_id=session_id, generation=generation,
                mode='decoded', units=UNITS.copy(),
                limits={'record_bytes': config.max_record_bytes, 'file_bytes': config.max_file_bytes},
                durable_requested=config.fsync, protocol_version=3,
                software_version=__version__, clock_domain='host_monotonic_admission',
                configuration_digest=None, device_provenance='unavailable')


def _keys(body, expected):
    if type(body) is not dict or set(body) != set(expected.split()):
        raise CaptureFormatError('invalid schema fields')


def _integer(v, lower=0, upper=(1 << 64) - 1):
    if type(v) is not int or not lower <= v <= upper:
        raise CaptureFormatError('integer out of range')


def _uuid(v):
    try:
        if type(v) is not str or str(uuid.UUID(v)) != v:
            raise ValueError
    except (ValueError, AttributeError) as e:
        raise CaptureFormatError('invalid UUID') from e


def _bounded(value, limits, depth=0, legacy=False):
    if depth > limits.max_depth:
        raise CaptureLimitError('nesting limit')
    if type(value) is str:
        if len(value.encode('utf-8')) > limits.max_string_bytes:
            raise CaptureLimitError('string limit')
    elif type(value) is int:
        _integer(value, -(1 << 63))
    elif legacy and type(value) is float and math.isfinite(value):
        return
    elif type(value) in (bool, type(None)):
        return
    elif type(value) is dict:
        if len(value) > limits.max_keys:
            raise CaptureLimitError('key limit')
        for k, v in value.items():
            _bounded(k, limits, depth + 1, legacy)
            _bounded(v, limits, depth + 1, legacy)
    elif type(value) is list:
        if len(value) > limits.max_keys:
            raise CaptureLimitError('array limit')
        for v in value:
            _bounded(v, limits, depth + 1, legacy)
    else:
        raise CaptureFormatError('unsupported primitive')


def _parse(line, limits, legacy=False):
    # Bound nesting BEFORE the decoder recurses. Brackets inside JSON strings do
    # not count; escape state is tracked without building another input copy.
    depth = 0
    string = escape = False
    for b in line:
        if string:
            if escape:
                escape = False
            elif b == 92:
                escape = True
            elif b == 34:
                string = False
        elif b == 34:
            string = True
        elif b in (91, 123):
            depth += 1
            if depth > limits.max_depth:
                raise CaptureLimitError('nesting limit')
        elif b in (93, 125):
            depth -= 1
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise CaptureFormatError('duplicate key')
            result[k] = v
        return result
    def integer(s):
        if len(s) > 21:
            raise CaptureFormatError('integer token too long')
        return int(s)
    def invalid(_):
        raise CaptureFormatError('noninteger numeric value')
    try:
        result = json.loads(line.decode('utf-8'), object_pairs_hook=pairs,
                            parse_int=integer, parse_float=float if legacy else invalid, parse_constant=invalid)
        _bounded(result, limits, legacy=legacy)
        return result
    except (ValueError, UnicodeError, RecursionError) as e:
        raise CaptureFormatError('invalid bounded JSON') from e


def _payload(body):
    p = body['payload']
    if body['kind'] == 'lifecycle':
        _keys(p, 'state')
        if p['state'] not in ('active', 'stopping', 'cancelled'):
            raise CaptureFormatError('unknown lifecycle')
    elif body['kind'] == 'sample':
        _keys(p, 'index request_id sequence boot_id symbol movement_micro_pct source source_kind latency_ns request_started_ns received_ns classified_ns nonce')
        for k in ('index', 'latency_ns', 'request_started_ns', 'received_ns', 'classified_ns'):
            _integer(p[k])
        for k in ('request_id', 'sequence', 'nonce'):
            _integer(p[k], upper=(1 << 32) - 1)
        _integer(p['movement_micro_pct'], -(1 << 63), (1 << 63) - 1)
        if any(type(p[k]) is not str for k in ('boot_id', 'symbol', 'source')):
            raise CaptureFormatError('invalid sample string')
        if p['source_kind'] not in ('physical_usb', 'software_fixture', 'custom'):
            raise CaptureFormatError('invalid source kind')
        if not p['request_started_ns'] <= p['received_ns'] <= p['classified_ns']:
            raise CaptureFormatError('sample timestamp order')
    else:
        raise CaptureFormatError('unknown required record')


class CaptureReader:
    def __init__(self, path, *, limits=None, legacy=False):
        self.path = Path(path)
        self.limits = limits if limits is not None else ReaderLimits()
        if not isinstance(self.limits, ReaderLimits) or type(legacy) is not bool:
            raise ValueError('invalid reader configuration')
        self.legacy = legacy

    def _scan(self, recovery=False, cancel_event=None):
        limits = self.limits
        header = footer = None
        previous = ZERO_HASH
        count = offset = logical = 0
        with _open_input(self.path) as f:
            if os.fstat(f.fileno()).st_size > limits.max_file_bytes:
                raise CaptureLimitError('file limit')
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise CaptureCancelledError('validation cancelled')
                line = f.readline(limits.max_record_bytes + 1)
                if not line:
                    break
                if len(line) > limits.max_record_bytes or offset + len(line) > limits.max_file_bytes:
                    raise CaptureLimitError('input limit')
                if not line.endswith(b'\n'):
                    raise CaptureIncompleteError('truncated record')
                envelope = _parse(line, limits, self.legacy)
                if self.legacy:
                    if type(envelope) is not dict or not envelope:
                        raise CaptureFormatError('invalid legacy row')
                    # Legacy rows remain explicitly unverified data, never acquire
                    # invented session identity or authenticated completion.
                    count += 1
                    offset += len(line)
                    yield CaptureRecord(count, None, 'legacy', envelope, None, None, None), offset, None
                    continue
                _keys(envelope, 'data sha256')
                body = envelope['data']
                if type(body) is not dict:
                    raise CaptureFormatError('invalid body')
                _, digest = encode_line(body, previous)
                if envelope['sha256'] != digest:
                    raise CaptureFormatError('integrity mismatch')
                if footer is not None:
                    raise CaptureFormatError('trailing content')
                if header is None:
                    _keys(body, 'kind format version capture_id session_id generation mode units limits durable_requested protocol_version software_version clock_domain configuration_digest device_provenance')
                    if (body['kind'] != 'header' or body['format'] != 'pulsebridge.capture' or
                            type(body['version']) is not int or body['version'] != 1 or
                            body['mode'] != 'decoded' or body['units'] != UNITS or
                            type(body['durable_requested']) is not bool or
                            type(body['protocol_version']) is not int or body['protocol_version'] != 3 or
                            type(body['software_version']) is not str or not body['software_version'] or
                            body['clock_domain'] != 'host_monotonic_admission' or
                            body['configuration_digest'] is not None or
                            body['device_provenance'] != 'unavailable'):
                        raise CaptureFormatError('unsupported header')
                    _uuid(body['capture_id']); _uuid(body['session_id'])
                    _integer(body['generation'], 1)
                    _keys(body['limits'], 'record_bytes file_bytes')
                    _integer(body['limits']['record_bytes'], 256, 65536)
                    _integer(body['limits']['file_bytes'], 1, 1 << 40)
                    if len(line) > limits.max_metadata_bytes:
                        raise CaptureLimitError('metadata limit')
                    header = body
                else:
                    if any(body.get(k) != header[k] or type(body.get(k)) is not type(header[k])
                           for k in ('capture_id', 'session_id', 'generation')):
                        raise CaptureFormatError('identity mismatch')
                    if body.get('kind') == 'footer':
                        _keys(body, 'kind capture_id session_id generation offered admitted rejected written failed discarded pending complete cancelled')
                        for k in ('offered', 'admitted', 'rejected', 'written', 'failed', 'discarded', 'pending'):
                            _integer(body[k])
                        if type(body['complete']) is not bool or type(body['cancelled']) is not bool:
                            raise CaptureFormatError('invalid completion flags')
                        if (body['offered'] != body['admitted'] + body['rejected'] or
                                body['admitted'] != body['written'] + body['failed'] + body['discarded'] + body['pending'] or
                                body['written'] != count or body['pending'] != 0):
                            raise CaptureFormatError('invalid disposition')
                        if body['complete'] and (body['rejected'] or body['failed'] or body['discarded'] or body['cancelled']):
                            raise CaptureFormatError('false completion')
                        footer = body
                    else:
                        _keys(body, 'kind seq logical_ns capture_id session_id generation payload')
                        _integer(body['seq'], 1)
                        _integer(body['logical_ns'])
                        if body['seq'] != count + 1 or body['logical_ns'] < logical:
                            raise CaptureFormatError('record order')
                        _payload(body)
                        count += 1
                        logical = body['logical_ns']
                if (len(line) > header['limits']['record_bytes'] or
                        offset + len(line) > header['limits']['file_bytes']):
                    raise CaptureLimitError('declared file or record limit')
                offset += len(line)
                previous = digest
                record = None if body['kind'] in ('header', 'footer') else CaptureRecord(
                    body['seq'], body['logical_ns'], body['kind'], body['payload'],
                    body['capture_id'], body['session_id'], body['generation'])
                yield record, offset, (header, footer)
        if not self.legacy and (header is None or footer is None):
            raise CaptureIncompleteError('missing header or completion')
        if not self.legacy and footer is not None and not footer['complete'] and not recovery:
            raise CaptureIncompleteError('capture explicitly incomplete')

    def records(self, *, cancel_event=None):
        for record, _, _ in self._scan(cancel_event=cancel_event):
            if record is not None:
                yield record

    def verify(self, *, cancel_event=None):
        count = offset = 0
        state = None
        for record, offset, state in self._scan(cancel_event=cancel_event):
            if record is not None:
                count += 1
        h, footer = state if state is not None else (None, None)
        return CaptureSummary(h['capture_id'] if h else None, h['session_id'] if h else None,
                              h['generation'] if h else None, count,
                              bool(footer and footer['complete']), not self.legacy,
                              self.legacy, offset, count)

    inspect = verify


def recover_capture(source, destination=None, *, limits=None):
    reader = CaptureReader(source, limits=limits)
    initial = _path_identity(source)
    count = offset = 0
    footer = None
    reason = 'missing_completion'
    try:
        for record, next_offset, state in reader._scan(recovery=True):
            if record is not None:
                count += 1
            if state is not None:
                _, footer = state
            # Export only validated header/data. A recovered file has no original
            # completion footer, even if corruption follows an otherwise valid one.
            if footer is None:
                offset = next_offset
    except CaptureFormatError as e:
        reason = type(e).__name__
    else:
        reason = 'verified_complete' if footer and footer['complete'] else 'declared_incomplete'
    digest = hashlib.sha256()
    scanned = 0
    with _open_input(source) as f:
        if _identity(os.fstat(f.fileno())) != initial:
            raise CaptureFormatError('source changed during validation')
        while chunk := f.read(min(65536, reader.limits.max_file_bytes - scanned + 1)):
            scanned += len(chunk)
            if scanned > reader.limits.max_file_bytes:
                raise CaptureLimitError('recovery scan limit')
            digest.update(chunk)
        if _identity(os.fstat(f.fileno())) != initial:
            raise CaptureFormatError('source changed during hashing')
        if destination is not None:
            from .capture import _open_output
            f.seek(0)
            with _open_output(destination) as output:
                remaining = offset
                while remaining:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        raise CaptureIncompleteError('source changed during recovery')
                    if output.write(chunk) != len(chunk):
                        raise OSError('short recovery write')
                    remaining -= len(chunk)
        if _identity(os.fstat(f.fileno())) != initial or _path_identity(source) != initial:
            raise CaptureFormatError('source changed during recovery')
    return RecoveryReport(count, count, offset, reason, footer is None, digest.hexdigest(),
                          str(destination) if destination is not None else None)

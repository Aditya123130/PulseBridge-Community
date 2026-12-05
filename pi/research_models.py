"""Bounded immutable research evidence; integrity is not authentication."""
from collections.abc import Mapping
from dataclasses import dataclass, fields
import hashlib
import json
import math
import re
import uuid
from .errors import PulseBridgeError
from types import MappingProxyType
from typing import Any

MAX_RESULT_BYTES = 65536
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_COUNTER = (1 << 128) - 1
SOURCE_FIELDS = 'sha256 capture_id session_id generation records mode protocol_version clock_domain configuration_digest device_provenance workload_id'.split()
SOURCE_COUNTS = 'eligible unvisited unmodified omitted altered duplicated'.split()
OUTPUT_COUNTS = 'eligible not_executed admitted delivered discarded pending duplicates'.split()
EXECUTION_FIELDS = 'state complete exhausted primary_error shutdown_error cleanup_error cleanup_complete'.split()
RESULT_FIELDS = 'schema_version result_id experiment_id kind source configuration configuration_sha256 source_counts output_counts execution output diagnostics measurements sdk_version logical_sha256'.split()
KINDS = ('replay', 'fault', 'acquisition', 'capture', 'diagnostic')
HEX = re.compile('[0-9a-f]{64}\\Z')


class ResearchError(PulseBridgeError, ValueError):
    def __init__(self, code, *, owner=None):
        self.code = code if type(code) is str and re.fullmatch('[a-z0-9_]{1,64}', code) else 'research_failure'
        self.owner = owner
        super().__init__(self.code)


def plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: plain(item) for key, item in value.items()}
    if type(value) in (tuple, list):
        return [plain(item) for item in value]
    return value


def canonical_json(value: Any, *, max_bytes: int=MAX_JSON_BYTES) -> bytes:
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_JSON_BYTES:
        raise ResearchError('invalid_byte_limit')
    remaining = max_bytes

    def visit(item, depth=0):
        nonlocal remaining
        if depth > 16:
            raise ResearchError('metadata_depth')
        if type(item) in (dict, MappingProxyType):
            if len(item) > 128 or any(type(key) is not str for key in item):
                raise ResearchError('invalid_object')
            remaining -= 2 + max(0, len(item) - 1)
            for key, child in item.items():
                visit(key, depth + 1)
                remaining -= 1
                visit(child, depth + 1)
        elif type(item) in (tuple, list):
            if len(item) > 10000:
                raise ResearchError('array_limit')
            remaining -= 2 + max(0, len(item) - 1)
            for child in item:
                visit(child, depth + 1)
        else:
            if type(item) not in (str, int, float, bool, type(None)):
                raise ResearchError('unsupported_value')
            if type(item) is str and (len(item) > 65536 or (not item.isascii() and any(0xD800 <= ord(char) <= 0xDFFF for char in item))):
                raise ResearchError('invalid_text')
            if type(item) is int and abs(item) > MAX_COUNTER:
                raise ResearchError('integer_limit')
            if type(item) is float and not math.isfinite(item):
                raise ResearchError('nonfinite_value')
            # Primitive lengths are exact; avoid constructing a JSONEncoder for
            # every key, counter and flag before serializing the complete value.
            if type(item) is str:
                size = len(json.encoder.encode_basestring_ascii(item))
            elif type(item) is int:
                size = len(str(item))
            elif type(item) is bool:
                size = 4 if item else 5
            elif item is None:
                size = 4
            else:
                # Preserve the standard JSON float representation, including -0.0.
                size = len(json.dumps(item, ensure_ascii=True, allow_nan=False))
            remaining -= size
        if remaining < 0:
            raise ResearchError('encoded_byte_limit')

    visit(value)
    try:
        encoded = json.dumps(plain(value), sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')
    except (TypeError, ValueError, RecursionError):
        raise ResearchError('invalid_json_value') from None
    if len(encoded) > max_bytes:
        raise ResearchError('encoded_byte_limit')
    return encoded


def parse_json(data: bytes, *, max_bytes: int=MAX_JSON_BYTES) -> Any:
    if type(data) is not bytes or type(max_bytes) is not int or not 1 <= max_bytes <= MAX_JSON_BYTES or len(data) > max_bytes:
        raise ResearchError('input_byte_limit')

    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ResearchError('duplicate_key')
            result[key] = value
        return result

    def constant(_):
        raise ResearchError('nonfinite_value')

    def integer(text):
        if len(text) > 40:
            raise ResearchError('integer_limit')
        number = int(text)
        if abs(number) > MAX_COUNTER:
            raise ResearchError('integer_limit')
        return number

    try:
        result = json.loads(data.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant, parse_int=integer)
    except (UnicodeError, ValueError, RecursionError) as error:
        if isinstance(error, ResearchError):
            raise
        raise ResearchError('invalid_json') from None
    canonical_json(result, max_bytes=max_bytes)
    return result


def exact(value: Any, keys) -> None:
    if type(value) is not dict or set(value) != set(keys):
        raise ResearchError('invalid_fields')


def uint(value: Any, *, nullable=False) -> None:
    if value is None and nullable:
        return
    if type(value) is not int or not 0 <= value <= MAX_COUNTER:
        raise ResearchError('invalid_counter')


def text(value: Any, *, nullable=False, limit=1024) -> None:
    if value is None and nullable:
        return
    if type(value) is not str or not 1 <= len(value) <= limit:
        raise ResearchError('invalid_text')


def digest(value: Any, *, nullable=False) -> None:
    if value is None and nullable:
        return
    if type(value) is not str or HEX.fullmatch(value) is None:
        raise ResearchError('invalid_digest')


def identifier(value):
    try:
        if type(value) is not str or str(uuid.UUID(value)) != value:
            raise ValueError
    except (ValueError, AttributeError):
        raise ResearchError('invalid_identity') from None


def configuration_fingerprint(configuration: Any) -> str | None:
    if configuration is None:
        return None
    exact(configuration, ('engine', 'parameters'))
    engine, parameters = configuration['engine'], configuration['parameters']
    if engine not in KINDS or type(parameters) is not dict:
        raise ResearchError('invalid_configuration')
    try:
        if engine == 'fault':
            from .fault_models import FaultCampaign
            from .replay_models import ReplayConfig
            from .capture_models import ReaderLimits
            fault_parameters = parameters.copy()
            replay_parameters = fault_parameters.pop('replay_config', None)
            FaultCampaign.from_dict(fault_parameters)
            if replay_parameters is not None:
                if type(replay_parameters) is not dict:
                    raise ValueError
                replay_parameters = replay_parameters.copy()
                if 'reader_limits' in replay_parameters:
                    replay_parameters['reader_limits'] = ReaderLimits(**replay_parameters['reader_limits'])
                ReplayConfig(**replay_parameters)
        elif engine == 'replay':
            from .replay_models import ReplayConfig
            from .capture_models import ReaderLimits
            copied = parameters.copy()
            if 'reader_limits' in copied:
                copied['reader_limits'] = ReaderLimits(**copied['reader_limits'])
            ReplayConfig(**copied)
        elif engine == 'diagnostic':
            from .diagnostic_models import DiagnosticConfig
            DiagnosticConfig(**parameters)
        elif engine == 'acquisition':
            from .config import ClientConfig
            allowed = {'backend', 'profile', 'rate', 'warmup_rate', 'timeout', 'threshold', 'boot_wait', 'board_profile'}
            if not set(parameters) <= allowed:
                raise ValueError
            ClientConfig(**parameters)
        elif parameters:
            raise ValueError
    except (TypeError, ValueError):
        raise ResearchError('invalid_configuration') from None
    equivalence = plain(configuration)
    equivalence['parameters'].pop('campaign_id', None)
    return hashlib.sha256(b'PulseBridge-experiment-config-v1\0' + canonical_json(equivalence)).hexdigest()


def logical_fingerprint(data: dict[str, Any]) -> str:
    findings = []
    for finding in data['diagnostics']['findings']:
        normalized = {key: value for key, value in finding.items() if key not in ('finding_id', 'first_ns', 'last_ns')}
        if normalized.get('source_id') == data['experiment_id']:
            normalized.pop('source_id')
        normalized['identities'] = [pair for pair in normalized.get('identities', []) if pair[0] not in ('campaign_id', 'spec_sha256')]
        findings.append(normalized)
    basis = {name: data[name] for name in ('kind', 'source', 'configuration_sha256', 'source_counts', 'output_counts', 'execution', 'output')}
    basis['diagnostics'] = findings
    return hashlib.sha256(b'PulseBridge-experiment-logical-v1\0' + canonical_json(basis)).hexdigest()


def validate_result(data: dict[str, Any]) -> None:
    exact(data, RESULT_FIELDS)
    if type(data['schema_version']) is not int or data['schema_version'] != 1:
        raise ResearchError('unsupported_schema')
    identifier(data['result_id']); identifier(data['experiment_id'])
    if data['kind'] not in KINDS:
        raise ResearchError('unsupported_kind')
    source = data['source']; exact(source, SOURCE_FIELDS)
    for key in ('sha256', 'configuration_digest'):
        digest(source[key], nullable=True)
    if source['capture_id'] is not None:
        identifier(source['capture_id'])
    for key in ('session_id', 'workload_id'):
        text(source[key], nullable=True)
    for key in ('generation', 'records'):
        uint(source[key], nullable=True)
    if source['mode'] not in ('decoded', 'observation') or source['protocol_version'] not in (3, None) or source['protocol_version'] is not None and type(source['protocol_version']) is not int:
        raise ResearchError('invalid_source')
    if source['clock_domain'] not in ('capture_logical_ns', 'host_monotonic', 'logical') or source['device_provenance'] not in ('unavailable', 'simulated', 'live', 'historical', 'imported'):
        raise ResearchError('invalid_source')
    if data['configuration_sha256'] != configuration_fingerprint(data['configuration']):
        raise ResearchError('configuration_digest_mismatch')
    for name, names in (('source_counts', SOURCE_COUNTS), ('output_counts', OUTPUT_COUNTS)):
        exact(data[name], names)
        for value in data[name].values():
            uint(value, nullable=True)
    src, out = data['source_counts'], data['output_counts']
    if all(value is not None for value in src.values()) and src['eligible'] != sum(src[key] for key in SOURCE_COUNTS[1:]):
        raise ResearchError('source_accounting')
    if all(out[key] is not None for key in ('admitted', 'delivered', 'discarded', 'pending')) and out['admitted'] != out['delivered'] + out['discarded'] + out['pending']:
        raise ResearchError('output_accounting')
    if all(out[key] is not None for key in ('eligible', 'not_executed', 'admitted')) and out['eligible'] != out['not_executed'] + out['admitted']:
        raise ResearchError('output_accounting')
    if out['duplicates'] is not None and out['admitted'] is not None and out['duplicates'] > out['admitted']:
        raise ResearchError('duplicate_accounting')
    execution = data['execution']; exact(execution, EXECUTION_FIELDS)
    if execution['state'] not in ('created', 'preparing', 'ready', 'running', 'paused', 'exhausted', 'completed', 'cancelled', 'failed', 'closed', 'observed', 'verified', 'incomplete'):
        raise ResearchError('invalid_state')
    for key in ('complete', 'exhausted', 'cleanup_complete'):
        if type(execution[key]) is not bool:
            raise ResearchError('invalid_completion')
    for key in ('primary_error', 'shutdown_error', 'cleanup_error'):
        if execution[key] is not None and (type(execution[key]) is not str or re.fullmatch('[a-z0-9_]{1,64}', execution[key]) is None):
            raise ResearchError('invalid_error_code')
    if execution['complete'] and data['kind'] in ('replay', 'fault') and execution['state'] not in ('completed', 'closed'):
        raise ResearchError('false_completion_state')
    if source['records'] is not None and src['eligible'] is not None and source['records'] != src['eligible']:
        raise ResearchError('source_provenance_accounting')
    output = data['output']; exact(output, ('sha256', 'observed', 'complete'))
    digest(output['sha256'], nullable=True); uint(output['observed'])
    if type(output['complete']) is not bool or out['delivered'] is not None and output['observed'] > out['delivered']:
        raise ResearchError('invalid_output_observation')
    if data['kind'] in ('replay', 'fault'):
        if source['sha256'] is None or source['capture_id'] is None or data['configuration'] is not None and data['configuration']['engine'] != data['kind']:
            raise ResearchError('missing_experiment_provenance')
        if execution['complete'] and (not execution['exhausted'] or out['pending'] != 0 or out['discarded'] != 0 or src['unvisited'] != 0 or any(execution[key] is not None for key in ('primary_error', 'shutdown_error', 'cleanup_error'))):
            raise ResearchError('false_completion')
        if output['complete'] and (not execution['complete'] or output['observed'] != out['delivered'] or output['sha256'] is None):
            raise ResearchError('false_output_completion')
        if execution['complete'] and data['kind'] == 'fault' and data['configuration'] is not None:
            copies = data['configuration']['parameters'].get('extra_copies', 1)
            if out['eligible'] != src['unmodified'] + src['altered'] + src['duplicated'] * (copies + 1) or out['duplicates'] != src['duplicated'] * copies:
                raise ResearchError('fault_population_accounting')
    diagnostics = data['diagnostics']; exact(diagnostics, ('findings', 'accounting', 'fingerprint'))
    digest(diagnostics['fingerprint'], nullable=True)
    if type(diagnostics['findings']) is not list or len(diagnostics['findings']) > 32 or type(diagnostics['accounting']) is not dict:
        raise ResearchError('diagnostic_limit')
    from .diagnostic_models import DiagnosticFinding, DiagnosticSnapshot
    try:
        for finding in diagnostics['findings']:
            exact(finding, [field.name for field in fields(DiagnosticFinding)])
            DiagnosticFinding(**finding)
        allowed = {field.name for field in fields(DiagnosticSnapshot)} - {'findings', 'fingerprint'}
        if not set(diagnostics['accounting']) <= allowed:
            raise ResearchError('invalid_diagnostic_accounting')
        for value in diagnostics['accounting'].values():
            uint(value)
    except (TypeError, ValueError):
        raise ResearchError('invalid_diagnostics') from None
    if 'retained' in diagnostics['accounting'] and diagnostics['accounting']['retained'] != len(diagnostics['findings']):
        raise ResearchError('diagnostic_retention_accounting')
    if type(data['measurements']) is not dict or len(data['measurements']) > 16:
        raise ResearchError('measurement_limit')
    for name, metric in data['measurements'].items():
        text(name, limit=64); exact(metric, ('value', 'unit', 'population', 'clock_domain', 'samples'))
        for key in ('unit', 'population', 'clock_domain'):
            text(metric[key], limit=128)
        uint(metric['samples'], nullable=True)
        if metric['value'] is not None and type(metric['value']) not in (int, float):
            raise ResearchError('invalid_measurement')
    text(data['sdk_version'], limit=32)
    digest(data['logical_sha256'])
    if data['logical_sha256'] != logical_fingerprint(data):
        raise ResearchError('logical_digest_mismatch')
    canonical_json(data, max_bytes=MAX_RESULT_BYTES)


def _frozen(value: Any) -> Any:
    if type(value) is dict:
        return MappingProxyType({key: _frozen(item) for key, item in value.items()})
    if type(value) is list:
        return tuple(_frozen(item) for item in value)
    return value


@dataclass(frozen=True, slots=True)
class ExperimentResult:
    _data: Mapping[str, Any]

    def __post_init__(self):
        canonical_json(self._data, max_bytes=MAX_RESULT_BYTES)
        copied = plain(self._data)
        validate_result(copied)
        object.__setattr__(self, '_data', _frozen(copied))

    @classmethod
    def from_dict(cls, mapping: dict[str, Any]):
        if type(mapping) is not dict:
            raise ResearchError('invalid_result')
        return cls(mapping)

    @classmethod
    def create(cls, **values: Any):
        canonical_json(values, max_bytes=MAX_RESULT_BYTES)
        values = plain(values)
        values.setdefault('schema_version', 1)
        values.setdefault('result_id', str(uuid.uuid4()))
        values['configuration_sha256'] = configuration_fingerprint(values['configuration'])
        values['logical_sha256'] = logical_fingerprint(values)
        return cls(values)

    def to_dict(self) -> dict[str, Any]:
        return plain(self._data)

    @property
    def result_id(self):
        return self._data['result_id']

    @property
    def experiment_id(self):
        return self._data['experiment_id']

    @property
    def logical_sha256(self):
        return self._data['logical_sha256']

"""Closed local Studio exchanges; credentials are never evidence identities."""

from collections.abc import Mapping
from dataclasses import fields, is_dataclass
import math
from typing import Any, cast


class StudioError(ValueError):
    def __init__(self, code, status=400):
        self.code = code
        self.status = status
        super().__init__(code)


def json_value(value: Any):
    if value is None or type(value) in (bool, str):
        return value
    if type(value) is int:
        return str(value) if abs(value) > (1 << 53) - 1 else value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("nonfinite response")
        return value
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: json_value(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        if any(type(k) is not str for k in value):
            raise ValueError("response keys must be strings")
        return {k: json_value(v) for k, v in value.items()}
    if type(value) in (list, tuple, frozenset):
        sequence = cast(list | tuple | frozenset, value)
        return [
            json_value(v)
            for v in (sorted(sequence) if type(value) is frozenset else sequence)
        ]
    raise ValueError("unsupported response value")

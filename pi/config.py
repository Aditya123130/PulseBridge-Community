"""Immutable SDK options. Units are seconds and samples per second."""
from dataclasses import asdict, dataclass, fields
import math
import json
import os
from pathlib import Path
from collections.abc import Mapping
from typing import Any, Literal

from .errors import ConfigurationError
from .protocol import PROFILES


# Read by setup.py when building from source (docs/CAPTURE.md), never by the client.
# A user who exports it to build must still be able to run the installed package.
BUILD_ONLY_ENVIRONMENT = frozenset({"PULSEBRIDGE_BUILD_NATIVE"})

@dataclass(frozen=True)
class ClientConfig:
    """Explicit source selection; defaults preserve the compat CLI profile.

    None rates use profile defaults. Zero rates disable deliberate pacing.
    Construction performs validation only, with no I/O.
    """
    backend: Literal["serial", "simulator"] = "serial"
    port: str = "auto"
    profile: str = "compat"
    board_profile: int = 1
    timeout: float = .25
    rate: float | None = None
    warmup_rate: float | None = None
    threshold: float = 2.0
    boot_wait: float = 1.8

    def __post_init__(self) -> None:
        if self.backend not in ("serial", "simulator"):
            raise ConfigurationError("backend must be serial or simulator")
        if not isinstance(self.port, str) or not self.port.strip():
            raise ConfigurationError("port must be a nonempty string")
        if not isinstance(self.profile, str) or self.profile not in PROFILES:
            raise ConfigurationError("profile must be compat, demo, fast or turbo")
        if type(self.board_profile) is not int or not 1 <= self.board_profile <= 5:
            raise ConfigurationError("board_profile must be an integer from 1 to 5")
        defaults = PROFILES[self.profile]
        for name, value in (("rate", defaults[1]), ("warmup_rate", defaults[2])):
            if getattr(self, name) is None:
                object.__setattr__(self, name, value)
        for name, lower, upper in (
            ("timeout", .05, 2), ("rate", 0, 2000), ("warmup_rate", 0, 2000),
            ("threshold", .5, 10), ("boot_wait", 0, 5),
        ):
            value = getattr(self, name)
            if (type(value) not in (int, float) or not lower <= value <= upper
                    or not math.isfinite(value)):
                raise ConfigurationError(f"{name} must be finite and between {lower} and {upper}")

    @property
    def baud(self) -> int:
        """Baud associated with the selected wire profile."""
        return PROFILES[self.profile][0]


    def as_dict(self) -> dict[str, object]:
        """Return a detached JSON-compatible effective configuration."""
        result = asdict(self)
        result["baud"] = self.baud
        return result

    @classmethod
    def from_sources(
        cls, config_file: str | Path | None = None,
        environ: Mapping[str, str] | None = None,
        overrides: Mapping[str, object] | None = None,
    ) -> "ClientConfig":
        """Resolve defaults < JSON file < environment < explicit overrides.

        Environment names are PULSEBRIDGE_<UPPERCASE_FIELD>. Numeric fields
        use JSON numeric syntax. Build-time switches (BUILD_ONLY_ENVIRONMENT)
        are not configuration and are ignored; every other unknown
        PULSEBRIDGE_* name is refused. Null is accepted only for profile-derived
        rate fields. Every source is validated before later sources apply, so
        invalid lower-priority inputs are never hidden by an override.
        """
        allowed = {field.name for field in fields(cls)}
        # Input values are dynamically typed until the dataclass constructor
        # validates each field. Keep Any confined to this parsing boundary.
        values: dict[str, Any] = {}

        def merge(layer: Mapping[str, object]) -> None:
            if any(not isinstance(key, str) for key in layer):
                raise ConfigurationError("Configuration keys must be strings")
            unknown = set(layer) - allowed
            if unknown:
                raise ConfigurationError("Unknown configuration keys: " + ", ".join(sorted(unknown)))
            values.update(layer)
            try:
                cls(**values)
            except TypeError as exc:
                raise ConfigurationError("Invalid configuration structure") from exc

        def object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
            result: dict[str, object] = {}
            for key, value in pairs:
                if key in result:
                    raise ConfigurationError("Duplicate configuration key: " + key)
                result[key] = value
            return result

        if config_file is not None:
            try:
                with Path(config_file).open("r", encoding="utf-8") as stream:
                    content = stream.read(65537)
                if len(content) > 65536:
                    raise ConfigurationError("Configuration exceeds 65536 characters")
                layer = json.loads(content, object_pairs_hook=object_pairs)
            except (OSError, UnicodeError, ValueError, TypeError) as exc:
                raise ConfigurationError("Cannot read configuration file: " + str(exc)) from exc
            if not isinstance(layer, dict):
                raise ConfigurationError("Configuration file must contain a JSON object")
            merge(layer)

        env = os.environ if environ is None else environ
        if not isinstance(env, Mapping):
            raise ConfigurationError("environ must be a mapping of strings")
        layer = {}
        strings = {"backend", "port", "profile"}
        for name, raw in env.items():
            if not isinstance(name, str) or not isinstance(raw, str):
                raise ConfigurationError("Environment names and values must be strings")
            if not name.startswith("PULSEBRIDGE_") or name in BUILD_ONLY_ENVIRONMENT:
                continue
            key = name[len("PULSEBRIDGE_"):].lower()
            if key not in allowed:
                raise ConfigurationError("Unknown environment configuration: " + name)
            if key in strings:
                layer[key] = raw
            else:
                try:
                    layer[key] = json.loads(raw)
                except (TypeError, ValueError) as exc:
                    raise ConfigurationError("Invalid environment value for " + key) from exc
        merge(layer)
        if overrides is not None:
            if not isinstance(overrides, Mapping):
                raise ConfigurationError("overrides must be a mapping")
            merge(overrides)
        return cls(**values)

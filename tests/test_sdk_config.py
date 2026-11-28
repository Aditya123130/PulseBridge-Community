"""Typed SDK configuration validates before any device or filesystem work."""
import dataclasses
import math
import unittest
from pi.config import ClientConfig
from pi.errors import ConfigurationError


class SDKConfigTests(unittest.TestCase):
    def test_explicit_serial_default_and_profile_defaults(self):
        config = ClientConfig()
        self.assertEqual(config.backend, "serial")
        self.assertEqual(config.baud, 115200)
        self.assertEqual(config.rate, 20)
        self.assertEqual(ClientConfig(profile="fast").baud, 460800)

    def test_simulation_is_explicit(self):
        self.assertEqual(ClientConfig(backend="simulator").backend, "simulator")
        with self.assertRaises(ConfigurationError):
            ClientConfig(backend="automatic-fallback")

    def test_invalid_numeric_values_are_rejected(self):
        for name in ("timeout", "rate", "warmup_rate", "threshold", "boot_wait"):
            for value in (math.nan, math.inf, -1, True, "1", 10 ** 400):
                with self.subTest(name=name, value=value):
                    with self.assertRaises(ConfigurationError):
                        ClientConfig(**{name: value})

    def test_boundaries_and_profile_mismatch(self):
        self.assertEqual(ClientConfig(timeout=.05, rate=0, boot_wait=0).rate, 0)
        self.assertEqual(ClientConfig(timeout=2, rate=2000, boot_wait=5).timeout, 2)
        for changes in ({"timeout": 0}, {"rate": 2001}, {"board_profile": True},
                        {"board_profile": 6}, {"profile": "unknown"},
                        {"port": ""}, {"port": 1}):
            with self.subTest(changes=changes):
                with self.assertRaises(ConfigurationError):
                    ClientConfig(**changes)

    def test_configuration_is_immutable(self):
        config = ClientConfig()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            config.timeout = 1

    def test_source_precedence_preserves_explicit_zero(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"profile": "fast", "rate": 12, "timeout": .5}))
            config = ClientConfig.from_sources(path, {"PULSEBRIDGE_RATE": "25"}, {"rate": 0})
        self.assertEqual(config.rate, 0)
        self.assertEqual(config.timeout, .5)
        self.assertEqual(config.baud, 460800)

    def test_sources_reject_unknown_keys_and_invalid_environment(self):
        for overrides in ({"unknown": 1}, {"baud": 115200}, {1: "invalid"}):
            with self.subTest(overrides=overrides), self.assertRaises(ConfigurationError):
                ClientConfig.from_sources(environ={}, overrides=overrides)
        for value in ("nan", "inf", "false", "", "-1"):
            with self.subTest(value=value), self.assertRaises(ConfigurationError):
                ClientConfig.from_sources(environ={"PULSEBRIDGE_TIMEOUT": value})

    def test_invalid_lower_priority_values_are_not_silently_hidden(self):
        with self.assertRaises(ConfigurationError):
            ClientConfig.from_sources(environ={"PULSEBRIDGE_TIMEOUT": "bad"},
                                      overrides={"timeout": .5})

    def test_configuration_file_errors_are_structured(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            for content in ("[]", "{", '{"timeout": NaN}', '{"unknown":1}', '{"timeout":0.5,"timeout":1}'):
                path.write_text(content)
                with self.subTest(content=content), self.assertRaises(ConfigurationError):
                    ClientConfig.from_sources(path, {})
            with self.assertRaises(ConfigurationError):
                ClientConfig.from_sources(Path(tmp) / "missing.json", {})

    def test_effective_config_is_detached_and_serializable(self):
        import json
        config = ClientConfig()
        result = config.as_dict()
        result["rate"] = 0
        self.assertEqual(config.rate, 20)
        self.assertEqual(json.loads(json.dumps(config.as_dict()))["baud"], 115200)

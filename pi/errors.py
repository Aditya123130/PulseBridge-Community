"""Structured failures exposed by the Community SDK."""


class PulseBridgeError(Exception):
    """Base class for SDK failures."""


class ConfigurationError(PulseBridgeError, ValueError):
    """Configuration is invalid; no connection has been attempted."""


class InvalidStateError(PulseBridgeError):
    """The operation is unavailable in the current session state."""


class ConnectionError(PulseBridgeError):
    """A verified connection could not be established."""


class SampleTimeout(PulseBridgeError, TimeoutError):
    """No accepted sample was available before the deadline."""


class ShutdownError(PulseBridgeError):
    """Owned resources have not fully stopped; restart is prohibited."""

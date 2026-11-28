"""PulseBridge Community: public Protocol3 research toolkit."""
from .version import __version__

from .config import ClientConfig
from .session import Client
from .sdk_models import Sample, DeviceInfo, SessionStatus, Metrics, DiagnosticResult
from .adapters import Transport, SerialTransport, SimulatorTransport
from .errors import (PulseBridgeError, ConfigurationError, InvalidStateError,
                     ConnectionError, SampleTimeout, ShutdownError)

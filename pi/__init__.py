"""PulseBridge Community: public Protocol3 research toolkit."""
from .version import __version__

from .config import ClientConfig
from .session import Client
from .sdk_models import Sample, DeviceInfo, SessionStatus, Metrics, DiagnosticResult
from .adapters import Transport, SerialTransport, SimulatorTransport
from .errors import (PulseBridgeError, ConfigurationError, InvalidStateError,
                     ConnectionError, SampleTimeout, ShutdownError)

from .observability import (
    ObservabilitySnapshot, QueueObservation, TimingObservation, RateObservation,
    SampleMetricsObservation, StructuredEvent, EventSubscription,
    EventSubscriptionStatus, EventTimeout,
)

from .capture_models import (
    CaptureConfig, ReaderLimits, CaptureStatus, CaptureRecord, CaptureSummary,
    RecoveryReport, CaptureError, CaptureFormatError, CaptureIncompleteError,
    CaptureLimitError,
)
from .capture import CaptureHandle
from .capture_selection import capture_engines
from .native_session import session_engines
from .capture_format import CaptureReader, recover_capture

from .replay_models import (ReplayConfig, ReplayError, ReplayTimeout, ReplayEvent,
                            ReplayProvenance, ReplayStatus)
from .replay_source import ReplaySource
from .replay import ReplaySession
from .capture_models import CaptureCancelledError

from .fault_models import FaultCampaign, FaultError, FaultDecision, FaultEvent, FaultPlan, FaultStatus
from .faults import FaultSession

from .diagnostic_models import DiagnosticConfig, DiagnosticObservation, DiagnosticFinding, DiagnosticSnapshot
from .diagnostics import DiagnosticEngine
from .diagnostic_inputs import observe

from .research_models import ExperimentResult, ResearchError
from .experiment import execute_experiment, result_from_observation
from .comparison import compare_results, compare_captures
from .capture_tools import inspect_capture, export_records
from .evidence import build_bundle, verify_bundle, export_bundle
from .exports import write_export

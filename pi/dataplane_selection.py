"""Choice between the Python reference data plane and the optional native one.

The choice is made once, when an acquisition worker is constructed and before
any byte is read. A running session never changes data plane. The native data
plane produces the same samples, counters and events as the Python one; the
differential tests in tests/test_dataplane_native.py hold it to that.

Reasons for not using the native data plane are a finite set:
unsupported_platform, not_installed, load_failed, incompatible (as for the
capture engine), unsupported_protocol (legacy protocols 1 and 2),
ascii_profile (the compat profile), supplied_analyzer (the caller passed its own analyzer object) and
custom_analyzer (a subclass, or Analyzer.process replaced).
"""
from .engine import Analyzer
from .errors import ConfigurationError

_REFERENCE_PROCESS = Analyzer.process

DATA_PLANES = ('auto', 'python', 'native')


def check(choice):
    if type(choice) is not str or choice not in DATA_PLANES:
        raise ConfigurationError('data_plane must be auto, python or native')


def data_planes():
    """Report which data planes work here and which one "auto" selects for protocol 3."""
    from ._dataplane_native import ABI_VERSION, installed
    library, reason = installed()
    return dict(python=True, native=library is not None, auto='python' if library is None else 'native',
                native_unavailable=reason, native_interface=ABI_VERSION)


def select(choice, protocol, binary=True):
    """Return (library or None, fallback reason or None). "native" never falls back."""
    check(choice)
    if choice == 'python':
        return None, None
    reason = None
    library = None
    if protocol != '3':
        reason = 'unsupported_protocol'
    elif not binary:
        reason = 'ascii_profile'
    else:
        from ._dataplane_native import installed
        library, reason = installed()
    if library is None and choice == 'native':
        raise ConfigurationError('native data plane is unavailable: ' + str(reason))
    return library, reason


def custom_analyzer(analyzer):
    """None for the reference Analyzer, else "custom_analyzer"."""
    if (type(analyzer) is Analyzer and Analyzer.process is _REFERENCE_PROCESS
            and "process" not in vars(analyzer)):
        return None
    return "custom_analyzer"

"""Choice between the Python capture engine and the optional native one.

The choice is made once, before the output file exists. A running capture never
changes engine, and a failure inside either engine is reported, not retried.
"""
from .capture_models import CaptureError

CAPTURE_ENGINES = ('auto', 'python', 'native')


def _check(engine):
    if type(engine) is not str or engine not in CAPTURE_ENGINES:
        raise ValueError('engine must be auto, python or native')


def capture_engines():
    """Report which engines work here and which one "auto" selects.

    native_unavailable is null, or why the native engine cannot be used:
    unsupported_platform, not_installed, load_failed or incompatible.
    """
    from ._capture_native import ABI_VERSION, installed
    library, reason = installed()
    return dict(python=True, native=library is not None, auto='python' if library is None else 'native',
                native_unavailable=reason, native_interface=ABI_VERSION)


def open_capture(path, *, session_id, generation, config=None, engine='auto', created=None):
    """Create the selected engine's handle. Only unavailability leads to a fallback.

    The list created gets the handle as soon as a writer may run, so that a caller who is
    interrupted before the return can still stop it.
    """
    _check(engine)
    from . import capture
    reason = None
    if engine != 'python':
        from ._capture_native import NativeCaptureHandle, installed
        library, reason = installed()
        if library is not None:
            return NativeCaptureHandle(library, path, session_id=session_id, generation=generation, config=config,
                                       _created=created)
        if engine == 'native':
            raise CaptureError('native capture engine is unavailable: ' + str(reason))
    handle = capture.CaptureHandle(path, session_id=session_id, generation=generation, config=config, _created=created)
    handle.engine_fallback = reason
    return handle

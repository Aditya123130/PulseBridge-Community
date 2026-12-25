"""Say which engines this Python really uses, and fail when they are not the expected ones.

    python tools/engine_check.py native   # after native/build.py --package
    python tools/engine_check.py python   # where no native library is installed

"native": every native library loads, is what "auto" selects, and is mapped into this process
after a short session with a recording; nothing fell back to Python. "python": no native library
is available, an explicit request for one is an error, and the same session works without it.
CI runs this before a suite, so that a suite cannot pass by testing other engines than it says.
"""
import argparse
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pi import CaptureReader, Client, ClientConfig, capture_engines, session_engines  # noqa: E402
from pi import dataplane_selection  # noqa: E402

LIBRARIES = ('capture', 'dataplane', 'runtime')


def session(engine):
    """Record a few samples of the software device; return what the capture used."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'check.jsonl'
        with Client(ClientConfig(backend='simulator', profile='fast'), engine=engine) as client:
            handle = client.start_capture(path)
            client.read_samples(8, 5, min_count=8)
            status = handle.stop()
        CaptureReader(path).verify()
        return dict(engine=handle.engine, fallback=handle.engine_fallback, complete=status.complete)


def refusal(engine):
    try:
        session(engine)
    except Exception as error:
        return f'{type(error).__name__}: {error}'
    return None


def mapped():
    maps = Path('/proc/self/maps')
    text = maps.read_text() if maps.exists() else ''
    return {name: f'libpulsebridge_{name}.so' in text for name in LIBRARIES}


def check(expected):
    plane, reason = dataplane_selection.select('auto', '3')
    report = dict(expected=expected, capture=capture_engines(), sessions=session_engines(),
                  data_plane=dict(engine='python' if plane is None else 'native', reason=reason), python_session=session('python'))
    problems = []
    native = expected == 'native'
    if not report['python_session']['complete'] or report['python_session']['engine'] != expected:
        problems.append(f'the capture of a Python session did not use the {expected} engine')
    if (report['capture']['auto'] == 'native') != native:
        problems.append('auto selects another capture engine')
    if report['sessions']['native'] != native:
        problems.append('the native session engine is ' + ('missing' if native else 'present'))
    if (reason is None) != native:
        problems.append('auto selects another data plane')
    if native and not problems:
        report['native_session'] = session('native')
        if report['native_session'] != dict(engine='native', fallback=None, complete=True):
            problems.append('the native session did not record with the native engine')
    elif not native:
        report['refusal'] = refusal('native')
        if report['refusal'] is None:
            problems.append('engine="native" worked without a native library')
    report['mapped'] = mapped()
    if native and not all(report['mapped'].values()):
        problems.append('a native library was not loaded')
    if not native and any(report['mapped'].values()):
        problems.append('a native library was loaded')
    return dict(report, problems=problems)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('expected', choices=('native', 'python'))
    report = check(parser.parse_args().expected)
    print(json.dumps(report, indent=2, default=str))
    return 1 if report['problems'] else 0


if __name__ == '__main__':
    sys.exit(main())

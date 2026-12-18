import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'tools' / 'capture_compatibility.py'

# A stand-in CLI: `record` writes the sample count to the file; `verify` reads it back,
# adding SKEW so a disagreeing reader can be simulated.
FAKE = textwrap.dedent('''\
    import json, sys
    VERSION, SKEW = {version!r}, {skew}
    args = sys.argv[1:]
    if args == ['--version']:
        print('PulseBridge Community ' + VERSION); sys.exit(0)
    value = lambda flag: args[args.index(flag) + 1]
    if args[:2] == ['capture', 'record']:
        n = int(value('--samples')); open(value('--output'), 'w').write(str(n))
        data = dict(state='complete', complete=True, written=n)
    else:
        n = int(open(value('--input')).read()) + SKEW
        data = dict(complete=True, integrity_verified=True, records=n)
    print(json.dumps(dict(data=data)))
''')


class CompatibilityToolTests(unittest.TestCase):
    def cli(self, directory, name, version, skew=0):
        path = Path(directory, name)
        path.write_text(f'#!{sys.executable}\n' + FAKE.format(version=version, skew=skew))
        path.chmod(0o755)
        return str(path)

    def run_tool(self, old, new):
        result = subprocess.run([sys.executable, str(TOOL), '--old-cli', old, '--new-cli', new, '--samples', '7'],
                                capture_output=True, text=True, timeout=120)
        return result.returncode, json.loads(result.stdout)

    @unittest.skipIf(os.name != 'posix', 'stand-in CLIs are executable scripts')
    def test_agreeing_versions_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, report = self.run_tool(self.cli(tmp, 'old', '8.3.0'), self.cli(tmp, 'new', '8.4.0'))
        self.assertEqual((code, report['passed'], report['failures']), (0, True, []))
        self.assertEqual([f['file'] for f in report['files']], ['new-python.jsonl', 'new-native.jsonl', 'old.jsonl'])
        self.assertEqual(report['files'][0]['verify_old']['records'], 7)

    @unittest.skipIf(os.name != 'posix', 'stand-in CLIs are executable scripts')
    def test_a_reader_counting_differently_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, report = self.run_tool(self.cli(tmp, 'old', '8.3.0', skew=-1), self.cli(tmp, 'new', '8.4.0'))
        self.assertEqual(code, 1)
        self.assertTrue(any('count different records' in f for f in report['failures']))

    @unittest.skipIf(os.name != 'posix', 'stand-in CLIs are executable scripts')
    def test_the_same_version_twice_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, report = self.run_tool(self.cli(tmp, 'old', '8.4.0'), self.cli(tmp, 'new', '8.4.0'))
        self.assertEqual(code, 1)
        self.assertTrue(any('same version' in f for f in report['failures']))


if __name__ == '__main__':
    unittest.main()

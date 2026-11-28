"""Native sanitizer configuration matrix; existing deterministic protocol cases."""
import importlib.util,os,pathlib,subprocess,tempfile,unittest,json
import argparse
parser=argparse.ArgumentParser(description="ASan/UBSan actual-sketch tests with native API shims; no target hardware.")
parser.add_argument("--out",type=pathlib.Path,required=True)
parser.add_argument("--profile",type=int,choices=range(1,6))
args=parser.parse_args()
ROOT=pathlib.Path(__file__).resolve().parents[1]
OUT=args.out.resolve()
OUT.mkdir(parents=True,exist_ok=True)
os.chdir(ROOT)
spec=importlib.util.spec_from_file_location('native_checks',ROOT/'tests/test_protocol_v3.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
suite=unittest.TestSuite()
for profile,chip in [(1,'ESP32'),(2,'ESP32S3'),(3,'ESP32C3'),(4,'ESP32S3'),(5,'ESP32C3')]:
 if args.profile is not None and args.profile != profile:continue
 def setup(cls,profile=profile,chip=chip):
  cls.temp=tempfile.TemporaryDirectory()
  cls.bin=pathlib.Path(cls.temp.name)/'native'
  cls.flags=['g++','-std=c++17','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-omit-frame-pointer','-fno-pie','-no-pie','-Itests/native',f'-DPB_BOARD_PROFILE={profile}',f'-DCONFIG_IDF_TARGET_{chip}=1']
  if profile>=4:cls.flags+=['-DARDUINO_USB_CDC_ON_BOOT=1','-DARDUINO_USB_MODE=1']
  cls.flags+=['tests/native_protocol.cpp','-o',str(cls.bin)]
  with (OUT/'sanitizer-profile-commands.jsonl').open('a') as f:f.write(json.dumps({'profile':profile,'compile':cls.flags})+'\n')
  subprocess.run(cls.flags,cwd=ROOT,check=True,capture_output=True,text=True)
 cls=type(f'SanitizedProfile{profile}',(module.NativeAgreementTests,),{'setUpClass':classmethod(setup)})
 for name in unittest.defaultTestLoader.getTestCaseNames(cls):
  if name not in ('test_all_explicit_profiles_native_shim_build','test_missing_and_mismatched_target_are_compile_errors'):
   suite.addTest(cls(name))
result=unittest.TextTestRunner(verbosity=2).run(suite)
(OUT/"results.json").write_text(json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),skips=len(result.skipped),compiler=subprocess.run(["g++","--version"],capture_output=True,text=True,check=True).stdout,hardware=False),indent=2))
raise SystemExit(not result.wasSuccessful())

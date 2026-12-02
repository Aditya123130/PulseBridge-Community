import unittest
import pi


class ResearchPublicAPITests(unittest.TestCase):
    def test_approved_closure_functions_are_public_sdk_exports(self):
        for name in ('ExperimentResult','ResearchError','execute_experiment','result_from_observation','compare_results','compare_captures','inspect_capture','export_records','build_bundle','verify_bundle','export_bundle','write_export'):
            with self.subTest(name=name):self.assertTrue(callable(getattr(pi,name,None)),name)


if __name__=='__main__':unittest.main()

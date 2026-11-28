"""Exercise runner selection, reporting and exit codes in tiny real subprocesses."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class TestRunnerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='emt-runner-fixture-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ('tools', 'src', 'service', 'tests'):
            (self.root / name).mkdir()
        runner = Path(__file__).resolve().parents[1] / 'tools/run_tests.py'
        shutil.copyfile(runner, self.root / 'tools/run_tests.py')
        (self.root / 'main.py').write_text('def exercise():\n    return 42\n')
        (self.root / 'service/main.py').write_text('')
        (self.root / 'tests/test_fixture.py').write_text(
            'import main, unittest\n'
            'class Fixture(unittest.TestCase):\n'
            '    def test_pass(self): self.assertEqual(main.exercise(), 42)\n'
            '    @unittest.skip("fixture skip")\n'
            '    def test_skip(self): pass\n')

    def run_runner(self, *args):
        report = self.root / 'report.json'
        result = subprocess.run([sys.executable, str(self.root / 'tools/run_tests.py'),
                                 '--report', str(report), *args], cwd=self.root,
                                capture_output=True, text=True, timeout=10,
                                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        return result, json.loads(report.read_text()) if report.exists() else None

    def test_default_runs_all_tests_and_reports_skips_durations_without_profile(self):
        result, report = self.run_runner()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report['tests_run'], 2)
        self.assertEqual(report['skipped'][0]['reason'], 'fixture skip')
        self.assertEqual(len(report['test_durations']), 2)
        self.assertFalse(report['function_profile_enabled'])
        self.assertIsNone(report['functions_executed'])
        self.assertEqual(report['modules'], {})

    def test_profile_and_selection_report_actual_executed_function(self):
        result, report = self.run_runner('--profile-functions', '--pattern', 'test_fixture.py', '-k', 'pass')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report['tests_run'], 1)
        self.assertEqual(report['skipped'], [])
        self.assertTrue(report['function_profile_enabled'])
        self.assertEqual(report['functions_executed'], 1)
        self.assertEqual(report['modules']['main.py']['executed'][0]['name'], 'exercise')

    def test_empty_selection_and_failing_test_return_nonzero(self):
        result, report = self.run_runner('-k', 'missing')
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(report)
        self.assertIn('No tests matched', result.stderr)
        (self.root / 'tests/test_fixture.py').write_text(
            'import unittest\nclass Fixture(unittest.TestCase):\n'
            '    def test_fail(self): self.fail("fixture failure")\n')
        result, report = self.run_runner()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(report['failures'], 1)
        self.assertEqual(report['tests_run'], 1)

"""Run offline tests in a temporary directory and report individual durations.

Use --pattern 'test_ui*.py' or -k name for focused checks. --profile-functions
also records function execution (not branch coverage), with profiling overhead.
"""
import argparse
import ast
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class TimedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.durations = []

    def startTest(self, test):
        self._test_started = time.monotonic()
        super().startTest(test)

    def stopTest(self, test):
        self.durations.append({'test': test.id(),
                               'seconds': round(time.monotonic() - self._test_started, 4)})
        super().stopTest(test)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, default=ROOT / 'docs/test-report.json')
    parser.add_argument('--pattern', default='test*.py', help='Discovery file pattern; default runs all tests')
    parser.add_argument('-k', action='append', default=[], help='Test name substring or wildcard; repeat to match any')
    parser.add_argument('--profile-functions', action='store_true', help='Enable the optional function call inventory')
    args = parser.parse_args()
    report_path = args.report.resolve()
    files = [ROOT / 'main.py', *sorted((ROOT / 'src').rglob('*.py')), ROOT / 'service/main.py']
    inventory = {}
    for file in files if args.profile_functions else ():
        tree = ast.parse(file.read_text(encoding='utf-8'))
        def visit(node, prefix=''):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    name = prefix + child.name
                    if not isinstance(child, ast.ClassDef):
                        first = min([child.lineno] + [d.lineno for d in child.decorator_list])
                        inventory[(str(file), first)] = (str(file.relative_to(ROOT)), name, child.lineno)
                    visit(child, name + '.')
                else:
                    visit(child, prefix)
        visit(tree)
    called = set()
    def profile(frame, event, arg):
        if event == 'call':
            key = (frame.f_code.co_filename, frame.f_code.co_firstlineno)
            if key in inventory: called.add(key)

    previous_cwd = Path.cwd()
    previous_profile = sys.getprofile()
    previous_env = {name: os.environ.get(name) for name in ('KIVY_HOME', 'KIVY_NO_ARGS', 'KCFG_GRAPHICS_MAXFPS')}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='emt-test-run-') as directory:
        os.environ.setdefault('KIVY_HOME', str(Path(directory) / 'kivy'))
        os.environ['KIVY_NO_ARGS'] = '1'
        # Keep real timers/events; only remove the render clock's per-tick sleep.
        os.environ['KCFG_GRAPHICS_MAXFPS'] = '0'
        os.chdir(directory)
        try:
            if args.profile_functions:
                sys.setprofile(profile)
            loader = unittest.TestLoader()
            if args.k:
                loader.testNamePatterns = [value if '*' in value else '*' + value + '*' for value in args.k]
            suite = loader.discover(str(ROOT / 'tests'), pattern=args.pattern)
            if not suite.countTestCases():
                parser.error('No tests matched; no validation was performed')
            result = unittest.TextTestRunner(stream=sys.__stderr__, verbosity=2,
                                            resultclass=TimedResult).run(suite)
        finally:
            sys.setprofile(previous_profile)
            os.chdir(previous_cwd)
            for name, value in previous_env.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
    modules = {}
    for key, (file, name, line) in inventory.items():
        entry = modules.setdefault(file, {'executed': [], 'unexecuted': []})
        entry['executed' if key in called else 'unexecuted'].append({'name': name, 'line': line})
    report = {
        'python': sys.version.split()[0], 'tests_run': result.testsRun,
        'failures': len(result.failures), 'errors': len(result.errors),
        'skipped': [{'test': str(t), 'reason': why} for t, why in result.skipped],
        'duration_seconds': round(time.monotonic() - started, 3),
        'selection': {'pattern': args.pattern, 'names': args.k},
        'test_durations': sorted(result.durations, key=lambda entry: -entry['seconds']),
        'function_profile_enabled': args.profile_functions,
        'functions_total': len(inventory) if args.profile_functions else None,
        'functions_executed': len(called) if args.profile_functions else None,
        'scope': 'Offline fixtures and loopback HTTPS; function execution, not branch coverage. Provider API and Android device not validated by this runner.',
        'modules': modules,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ('modules', 'test_durations')}, ensure_ascii=False))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())

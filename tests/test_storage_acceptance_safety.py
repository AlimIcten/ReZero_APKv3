"""A successful backup session must not hide a failed package backup."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class StorageAcceptanceSafetyTests(unittest.TestCase):
    def test_skipped_or_over_quota_package_never_reaches_data_clear(self):
        path = Path(__file__).resolve().parents[1] / 'artifacts/android-storage-20261029/host-runner.py'
        spec = importlib.util.spec_from_file_location('storage_acceptance_fixture', path)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        for failure in ('Backup is not allowed', 'Size quota exceeded'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                out = Path(directory)
                (out / 'seed-result.json').write_text('{"ok":true}')
                state = {'transport': 'original', 'scheduling': True}
                def adb(*args, **kwargs):
                    if args[:3] == ('shell', 'bmgr', 'backupnow'):
                        return ('Package ' + runner.PACKAGE + ' with result: ' + failure + '\n'
                                'Backup finished with result: Success\n').encode()
                    if args[:2] == ('exec-out', 'run-as'):
                        return b'runtime-fixture' * 1024
                    if args[:3] == ('shell', 'bmgr', 'transport'):
                        return runner.LOCAL.encode()
                    return b''
                with patch.object(runner, 'OUT', out), \
                     patch.object(runner, 'system_state', side_effect=[state,
                         {'transport': runner.LOCAL, 'scheduling': False}, state]), \
                     patch.object(runner, 'protected_snapshot', return_value={'ciphertext': 'same'}), \
                     patch.object(runner, 'adb', side_effect=adb) as calls, \
                     patch.object(runner, 'phase') as verify:
                    with self.assertRaisesRegex(RuntimeError, 'not successfully backed up'):
                        runner.restore()
                self.assertFalse(any(call.args[:3] == ('shell', 'pm', 'clear')
                                     for call in calls.call_args_list))
                verify.assert_not_called()
                self.assertIn(unittest.mock.call('shell', 'bmgr', 'transport', 'original'),
                              calls.call_args_list)
                self.assertIn(unittest.mock.call('shell', 'bmgr', 'scheduling', 'true'),
                              calls.call_args_list)
                result = json.loads((out / 'device-result.json').read_text())
                self.assertFalse(result['ok'])
                self.assertTrue(result['system_restored'])
                self.assertTrue(result['protected_hashes_unchanged'])

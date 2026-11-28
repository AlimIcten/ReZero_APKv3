"""BFU acceptance cannot pass on an unlocked or manual sample."""
import importlib.util
from pathlib import Path
import unittest


class BFUAcceptanceSafetyTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'artifacts/android-bfu-20261029/host-runner.py'
        spec = importlib.util.spec_from_file_location('bfu_acceptance_fixture', path)
        self.runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.runner)
        self.locked = {'phase': 'locked-boot', 'action': 'android.intent.action.LOCKED_BOOT_COMPLETED',
                       'user_unlocked_before': False, 'user_unlocked_after': False,
                       'ce_secret_readable': False, 'ce_write_succeeded': False,
                       'keyguard_secure': True, 'device_locked': True}
        self.locked['protected_components'] = {name: {
            'known': True, 'direct_boot_aware': False, 'available_in_current_user_state': False}
            for name in ('org.kivy.android.PythonActivity', self.runner.PROTECTED + '.ServiceEmtchecker',
                         'org.emt.background.UpdateCheckJobService',
                         'org.emt.background.TranslationForegroundService')}

    def test_locked_boot_requires_both_samples_locked_and_credential_access_denied(self):
        self.runner.validate_locked(self.locked)
        for name in ('user_unlocked_before', 'user_unlocked_after', 'ce_secret_readable',
                     'ce_write_succeeded', 'keyguard_secure', 'device_locked'):
            with self.subTest(field=name):
                with self.assertRaises(RuntimeError):
                    self.runner.validate_locked({**self.locked, name: not self.locked[name]})
                invalid = dict(self.locked); invalid.pop(name)
                with self.assertRaises(RuntimeError):
                    self.runner.validate_locked(invalid)
        for name in self.locked['protected_components']:
            changed = {**self.locked, 'protected_components': {
                **self.locked['protected_components'], name: {
                    'known': True, 'direct_boot_aware': False, 'available_in_current_user_state': True}}}
            with self.subTest(component=name), self.assertRaises(RuntimeError):
                self.runner.validate_locked(changed)
            missing = dict(self.locked['protected_components']); missing.pop(name)
            with self.subTest(missing_component=name), self.assertRaises(RuntimeError):
                self.runner.validate_locked({**self.locked, 'protected_components': missing})
            for field, value in (('known', False), ('direct_boot_aware', True)):
                invalid = {**self.locked, 'protected_components': {
                    **self.locked['protected_components'], name: {
                        **self.locked['protected_components'][name], field: value}}}
                with self.subTest(component=name, field=field), self.assertRaises(RuntimeError):
                    self.runner.validate_locked(invalid)

    def test_keystore_result_is_observation_and_cannot_substitute_for_locked_boot(self):
        for allowed in (True, False):
            self.runner.validate_locked({**self.locked, 'keystore_fixture_decrypt_ok': allowed})
        for changed in ({'phase': 'sample'}, {'action': 'org.emt.bfuacceptance.SAMPLE'},
                        {'action': 'android.intent.action.BOOT_COMPLETED'}):
            with self.subTest(changed=changed), self.assertRaises(RuntimeError):
                self.runner.validate_locked({**self.locked, **changed})

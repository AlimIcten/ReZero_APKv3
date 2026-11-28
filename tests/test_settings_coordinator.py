"""Durable settings rollback, real readers/writers and API budget ownership."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from src import config, rate_limiter, settings_coordinator as coordinator
from src.api_budget import APIBudget
from src.exceptions import APIBudgetError, ConfigValidationError, TranslationCancelledError


class SettingsCoordinatorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name, value in [('get_platform_paths', lambda: (self.root,) * 5),
                            ('_config', None), ('_config_root', None), ('_config_signature', None),
                            ('platform', 'linux')]:
            self.enter_patch(patch.object(config, name, value))
        self.enter_patch(patch.dict(os.environ, {'GEMINI_API_KEYS': '', 'GEMINI_API_MODELS': ''}))
        self.enter_patch(patch.object(rate_limiter, '_rate_limiter', None))
        self.settings = self.root / config.USER_SETTINGS_FILENAME
        self.models = self.root / config.USER_MODELS_FILENAME
        self.env_file = self.root / '.env'
        self.journal = self.root / coordinator._JOURNAL
        (self.root / 'config.json').write_text('{"glossary":{"enabled":false}}')

    def enter_patch(self, mock):
        value = mock.start()
        self.addCleanup(mock.stop)
        return value

    def assert_no_journal_or_temporary(self):
        self.assertFalse(self.journal.exists())
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_failed_config_reload_restores_key_file_environment_and_cached_config(self):
        self.assertTrue(config.save_user_api_key('old-fixture'))
        old = config.get_config()
        before = self.env_file.read_bytes()
        with patch.object(config.ConfigManager, 'load', side_effect=ConfigValidationError('fixture')):
            self.assertFalse(config.save_user_api_key('new-fixture'))
        self.assertEqual(self.env_file.read_bytes(), before)
        self.assertEqual(os.environ['GEMINI_API_KEYS'], 'old-fixture')
        self.assertIs(config._config, old)
        self.assertEqual(config.get_config().api_keys[0].key, 'old-fixture')
        self.assert_no_journal_or_temporary()

    def test_failed_model_reload_restores_order_environment_and_preserves_missing_file(self):
        old = config.get_config()
        with patch.object(config.ConfigManager, 'load', side_effect=ConfigValidationError('fixture')):
            self.assertFalse(config.save_user_models(['replacement']))
        self.assertFalse(self.models.exists())
        self.assertEqual(os.environ['GEMINI_API_MODELS'], '')
        self.assertIs(config._config, old)
        self.assert_no_journal_or_temporary()

    def test_failed_limiter_activation_rolls_back_files_config_and_policy_without_losing_usage(self):
        self.assertTrue(config.save_user_rpm(24))
        limiter = rate_limiter.get_rate_limiter()
        limiter.record_dispatch()
        budget = APIBudget(self.root)
        budget.reserve('fixture', 'model')
        old_settings, old_budget = self.settings.read_bytes(), budget.path.read_bytes()
        old_config = config._config
        old_policy = (limiter.rpm, limiter.min_delay, limiter._base_delay)
        old_usage = list(limiter._request_timestamps)
        def fail(*args):
            limiter.rpm = 99
            raise RuntimeError('activation failed')
        with patch.object(limiter, 'configure', side_effect=fail):
            self.assertFalse(config.save_user_rpm(30))
        self.assertEqual(self.settings.read_bytes(), old_settings)
        self.assertEqual(budget.path.read_bytes(), old_budget)
        self.assertIs(config._config, old_config)
        self.assertEqual((limiter.rpm, limiter.min_delay, limiter._base_delay), old_policy)
        self.assertEqual(list(limiter._request_timestamps), old_usage)
        self.assert_no_journal_or_temporary()

    def test_failed_budget_commit_rolls_back_settings_and_limiter(self):
        self.assertTrue(config.save_user_rpm(24))
        limiter = rate_limiter.get_rate_limiter()
        budget = APIBudget(self.root)
        settings_before, budget_before = self.settings.read_bytes(), budget.path.read_bytes()
        with patch('src.api_budget._atomic_write_json', side_effect=OSError('disk full')):
            self.assertFalse(config.save_user_rpm(30))
        self.assertEqual(self.settings.read_bytes(), settings_before)
        self.assertEqual(budget.path.read_bytes(), budget_before)
        self.assertEqual((limiter.rpm, limiter.min_delay), (24, 1.0))
        self.assert_no_journal_or_temporary()

    def test_recovery_failure_blocks_new_requests_until_restoration_succeeds(self):
        self.assertTrue(config.save_user_rpm(24))
        settings_before = self.settings.read_bytes()
        original = coordinator._write_bytes
        def fail_restore(target, content):
            if target == self.settings:
                raise OSError('disk full')
            return original(target, content)
        with patch.object(coordinator, '_write_bytes', side_effect=fail_restore), \
                patch('src.api_budget._atomic_write_json', side_effect=OSError('budget full')):
            self.assertFalse(config.save_user_rpm(30))
            self.assertTrue(self.journal.exists())
            with self.assertRaises(APIBudgetError):
                APIBudget(self.root).reserve('fixture', 'model')
            with self.assertRaises(ConfigValidationError):
                config.get_config()
        config.get_config()
        self.assertEqual(self.settings.read_bytes(), settings_before)
        self.assert_no_journal_or_temporary()

    def test_invalid_journal_is_never_treated_as_empty_config_or_budget(self):
        raw = b'{"version":1,"status":"prepared","before":{"../escape":null}}'
        self.journal.write_bytes(raw)
        for read in (config.get_config, config.load_user_settings):
            with self.assertRaises(ConfigValidationError): read()
        with self.assertRaises(APIBudgetError): APIBudget(self.root).reserve('fixture', 'model')
        self.assertEqual(self.journal.read_bytes(), raw)

    def test_stale_model_edit_is_rejected_and_corrupt_model_file_is_preserved(self):
        self.assertTrue(config.save_user_models(['first', 'second']))
        self.assertTrue(config.save_user_models(['second', 'first'], expected_models=['first', 'second']))
        self.assertFalse(config.save_user_models(['third'], expected_models=['first', 'second']))
        self.assertEqual(config.get_config().models, ['second', 'first'])
        self.models.write_text('{broken')
        self.assertFalse(config.save_user_models(['third']))
        self.assertEqual(self.models.read_text(), '{broken')
        with self.assertRaises(ConfigValidationError): config.get_config()

    def test_successful_key_save_preserves_unrelated_env_and_removes_duplicate_keys(self):
        self.env_file.write_text('# fixture\nCUSTOM_OPTION=keep\nGEMINI_API_KEYS=old\nGEMINI_API_KEYS = older\n')
        self.assertTrue(config.save_user_api_key(' new-first, new-second '))
        self.assertEqual([entry.key for entry in config.get_config().api_keys], ['new-first', 'new-second'])
        self.assertEqual(self.env_file.read_text().count('GEMINI_API_KEYS='), 1)
        self.assertIn('CUSTOM_OPTION=keep', self.env_file.read_text())
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)
        self.assert_no_journal_or_temporary()

    def test_control_characters_cannot_inject_env_entries(self):
        for key in ('fixture\nOTHER=value', 'fixture\rOTHER=value', 'fixture\x00'):
            self.assertFalse(config.save_user_api_key(key))
        self.assertFalse(self.env_file.exists())

    def test_key_readback_mismatch_does_not_publish_a_different_key(self):
        self.assertTrue(config.save_user_api_key('old-fixture'))
        before = self.env_file.read_bytes()
        with patch.object(config, '_load_env_file', side_effect=lambda path: os.environ.update(GEMINI_API_KEYS='wrong-fixture')):
            self.assertFalse(config.save_user_api_key('new-fixture'))
        self.assertEqual(self.env_file.read_bytes(), before)
        self.assertEqual(os.environ['GEMINI_API_KEYS'], 'old-fixture')
        self.assert_no_journal_or_temporary()

    def test_external_saved_settings_and_models_invalidate_cached_config(self):
        old = config.get_config()
        self.settings.write_text('{"rpm":30,"delay_between_requests":1.2}')
        self.models.write_text('["replacement"]')
        current = config.get_config()
        self.assertIsNot(current, old)
        self.assertEqual(current.rate_limit.rpm, 30)
        self.assertEqual(current.models, ['replacement'])
        self.assertEqual(old.rate_limit.rpm, 12)

    def test_thread_reader_waits_for_failed_publication_then_reads_old_settings(self):
        self.assertTrue(config.save_user_rpm(24))
        entered, release, reader_done = threading.Event(), threading.Event(), threading.Event()
        outcomes = {}
        def fail(*args):
            entered.set()
            if not release.wait(3): raise AssertionError('Reader fixture timed out')
            raise OSError('fixture')
        def read():
            outcomes['reader'] = config.get_config().rate_limit.rpm
            reader_done.set()
        with patch('src.rate_limiter.configure_rate_limiter', side_effect=fail):
            writer = threading.Thread(target=lambda: outcomes.update(writer=config.save_user_rpm(30)))
            writer.start()
            self.assertTrue(entered.wait(2))
            reader = threading.Thread(target=read); reader.start()
            try:
                self.assertFalse(reader_done.wait(0.05))
            finally:
                release.set(); writer.join(5); reader.join(5)
            self.assertFalse(writer.is_alive()); self.assertFalse(reader.is_alive())
        self.assertEqual(outcomes, {'writer': False, 'reader': 24})

    def test_commit_marker_failure_rolls_back_already_written_settings(self):
        self.assertTrue(config.save_user_rpm(24))
        before = self.settings.read_bytes()
        original = coordinator._write_journal
        def fail_commit(directory, journal):
            if journal['status'] == 'committed':
                raise OSError('marker write failed')
            return original(directory, journal)
        with patch.object(coordinator, '_write_journal', side_effect=fail_commit):
            self.assertFalse(config.save_user_rpm(30))
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertEqual(config.get_config().rate_limit.rpm, 24)
        self.assert_no_journal_or_temporary()

    def test_directory_sync_failure_after_commit_marker_rolls_back(self):
        self.assertTrue(config.save_user_rpm(24))
        before = self.settings.read_bytes()
        original = coordinator._write_journal
        failed = False
        def fail_once(directory, journal):
            nonlocal failed
            original(directory, journal)
            if journal['status'] == 'committed' and not failed:
                failed = True
                raise OSError('directory sync failed')
        with patch.object(coordinator, '_write_journal', side_effect=fail_once):
            self.assertFalse(config.save_user_rpm(30))
        self.assertTrue(failed)
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertEqual(config.get_config().rate_limit.rpm, 24)
        self.assert_no_journal_or_temporary()

    def test_failed_cleanup_after_commit_is_retried_without_rolling_back(self):
        recover = coordinator._recover
        def fail_cleanup(directory):
            if self.journal.exists() and json.loads(self.journal.read_bytes())['status'] == 'committed':
                raise ConfigValidationError('cleanup failed')
            return recover(directory)
        with patch.object(coordinator, '_recover', side_effect=fail_cleanup):
            self.assertTrue(config.save_user_rpm(30))
            self.assertTrue(self.journal.exists())
            with self.assertRaises(APIBudgetError): APIBudget(self.root).reserve('fixture', 'model')
        self.assertEqual(config.get_config().rate_limit.rpm, 30)
        self.assert_no_journal_or_temporary()

    def run_process(self, body):
        script = '''
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from src import config, settings_coordinator as coordinator
from src.api_budget import APIBudget
root = Path(sys.argv[2])
config.get_platform_paths = lambda: (root,) * 5
config.platform = 'linux'
''' + body
        return subprocess.run([sys.executable, '-c', script, str(Path(__file__).resolve().parents[1]), str(self.root)],
                              cwd=self.root, capture_output=True, timeout=15)

    def test_process_death_after_settings_write_recovers_before_budget_reservation(self):
        self.assertTrue(config.save_user_rpm(24))
        budget = APIBudget(self.root, clock=lambda: 1793059200)
        attempt, _, _ = budget.reserve('fixture', 'model', 1, 1)
        self.assertIsNotNone(attempt)
        before = self.settings.read_bytes()
        process = self.run_process('''
write = config._atomic_write_json
def crash(target, data):
    write(target, data)
    if target.name == 'user_settings.json': os._exit(17)
config._atomic_write_json = crash
config.save_user_rpm(30)
''')
        self.assertEqual(process.returncode, 17, process.stderr)
        self.assertTrue(self.journal.exists())
        self.assertNotEqual(self.settings.read_bytes(), before)
        self.assertEqual(self.journal.stat().st_mode & 0o777, 0o600)
        self.assertTrue(budget.reserve('fixture', 'model', 1, 1)[2])
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertEqual(budget.stats(['fixture'])['unknown'], 1)
        self.assert_no_journal_or_temporary()

    def test_process_death_after_commit_keeps_new_settings_and_budget(self):
        self.assertTrue(config.save_user_rpm(24))
        process = self.run_process('''
recover = coordinator._recover
def crash_after_commit(directory):
    target = directory / coordinator._JOURNAL
    if target.exists() and json.loads(target.read_bytes())['status'] == 'committed': os._exit(18)
    return recover(directory)
coordinator._recover = crash_after_commit
config.save_user_rpm(30)
''')
        self.assertEqual(process.returncode, 18, process.stderr)
        self.assertTrue(self.journal.exists())
        self.assertEqual(config.get_config().rate_limit.rpm, 30)
        self.assertEqual(json.loads(APIBudget(self.root).path.read_text())['policy']['rpm'], 30)
        self.assert_no_journal_or_temporary()

    def test_api_reservation_cannot_enter_another_process_partial_settings_publication(self):
        import time
        self.assertTrue(config.save_user_rpm(24))
        script = '''
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from src import config
root = Path(sys.argv[2])
config.get_platform_paths = lambda: (root,) * 5
configure = __import__('src.rate_limiter', fromlist=['configure_rate_limiter'])
original = configure.configure_rate_limiter
def paused(cfg):
    (root / 'writer-ready').touch()
    sys.stdin.read(1)
    return original(cfg)
configure.configure_rate_limiter = paused
assert config.save_user_rpm(30)
'''
        process = subprocess.Popen([sys.executable, '-c', script,
                                    str(Path(__file__).resolve().parents[1]), str(self.root)],
                                   cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE, text=True)
        def cleanup():
            if process.poll() is None: process.kill()
            process.communicate(timeout=5)
        self.addCleanup(cleanup)
        deadline = time.monotonic() + 5
        while not (self.root / 'writer-ready').exists():
            if process.poll() is not None: self.fail(process.communicate()[1])
            if time.monotonic() > deadline: self.fail('Writer did not become ready')
            time.sleep(0.01)
        # The settings file is already new while its policy is still old.
        self.assertEqual(json.loads(self.settings.read_text())['rpm'], 30)
        budget = APIBudget(self.root)
        ledger = budget.path.read_bytes()
        cancel = threading.Event()
        timer = threading.Timer(0.1, cancel.set); timer.start()
        try:
            with self.assertRaises(TranslationCancelledError):
                budget.reserve('fixture', 'model', cancel_event=cancel)
        finally:
            timer.join(2)
            process.stdin.write('x'); process.stdin.flush()
        _, errors = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 0, errors)
        old = json.loads(ledger); new = json.loads(budget.path.read_text())
        old['policy'] = {'rpm': 30, 'delay': 0.8}
        self.assertEqual(new, old)
        self.assertEqual(config.get_config().rate_limit.rpm, 30)

    def test_android_secret_is_restored_if_config_publication_fails(self):
        target = self.root / 'gemini_api_key.enc'
        target.write_bytes(b'old-encrypted-fixture')
        def save(*args):
            target.write_bytes(b'new-encrypted-fixture')
            return True
        with patch.object(config, 'platform', 'android'), \
                patch.object(config, 'save_android_secret', side_effect=save), \
                patch.object(config, 'load_android_secret', return_value='new-fixture'), \
                patch.object(config.ConfigManager, 'load', side_effect=ConfigValidationError('fixture')):
            self.assertFalse(config.save_user_api_key('new-fixture'))
        self.assertEqual(target.read_bytes(), b'old-encrypted-fixture')
        self.assertEqual(os.environ['GEMINI_API_KEYS'], '')
        self.assert_no_journal_or_temporary()

    def test_service_stops_when_settings_recovery_fails_before_any_request(self):
        from unittest.mock import Mock
        from service.main import run_ephemeral_check_service
        background = Mock()
        with patch('service.main.get_background_manager', return_value=background), \
                patch('service.main.load_user_settings', side_effect=ConfigValidationError('recovery failed')), \
                patch('service.main.check_for_new_chapters') as request:
            run_ephemeral_check_service()
        request.assert_not_called()
        background.schedule_update_check_alarm.assert_not_called()
        background.stop_ephemeral_service.assert_called_once()

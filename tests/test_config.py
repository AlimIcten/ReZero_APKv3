"""Configuration validation and real settings-writer contention, offline."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from src import config
from src.exceptions import ConfigValidationError


class ConfigTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for target, value in (
            ('src.config.get_platform_paths', lambda: (self.root,) * 5),
            ('src.config._load_env_file', lambda path: None),
            ('src.config.platform', 'linux'), ('src.config._config', None),
            ('src.rate_limiter._rate_limiter', None),
        ):
            mock = patch(target, value); mock.start(); self.addCleanup(mock.stop)
        mock = patch.dict(os.environ, {'GEMINI_API_KEYS': '', 'GEMINI_API_MODELS': ''})
        mock.start(); self.addCleanup(mock.stop)
        self.settings = self.root / config.USER_SETTINGS_FILENAME
        self.config_path = self.root / 'config.json'

    def load(self, data):
        self.config_path.write_text(json.dumps(data))
        return config.ConfigManager(str(self.config_path)).load()

    def test_invalid_roots_and_sections_report_field(self):
        for value in ([], None, 'text', 1):
            with self.subTest(root=value), self.assertRaisesRegex(ConfigValidationError, 'config'):
                self.load(value)
        for section in ('source_settings', 'rate_limit', 'scraping', 'output', 'glossary'):
            for value in ([], None, 'text', 1):
                with self.subTest(section=section, value=value), self.assertRaisesRegex(ConfigValidationError, section):
                    self.load({section: value})

    def test_invalid_fields_report_name_without_python_type_errors(self):
        cases = [
            ('rate_limit', 'rpm', value) for value in (0, -1, 121, True, [], 'bad', 1.5)
        ] + [
            ('rate_limit', 'delay_between_requests', value)
            for value in (-1, 'nan', float('inf'), True, {})
        ] + [
            ('source_settings', 'default_source', 'unknown'),
            ('source_settings', 'auto_fallback', 'false'),
            ('source_settings', 'wct_base_url', []),
            ('output', 'epub_dir', None), ('output', 'checkpoint_dir', ''),
            ('output', 'log_dir', 'bad\x00path'),
            ('scraping', 'max_retries', 0), ('scraping', 'delay_between_pages', -1),
            ('glossary', 'path', []), ('glossary', 'enabled', 1),
        ]
        for section, key, value in cases:
            with self.subTest(field=f'{section}.{key}', value=value):
                with self.assertRaisesRegex(ConfigValidationError, f'{section}.{key}'):
                    self.load({section: {key: value}})

    def test_numeric_strings_defaults_and_model_order_are_preserved(self):
        self.settings.write_text('{"rpm":"24","delay_between_requests":"1.5"}')
        cfg = self.load({'rate_limit': {'rpm': 12}, 'source_settings': {'default_source': ' WCT '},
                         'models': ['first', 'second', 'first']})
        self.assertEqual(cfg.rate_limit.rpm, 24)
        self.assertEqual(cfg.rate_limit.delay_between_requests, 1.5)
        self.assertEqual(cfg.source.default_source, 'wct')
        self.assertEqual(cfg.models, ['first', 'second'])
        self.assertEqual(cfg.output.epub_dir, str(self.root))
        self.assertTrue(cfg.glossary.enabled)

    def test_bad_models_and_api_key_shapes_do_not_expose_values(self):
        secret = 'fixture-secret-never-display'
        for data in ({'models': 'first'}, {'models': [None]}, {'api_keys': secret},
                     {'api_keys': [secret]}, {'api_keys': [{'key': [secret]}]},
                     {'api_keys': [{'key': secret, 'models': 'first'}]}):
            with self.subTest(fields=list(data)):
                with self.assertRaises(ConfigValidationError) as caught:
                    self.load(data)
                self.assertNotIn(secret, str(caught.exception))

    def test_bad_saved_rpm_reports_user_settings_field(self):
        self.settings.write_text('{"rpm":true}')
        with self.assertRaisesRegex(ConfigValidationError, 'user_settings.rpm'):
            self.load({})

    def test_corrupt_existing_settings_are_not_overwritten(self):
        for raw in ('{bad', '[]', 'null', '{"rpm":"bad","custom":42}'):
            with self.subTest(raw=raw):
                self.settings.write_text(raw)
                self.assertFalse(config.save_user_setting('another', True))
                self.assertFalse(config.save_user_rpm(24))
                self.assertEqual(self.settings.read_text(), raw)

    def test_invalid_rpm_input_returns_false_and_keeps_settings(self):
        self.settings.write_text('{"custom":42}')
        for value in ('bad', None, True, float('nan'), float('inf'), [], 1.5):
            with self.subTest(value=value):
                self.assertFalse(config.save_user_rpm(value))
                self.assertEqual(json.loads(self.settings.read_text()), {'custom': 42})

    def test_saved_rpm_updates_existing_translator_without_clearing_usage(self):
        import asyncio
        from src.translator import create_translator
        cfg = self.load({'glossary': {'enabled': False}})
        translator = create_translator(cfg)
        limiter = translator.rate_limiter
        asyncio.run(limiter.acquire())
        history = list(limiter._request_timestamps)
        self.assertTrue(config.save_user_rpm(24))
        self.assertIs(create_translator(config.get_config()).rate_limiter, limiter)
        self.assertEqual(limiter.rpm, 24)
        self.assertEqual(limiter.min_delay, 1.0)
        self.assertEqual(list(limiter._request_timestamps), history)
        self.assertEqual(limiter.get_remaining_rpm(), 23)

    def test_failed_rpm_write_keeps_existing_translator_policy_and_usage(self):
        import asyncio
        from src.translator import create_translator
        cfg = self.load({'glossary': {'enabled': False}})
        translator = create_translator(cfg)
        limiter = translator.rate_limiter
        asyncio.run(limiter.acquire())
        before = (limiter.rpm, limiter.min_delay, list(limiter._request_timestamps))
        with patch('src.config.os.replace', side_effect=OSError('disk full')):
            self.assertFalse(config.save_user_rpm(24))
        self.assertEqual((limiter.rpm, limiter.min_delay, list(limiter._request_timestamps)), before)
        self.assertFalse(self.settings.exists())

    def test_atomic_failure_keeps_settings_and_releases_lock(self):
        self.settings.write_text('{"custom":42}')
        with patch('src.config.os.replace', side_effect=OSError('disk full')):
            self.assertFalse(config.save_user_setting('another', True))
        self.assertEqual(json.loads(self.settings.read_text()), {'custom': 42})
        self.assertFalse(list(self.root.glob('*.tmp')))
        self.assertTrue(config.save_user_setting('another', True))
        self.assertEqual(config.load_user_settings(), {'custom': 42, 'another': True})

    def test_nonfinite_json_value_does_not_replace_valid_settings(self):
        self.settings.write_text('{"custom":42}')
        self.assertFalse(config.save_user_setting('unknown', float('nan')))
        self.assertEqual(config.load_user_settings(), {'custom': 42})

    def test_model_save_rejects_wrong_types_without_replacing_order(self):
        self.assertTrue(config.save_user_models(['first', 'second', 'first']))
        target = self.root / config.USER_MODELS_FILENAME
        for value in ('first', [None], [42], []):
            self.assertFalse(config.save_user_models(value))
            self.assertEqual(json.loads(target.read_text()), ['first', 'second'])

    @unittest.skipIf(config.fcntl is None, 'POSIX file locks required')
    def test_lock_timeout_and_unsupported_platform_do_not_write(self):
        self.settings.write_text('{"custom":42}')
        with config._settings_write_lock(self.settings), patch.object(config, 'SETTINGS_LOCK_TIMEOUT', 0.05):
            self.assertFalse(config.save_user_setting('another', True))
        with patch.object(config, 'fcntl', None):
            self.assertFalse(config.save_user_setting('another', True))
        self.assertEqual(config.load_user_settings(), {'custom': 42})

    @unittest.skipIf(config.fcntl is None, 'POSIX file locks required')
    def test_real_threads_preserve_independent_settings(self):
        self.settings.write_text('{"custom":42}')
        barrier = threading.Barrier(2)
        results = []
        def save(key):
            barrier.wait(timeout=5)
            results.append(config.save_user_setting(key, True))
        threads = [threading.Thread(target=save, args=(key,), daemon=True) for key in ('first', 'second')]
        for thread in threads: thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(results, [True, True])
        self.assertEqual(config.load_user_settings(), {'custom': 42, 'first': True, 'second': True})

    @unittest.skipIf(config.fcntl is None, 'POSIX file locks required')
    def test_real_process_rpm_and_service_updates_are_both_preserved(self):
        self.settings.write_text('{"custom":42}')
        script = r'''
from pathlib import Path
import sys
import time
sys.path.insert(0, sys.argv[1])
from src import config
root, mode = Path(sys.argv[2]), sys.argv[3]
config.get_platform_paths = lambda: (root,) * 5
write = config._atomic_write_json
def slow_write(*args):
    time.sleep(0.15)
    return write(*args)
config._atomic_write_json = slow_write
(root / (mode + '.ready')).touch()
sys.stdin.read(1)
success = (config.save_user_rpm(24) if mode == 'rpm'
           else config.save_user_setting('update_check_interval_hours', 6))
assert success
'''
        processes = []
        for mode in ('rpm', 'service'):
            process = subprocess.Popen(
                [sys.executable, '-c', script, str(Path(__file__).resolve().parents[1]), str(self.root), mode],
                cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, text=True,
            )
            def cleanup(process=process):
                if process.poll() is None: process.kill()
                process.communicate(timeout=10)
            self.addCleanup(cleanup)
            processes.append(process)
            deadline = time.monotonic() + 10
            while not (self.root / (mode + '.ready')).exists():
                if process.poll() is not None: self.fail(process.communicate()[1])
                if time.monotonic() > deadline: self.fail('Settings worker did not become ready')
                time.sleep(0.01)
        for process in processes:
            process.stdin.write('x'); process.stdin.flush()
        for process in processes:
            _, errors = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, errors)
        self.assertEqual(config.load_user_settings(), {
            'custom': 42, 'rpm': 24, 'delay_between_requests': 1.0,
            'update_check_interval_hours': 6,
        })

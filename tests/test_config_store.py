"""Independent config roots must never mutate each other or process state."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src import config, rate_limiter
from src.api_budget import APIBudget
from src.config_store import ConfigStore
from src.exceptions import ConfigValidationError


class ConfigStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.a, self.b = [self.store(name) for name in ('first', 'second')]
        patcher = patch.dict(os.environ, {'GEMINI_API_KEYS': 'process-fixture', 'GEMINI_API_MODELS': 'process-model'})
        patcher.start(); self.addCleanup(patcher.stop)

    def store(self, name):
        root = self.root / name
        paths = (root, root, root / 'output', root / 'checkpoints', root / 'logs')
        return ConfigStore(paths, platform_name='linux')

    def test_separate_roots_keys_models_and_paths_without_environment_leaks(self):
        legacy = config._config
        limiter = rate_limiter._rate_limiter
        self.assertTrue(self.a.save_user_api_key('first-fixture'))
        self.assertTrue(self.b.save_user_api_key('second-fixture'))
        self.assertTrue(self.a.save_user_models(['first-model']))
        self.assertTrue(self.b.save_user_models(['second-model']))
        self.assertTrue(self.a.save_user_rpm(24))
        self.assertTrue(self.b.save_user_rpm(40))
        a, b = self.a.get_config(), self.b.get_config()
        self.assertEqual([e.key for e in a.api_keys], ['first-fixture'])
        self.assertEqual([e.key for e in b.api_keys], ['second-fixture'])
        self.assertEqual((a.models, b.models), (['first-model'], ['second-model']))
        self.assertEqual((a.rate_limit.rpm, b.rate_limit.rpm), (24, 40))
        self.assertNotEqual(a.output.checkpoint_dir, b.output.checkpoint_dir)
        self.assertEqual(os.environ['GEMINI_API_KEYS'], 'process-fixture')
        self.assertEqual(os.environ['GEMINI_API_MODELS'], 'process-model')
        self.assertIs(config._config, legacy)
        self.assertIs(rate_limiter._rate_limiter, limiter)

    def test_missing_local_keys_never_inherit_another_root_or_process_env(self):
        self.assertEqual(self.b.get_config().api_keys, [])
        self.assertTrue(self.a.save_user_api_key('first-fixture'))
        self.assertEqual(self.b.get_config(reload=True).api_keys, [])
        (self.a.directory / '.env').unlink()
        self.assertEqual(self.a.get_config().api_keys, [])

    def test_returned_config_is_an_owned_snapshot_and_relative_paths_are_rooted(self):
        self.a.directory.mkdir(parents=True)
        (self.a.directory / 'config.json').write_text('{"output":{"checkpoint_dir":"custom-cp"}}')
        cfg = self.a.get_config()
        cfg.models[:] = ['mutated']
        cfg.output.checkpoint_dir = 'mutated'
        current = self.a.get_config()
        self.assertNotEqual(current.models, ['mutated'])
        self.assertEqual(current.output.checkpoint_dir, str(self.a.directory / 'custom-cp'))

    def test_failed_rpm_activation_restores_only_its_own_limiter_config_and_budget(self):
        self.assertTrue(self.a.save_user_rpm(24))
        self.assertTrue(self.b.save_user_rpm(40))
        self.a.limiter.record_dispatch()
        budget = APIBudget(self.a.directory)
        budget.reserve('fixture', 'model')
        old_settings = (self.a.directory / 'user_settings.json').read_bytes()
        old_budget = budget.path.read_bytes()
        b = self.b.snapshot()
        history = list(self.a.limiter._request_timestamps)
        def fail(*args):
            self.a.limiter.rpm = 99
            raise RuntimeError('fixture')
        with patch.object(self.a.limiter, 'configure', side_effect=fail):
            self.assertFalse(self.a.save_user_rpm(30))
        self.assertEqual((self.a.directory / 'user_settings.json').read_bytes(), old_settings)
        self.assertEqual(budget.path.read_bytes(), old_budget)
        self.assertEqual((self.a.limiter.rpm, self.a.limiter.min_delay), (24, 1.0))
        self.assertEqual(list(self.a.limiter._request_timestamps), history)
        self.assertEqual(self.b.snapshot(), b)
        self.assertEqual(self.a.get_config().rate_limit.rpm, 24)

    def test_failed_key_publication_restores_file_and_private_environment(self):
        self.assertTrue(self.a.save_user_api_key('old-fixture'))
        before = (self.a.directory / '.env').read_bytes()
        environment = dict(self.a.environment)
        with patch.object(config.ConfigManager, 'load', side_effect=ConfigValidationError('fixture')):
            self.assertFalse(self.a.save_user_api_key('new-fixture'))
        self.assertEqual((self.a.directory / '.env').read_bytes(), before)
        self.assertEqual(self.a.environment, environment)
        self.assertEqual(os.environ['GEMINI_API_KEYS'], 'process-fixture')

    def test_same_root_writer_is_reloaded_and_stale_model_edit_rejected(self):
        other = ConfigStore(self.a.paths, platform_name='linux')
        self.assertTrue(self.a.save_user_models(['first', 'second']))
        self.assertEqual(other.get_config().models, ['first', 'second'])
        self.assertTrue(self.a.save_user_models(['second', 'first']))
        self.assertFalse(other.save_user_models(['third'], expected_models=['first', 'second']))
        self.assertEqual(other.get_config().models, ['second', 'first'])

    def test_android_key_provider_receives_each_private_root_without_process_env_changes(self):
        stores = [ConfigStore(store.paths, platform_name='android') for store in (self.a, self.b)]
        keys = {}
        def save(directory, key):
            keys[directory] = key
            (directory / 'gemini_api_key.enc').write_bytes(b'cipher-fixture')
            return True
        with patch.object(config, 'save_android_secret', side_effect=save), \
                patch.object(config, 'load_android_secret', side_effect=lambda directory: keys.get(directory)):
            self.assertTrue(stores[0].save_user_api_key('android-first-fixture'))
            self.assertTrue(stores[1].save_user_api_key('android-second-fixture'))
            self.assertEqual(stores[0].get_config().api_keys[0].key, 'android-first-fixture')
            self.assertEqual(stores[1].get_config().api_keys[0].key, 'android-second-fixture')
        self.assertEqual(os.environ['GEMINI_API_KEYS'], 'process-fixture')

    def test_corrupt_settings_and_journal_fail_closed_without_changing_other_store(self):
        self.a.directory.mkdir(parents=True)
        (self.a.directory / 'user_settings.json').write_text('{broken')
        with self.assertRaises(ConfigValidationError): self.a.get_config()
        self.assertFalse(self.a.save_user_rpm(24))
        (self.a.directory / '.settings-transaction.json').write_text('{broken')
        with self.assertRaises(ConfigValidationError): self.a.load_user_settings()
        self.assertEqual(self.b.get_config().api_keys, [])

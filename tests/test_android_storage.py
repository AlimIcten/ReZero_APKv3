"""Offline storage/secret migration; Java and Keystore require device acceptance."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src import android_storage as storage, config, secret_store as secrets
from src.exceptions import ConfigValidationError, SecretStorageError


def fake_cipher(mode, nonce=None):
    """Deterministic boundary fake, deliberately not a cryptography test."""
    cipher = Mock()
    cipher.getIV.return_value = list(b"0123456789ab")
    if mode == 1:
        cipher.doFinal.side_effect = lambda raw: list(bytes(raw) + b"t" * 16)
    else:
        def decrypt(raw):
            data = bytes(raw)
            if nonce != b"0123456789ab" or not data.endswith(b"t" * 16):
                raise ValueError("bad ciphertext")
            return list(data[:-16])
        cipher.doFinal.side_effect = decrypt
    return cipher


class AndroidStorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.private = self.root / "private"
        self.legacy = self.root / "external"
        self.legacy.mkdir()
        self.live = self.private / storage.STORAGE_DIRECTORY
        self.secret = self.legacy / storage.SECRET_FILENAME
        cipher = patch("src.secret_store._android_cipher", side_effect=fake_cipher)
        cipher.start(); self.addCleanup(cipher.stop)

    def legacy_key(self, value="offline-test-key"):
        self.secret.write_text("B64:" + base64.b64encode(value.encode()).decode())

    def test_no_fallback_on_keystore_lock_preserves_existing_secret(self):
        self.legacy_key()
        before = self.secret.read_bytes()
        with patch.object(secrets, "_android_cipher", side_effect=RuntimeError("sensitive details")):
            self.assertFalse(secrets.save_android_secret(self.legacy, "new-test-key"))
            with self.assertRaises(SecretStorageError) as error:
                secrets.load_android_secret(self.legacy)
        self.assertEqual(self.secret.read_bytes(), before)
        self.assertNotIn("sensitive details", str(error.exception))
        self.assertNotIn("offline-test-key", str(error.exception))

    def test_verification_failure_keeps_old_key(self):
        self.legacy_key()
        before = self.secret.read_bytes()
        encrypt = fake_cipher(1)
        decrypt = Mock(); decrypt.doFinal.return_value = list(b"wrong-key")
        with patch.object(secrets, "_android_cipher", side_effect=[encrypt, decrypt]):
            self.assertFalse(secrets.save_android_secret(self.legacy, "new-test-key"))
        self.assertEqual(self.secret.read_bytes(), before)
        self.assertFalse(list(self.legacy.glob("*.tmp")))

    def test_disk_failure_keeps_old_key_and_cleans_temporary_file(self):
        self.legacy_key()
        before = self.secret.read_bytes()
        with patch.object(secrets.os, "replace", side_effect=OSError("full disk")):
            self.assertFalse(secrets.save_android_secret(self.legacy, "new-test-key"))
        self.assertEqual(self.secret.read_bytes(), before)
        self.assertFalse(list(self.legacy.glob("*.tmp")))

    def test_legacy_b64_is_upgraded_before_return(self):
        self.legacy_key()
        self.assertEqual(secrets.load_android_secret(self.legacy), "offline-test-key")
        self.assertTrue(self.secret.read_text().startswith("ENC:"))
        self.assertEqual(secrets.load_android_secret(self.legacy), "offline-test-key")
        self.assertEqual(self.secret.stat().st_mode & 0o777, 0o600)

    def test_corrupt_and_empty_records_fail_explicitly(self):
        for payload in ("", "B64:%%%", "B64:", "ENC:bad", "ENC:" + base64.b64encode(b"x" * 40).decode()):
            with self.subTest(payload=payload):
                self.secret.write_text(payload)
                with self.assertRaises(SecretStorageError):
                    secrets.load_android_secret(self.legacy)
                self.assertEqual(self.secret.read_text(), payload)
        self.secret.unlink()
        self.assertIsNone(secrets.load_android_secret(self.legacy))

    def test_restore_with_missing_keystore_key_never_generates_replacement(self):
        key_store = Mock(); key_store.getKey.return_value = None
        key_store_type = Mock(); key_store_type.getInstance.return_value = key_store
        autoclass = Mock(return_value=key_store_type)
        cast = Mock()
        with patch.dict(sys.modules, {"jnius": SimpleNamespace(autoclass=autoclass, cast=cast)}):
            # Use the real function underneath the fixture patch.
            with self.assertRaises(SecretStorageError):
                REAL_ANDROID_CIPHER(2, b"0123456789ab")
        self.assertNotIn("javax.crypto.KeyGenerator", [call.args[0] for call in autoclass.call_args_list])
        cast.assert_not_called()

    def test_generated_and_loaded_keys_use_the_key_interface_for_cipher_overloads(self):
        generated, loaded, key_interface = object(), object(), object()
        key_store = Mock()
        generator = Mock(); generator.generateKey.return_value = generated
        cipher = Mock()
        def init(mode, key, *parameters):
            if key is not key_interface:
                raise TypeError('Certificate overload selected')
        cipher.init.side_effect = init
        types = {name: Mock() for name in (
            'java.security.KeyStore', 'javax.crypto.Cipher', 'javax.crypto.spec.GCMParameterSpec',
            'javax.crypto.KeyGenerator', 'android.security.keystore.KeyGenParameterSpec$Builder')}
        types['java.security.KeyStore'].getInstance.return_value = key_store
        types['javax.crypto.KeyGenerator'].getInstance.return_value = generator
        types['javax.crypto.Cipher'].getInstance.return_value = cipher
        types['android.security.keystore.KeyProperties'] = SimpleNamespace(
            PURPOSE_ENCRYPT=1, PURPOSE_DECRYPT=2, BLOCK_MODE_GCM='GCM',
            ENCRYPTION_PADDING_NONE='NoPadding', KEY_ALGORITHM_AES='AES')
        for key, mode in ((None, 1), (loaded, 1), (loaded, 2)):
            with self.subTest(generated=key is None, mode=mode):
                key_store.getKey.return_value = key
                generator.reset_mock(); cipher.reset_mock()
                cast = Mock(return_value=key_interface)
                with patch.dict(sys.modules, {'jnius': SimpleNamespace(autoclass=types.__getitem__, cast=cast)}):
                    self.assertIs(REAL_ANDROID_CIPHER(mode, b'0123456789ab' if mode == 2 else None), cipher)
                cast.assert_called_once_with('java.security.Key', generated if key is None else loaded)
                self.assertEqual(generator.generateKey.call_count, 1 if key is None else 0)
                self.assertIs(cipher.init.call_args.args[1], key_interface)

    def test_bulk_data_and_backups_are_preserved_byte_for_byte(self):
        fixtures = {
            "checkpoints/arc7_chapter75B.json": b'{"current_index":2}',
            "checkpoints/arc7_chapter75B.schema3.backup.json": b"legacy checkpoint",
            "checkpoints/arc7_chapter75B.backup.json": b"previous checkpoint",
            "output/novel.epub": b"test epub bytes",
            "logs/diagnostic.log": b"test log",
            "user_settings.json": b'{"rpm":24,"custom":42}',
            "user_glossary.json": b'{"test":"deneme"}',
            "user_models.json": b'["test-model"]',
            "chapter_titles_cache.json": b'{"identity_version":2}',
            "chapter_titles_cache.json.identity-v1.backup": b"legacy titles",
            ".api-budget.json": b'{"version":1,"legacy_fixture":true}',
        }
        for name, content in fixtures.items():
            target = self.legacy / name; target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        (self.legacy / "checkpoints/.checkpoint.lock").touch()
        self.legacy_key()
        self.assertEqual(storage.prepare_android_storage(self.private, self.legacy), self.live)
        for name, content in fixtures.items():
            self.assertEqual((self.live / name).read_bytes(), content)
            self.assertEqual((self.legacy / name).read_bytes(), content)
        self.assertFalse((self.live / "checkpoints/.checkpoint.lock").exists())
        self.assertEqual(secrets.load_android_secret(self.live), "offline-test-key")
        self.assertFalse(self.secret.exists())

    def test_locked_key_does_not_block_data_or_replacement_key(self):
        self.legacy_key()
        (self.legacy / "user_settings.json").write_text('{"rpm":12}')
        with patch.object(secrets, "_android_cipher", side_effect=RuntimeError("locked")):
            storage.prepare_android_storage(self.private, self.legacy)
            self.assertTrue(self.secret.exists())
            with self.assertRaises(SecretStorageError):
                secrets.load_android_secret(self.live)
        self.assertTrue(secrets.save_android_secret(self.live, "replacement-test-key"))
        self.assertEqual(secrets.load_android_secret(self.live), "replacement-test-key")
        storage.prepare_android_storage(self.private, self.legacy)
        # A different old key is never erased by cleanup.
        self.assertTrue(self.secret.exists())

    def test_encrypted_legacy_key_moves_and_is_verified_before_cleanup(self):
        self.assertTrue(secrets.save_android_secret(self.legacy, "encrypted-test-key"))
        storage.prepare_android_storage(self.private, self.legacy)
        self.assertFalse(self.secret.exists())
        self.assertEqual(secrets.load_android_secret(self.live), "encrypted-test-key")

    def test_cleanup_failure_retries_without_reimporting_data(self):
        self.legacy_key()
        with patch.object(storage, "_cleanup_legacy_secret"):
            storage.prepare_android_storage(self.private, self.legacy)
        self.assertTrue(self.secret.exists())
        (self.live / "user_settings.json").write_text('{"rpm":36}')
        (self.legacy / "user_settings.json").write_text('{"rpm":12}')
        storage.prepare_android_storage(self.private, self.legacy)
        self.assertFalse(self.secret.exists())
        self.assertEqual(json.loads((self.live / "user_settings.json").read_text()), {"rpm":36})

    def test_copy_error_does_not_publish_partial_data_and_retry_rebuilds(self):
        (self.legacy / "user_settings.json").write_text('{"rpm":24}')
        with patch.object(storage.shutil, "copyfileobj", side_effect=OSError("full disk")):
            with self.assertRaises(ConfigValidationError):
                storage.prepare_android_storage(self.private, self.legacy)
        self.assertFalse(self.live.exists())
        self.assertEqual((self.legacy / "user_settings.json").read_text(), '{"rpm":24}')
        storage.prepare_android_storage(self.private, self.legacy)
        self.assertEqual((self.live / "user_settings.json").read_text(), '{"rpm":24}')

    def test_publish_failure_preserves_legacy_key_and_retry_succeeds(self):
        self.legacy_key()
        real_replace = os.replace
        def fail_publish(source, target):
            if Path(target) == self.live:
                raise OSError("publish failed")
            return real_replace(source, target)
        with patch.object(storage.os, "replace", side_effect=fail_publish):
            with self.assertRaises(ConfigValidationError):
                storage.prepare_android_storage(self.private, self.legacy)
        self.assertTrue(self.secret.exists())
        self.assertFalse(self.live.exists())
        storage.prepare_android_storage(self.private, self.legacy)
        self.assertFalse(self.secret.exists())

    def test_process_death_before_publish_is_recoverable(self):
        (self.legacy / "user_settings.json").write_text('{"rpm":24}')
        script = """
import os, sys
from pathlib import Path
from src import android_storage as storage
real_copy = storage._copy_verified
def die_after_copy(source, target):
    real_copy(source, target)
    os._exit(37)
storage._copy_verified = die_after_copy
storage.prepare_android_storage(Path(sys.argv[1]), Path(sys.argv[2]))
"""
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        result = subprocess.run([sys.executable, "-c", script, str(self.private), str(self.legacy)],
                                env=env, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 37, result.stderr.decode())
        self.assertFalse(self.live.exists())
        storage.prepare_android_storage(self.private, self.legacy)
        self.assertEqual((self.live / "user_settings.json").read_text(), '{"rpm":24}')

    def test_concurrent_migration_has_one_authoritative_tree(self):
        (self.legacy / "user_settings.json").write_text('{"rpm":24}')
        barrier = threading.Barrier(3)
        results, errors = [], []
        def worker():
            try:
                barrier.wait(timeout=5)
                results.append(storage.prepare_android_storage(self.private, self.legacy))
            except Exception as error:
                errors.append(error)
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads: thread.start()
        barrier.wait(timeout=5)
        for thread in threads: thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(results, [self.live, self.live])
        self.assertEqual((self.live / "user_settings.json").read_text(), '{"rpm":24}')

    def test_real_process_migrations_serialize(self):
        (self.legacy / "user_settings.json").write_text('{"rpm":24}')
        script = """
import sys
from pathlib import Path
from src.android_storage import prepare_android_storage
print(prepare_android_storage(Path(sys.argv[1]), Path(sys.argv[2])))
"""
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        processes = [subprocess.Popen([sys.executable, "-c", script, str(self.private), str(self.legacy)],
                                     env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for _ in range(2)]
        try:
            for process in processes:
                out, err = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, err.decode())
                self.assertEqual(out.decode().strip(), str(self.live))
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill(); process.communicate()

    def test_secret_upgrade_and_new_key_save_do_not_race(self):
        self.legacy_key()
        upgrade_entered, release_upgrade = threading.Event(), threading.Event()
        writer_started, writer_entered = threading.Event(), threading.Event()
        real_save = secrets._save_android_secret_unlocked
        errors, results = [], []
        def paused_save(directory, value):
            if value == "offline-test-key":
                upgrade_entered.set()
                if not release_upgrade.wait(timeout=5):
                    raise AssertionError("test upgrade timed out")
            else:
                writer_entered.set()
            return real_save(directory, value)
        def reader():
            try:
                results.append(secrets.load_android_secret(self.legacy))
            except Exception as error:
                errors.append(error)
        def writer():
            writer_started.set()
            results.append(secrets.save_android_secret(self.legacy, "new-test-key"))
        with patch.object(secrets, "_save_android_secret_unlocked", side_effect=paused_save):
            read_thread = threading.Thread(target=reader); read_thread.start()
            try:
                self.assertTrue(upgrade_entered.wait(timeout=5))
                write_thread = threading.Thread(target=writer); write_thread.start()
                self.assertTrue(writer_started.wait(timeout=5))
                self.assertFalse(writer_entered.wait(timeout=0.1))
            finally:
                release_upgrade.set()
                read_thread.join(timeout=5)
                if 'write_thread' in locals(): write_thread.join(timeout=5)
        self.assertEqual(errors, [])
        self.assertCountEqual(results, ["offline-test-key", True])
        self.assertEqual(secrets.load_android_secret(self.legacy), "new-test-key")

    def test_lock_timeouts_preserve_sources(self):
        import fcntl
        self.legacy_key()
        before = self.secret.read_bytes()
        self.private.mkdir()
        for lock_path, module, operation, expected in (
            (self.private / ".emt-storage.lock", storage,
             lambda: storage.prepare_android_storage(self.private, self.legacy), ConfigValidationError),
            (self.legacy / ".gemini_api_key.enc.lock", secrets,
             lambda: secrets.load_android_secret(self.legacy), SecretStorageError),
        ):
            with self.subTest(lock=lock_path.name), lock_path.open("a+b") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    with patch.object(module, "LOCK_TIMEOUT", 0.05), self.assertRaises(expected):
                        operation()
                finally:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            self.assertEqual(self.secret.read_bytes(), before)
            self.assertFalse(self.live.exists())

    def test_missing_lock_support_never_writes(self):
        self.legacy_key()
        with patch.object(storage, "fcntl", None), self.assertRaises(ConfigValidationError):
            storage.prepare_android_storage(self.private, self.legacy)
        with patch.object(secrets, "fcntl", None):
            self.assertFalse(secrets.save_android_secret(self.legacy, "new-test-key"))
            with self.assertRaises(SecretStorageError):
                secrets.load_android_secret(self.legacy)
        self.assertTrue(self.secret.read_text().startswith("B64:"))

    def test_unmarked_destination_is_not_overwritten(self):
        self.live.mkdir(parents=True)
        (self.live / "user_settings.json").write_text("existing data")
        with self.assertRaises(ConfigValidationError):
            storage.prepare_android_storage(self.private, self.legacy)
        self.assertEqual((self.live / "user_settings.json").read_text(), "existing data")

    def test_symlinks_are_rejected_without_publishing(self):
        outside = self.root / "other.json"; outside.write_text("unrelated")
        (self.legacy / "user_settings.json").symlink_to(outside)
        with self.assertRaises(ConfigValidationError):
            storage.prepare_android_storage(self.private, self.legacy)
        self.assertFalse(self.live.exists())
        self.assertEqual(outside.read_text(), "unrelated")
        self.live.symlink_to(self.root / "missing-target", target_is_directory=True)
        with self.assertRaises(ConfigValidationError):
            storage.prepare_android_storage(self.private, self.legacy)
        self.assertTrue(self.live.is_symlink())

    def test_android_activity_and_service_paths_use_private_directory(self):
        context = Mock()
        context.getFilesDir.return_value.getAbsolutePath.return_value = str(self.private)
        context.getExternalFilesDir.return_value.getAbsolutePath.return_value = str(self.legacy)
        for activity in (context, None):
            with self.subTest(activity=activity is not None):
                def autoclass(name):
                    return SimpleNamespace(mActivity=activity) if name.endswith("PythonActivity") else SimpleNamespace(mService=context)
                with patch.dict(sys.modules, {"jnius": SimpleNamespace(autoclass=autoclass)}), patch.object(config, "platform", "android"):
                    paths = config.get_platform_paths()
                self.assertEqual(paths[1:], (self.live, self.live / "output", self.live / "checkpoints", self.live / "logs"))

    def test_internal_legacy_fallback_does_not_copy_runtime_tree(self):
        self.private.mkdir()
        (self.private / "user_settings.json").write_text('{"rpm":24}')
        runtime = self.private / "app"; runtime.mkdir()
        (runtime / "main.py").write_text("runtime")
        storage.prepare_android_storage(self.private, None)
        self.assertEqual((self.live / "user_settings.json").read_text(), '{"rpm":24}')
        self.assertFalse((self.live / "app").exists())

    def test_unavailable_legacy_volume_does_not_publish_empty_history(self):
        with self.assertRaisesRegex(ConfigValidationError, "eski depolamaya"):
            storage.prepare_android_storage(self.private, None)
        self.assertFalse(self.live.exists())
        (self.legacy / "user_settings.json").write_text('{"rpm":24}')
        storage.prepare_android_storage(self.private, self.legacy)
        self.assertEqual(storage.prepare_android_storage(self.private, None), self.live)
        self.assertEqual((self.live / "user_settings.json").read_text(), '{"rpm":24}')

    def test_internal_and_external_legacy_data_are_merged_without_loss(self):
        self.private.mkdir()
        (self.private / "user_settings.json").write_text('{"rpm":24}')
        (self.legacy / "user_settings.json").write_text('{"rpm":24}')
        for root, name in ((self.private, "internal.json"), (self.legacy, "external.json")):
            directory = root / "checkpoints"; directory.mkdir()
            (directory / name).write_text(name)
        storage.prepare_android_storage(self.private, self.legacy)
        self.assertEqual((self.live / "checkpoints/internal.json").read_text(), "internal.json")
        self.assertEqual((self.live / "checkpoints/external.json").read_text(), "external.json")
        self.assertEqual((self.live / "user_settings.json").read_text(), '{"rpm":24}')

    def test_conflicting_legacy_roots_stop_without_overwriting_either(self):
        self.private.mkdir()
        (self.private / "user_settings.json").write_text('{"rpm":24}')
        (self.legacy / "user_settings.json").write_text('{"rpm":12}')
        with self.assertRaisesRegex(ConfigValidationError, "çakışan"):
            storage.prepare_android_storage(self.private, self.legacy)
        self.assertFalse(self.live.exists())
        self.assertEqual((self.private / "user_settings.json").read_text(), '{"rpm":24}')
        self.assertEqual((self.legacy / "user_settings.json").read_text(), '{"rpm":12}')

    def test_internal_secret_cleanup_retries_even_when_external_becomes_available(self):
        self.private.mkdir()
        original = self.private / storage.SECRET_FILENAME
        original.write_text("B64:" + base64.b64encode(b"internal-key").decode())
        with patch.object(secrets, "_android_cipher", side_effect=RuntimeError("locked")):
            storage.prepare_android_storage(self.private, None)
        self.assertTrue(original.exists())
        storage.prepare_android_storage(self.private, self.legacy)
        self.assertFalse(original.exists())
        self.assertEqual(secrets.load_android_secret(self.live), "internal-key")

    def test_directory_sync_error_keeps_legacy_secret_until_retry(self):
        self.legacy_key()
        sync = storage._sync_directory
        def fail_live_sync(path):
            if path == self.live:
                raise OSError("sync failed")
            return sync(path)
        with patch.object(storage, "_sync_directory", side_effect=fail_live_sync):
            storage.prepare_android_storage(self.private, self.legacy)
        self.assertTrue(self.secret.exists())
        self.assertTrue((self.live / storage.SECRET_FILENAME).read_text().startswith("ENC:"))
        storage.prepare_android_storage(self.private, self.legacy)
        self.assertFalse(self.secret.exists())


REAL_ANDROID_CIPHER = secrets._android_cipher

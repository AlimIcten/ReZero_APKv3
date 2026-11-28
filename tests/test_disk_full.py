"""Real Linux ENOSPC in private 2 MiB tmpfs mounts; no Android acceptance.

Run with unittest discovery. Each case enters its own user/mount namespace;
unsupported hosts explicitly skip. No host or phone volume is filled.
"""
from contextlib import contextmanager
import errno
from functools import wraps
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CHILD_ROOT = None
LIMIT = 2 * 1024 * 1024


def isolated(case):
    @wraps(case)
    def run(self):
        if CHILD_ROOT is not None:
            return case(self)
        with tempfile.TemporaryDirectory(prefix="emt-disk-full-") as directory:
            result = subprocess.run(
                ["unshare", "--user", "--map-root-user", "--mount",
                 "--propagation", "private", sys.executable, str(Path(__file__).resolve()),
                 "--disk-full-child", f"{type(self).__name__}.{case.__name__}", directory],
                cwd=directory, capture_output=True, text=True, timeout=30,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "KIVY_NO_ARGS": "1",
                     "KIVY_NO_CONSOLELOG": "1", "KIVY_HOME": str(Path(directory) / "kivy")},
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
    return run


class DiskFullTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if CHILD_ROOT is not None:
            return
        if sys.platform != "linux" or not all(shutil.which(c) for c in ("unshare", "mount", "umount")):
            raise unittest.SkipTest("Real ENOSPC requires Linux user/mount namespaces and mount tools")
        probe = subprocess.run(
            ["unshare", "--user", "--map-root-user", "--mount", "true"],
            capture_output=True, text=True, timeout=10,
        )
        if probe.returncode:
            raise unittest.SkipTest("User/mount namespaces unavailable: " + probe.stderr.strip())

    def setUp(self):
        if CHILD_ROOT is None:
            return
        self.volume = CHILD_ROOT / "volume"
        self.volume.mkdir()
        subprocess.run(["mount", "-t", "tmpfs", "-o", f"size={LIMIT},nr_inodes=256",
                        "emt-enospc", str(self.volume)], check=True, capture_output=True)
        self.addCleanup(lambda: subprocess.run(["umount", str(self.volume)], check=True,
                                               capture_output=True))
        # Refuse to write pressure data unless the bounded, separate mount exists.
        self.assertNotEqual(self.volume.stat().st_dev, CHILD_ROOT.stat().st_dev)
        stats = os.statvfs(self.volume)
        self.assertEqual(stats.f_blocks * stats.f_frsize, LIMIT)
        self.assertIn(" - tmpfs emt-enospc ", Path("/proc/self/mountinfo").read_text())
        self.assertEqual(stats.f_files, 256)
        sys.path.insert(0, str(ROOT))

    @contextmanager
    def full(self, *, leave_bytes=0):
        pressure = self.volume / "pressure"
        try:
            with pressure.open("wb", buffering=0) as stream:
                written = 0
                while True:
                    try:
                        written += stream.write(b"x" * 65536)
                    except OSError as exc:
                        self.assertEqual(exc.errno, errno.ENOSPC)
                        break
                    self.assertLessEqual(written, LIMIT)
                self.assertEqual(os.statvfs(self.volume).f_bavail, 0)
                if leave_bytes:
                    stream.truncate(stream.tell() - leave_bytes)
            yield
        finally:
            pressure.unlink(missing_ok=True)

    def no_temps(self):
        self.assertEqual(list(self.volume.rglob("*.tmp")), [])

    @isolated
    def test_checkpoint_progress_and_backup_survive_failed_write(self):
        from src.checkpoint import CheckpointManager
        from src.exceptions import CheckpointError
        manager = CheckpointManager(str(self.volume / "checkpoints"))
        for key in ("0", "11.5", "75B"):
            state = manager.create_state("arc7_chapter" + key, ["source", "next"], source_type="wct")
            manager.save(state)
            state.current_index = 1
            state.translated_paragraphs[0] = "İlk çeviri"
            manager.save(state)
            main = manager._get_path(state.chapter_id)
            backup = manager._get_backup_path(state.chapter_id)
            before = (main.read_bytes(), backup.read_bytes())
            state.current_index = 2
            state.translated_paragraphs[1] = "İkinci çeviri"
            with self.full(), self.assertRaises(CheckpointError) as error:
                manager.save(state)
            self.assertEqual(error.exception.__cause__.errno, errno.ENOSPC)
            self.assertEqual((main.read_bytes(), backup.read_bytes()), before)
            self.no_temps()
            self.assertEqual(CheckpointManager(str(manager.checkpoint_dir)).load(state.chapter_id).current_index, 1)
            manager.save(state)
            self.assertEqual(manager.load(state.chapter_id).current_index, 2)

    @isolated
    def test_checkpoint_backup_failure_preserves_both_revisions(self):
        from src.checkpoint import CheckpointManager
        from src.exceptions import CheckpointError
        manager = CheckpointManager(str(self.volume / "checkpoints"))
        state = manager.create_state("arc7_chapter75B", ["s" * 32768], source_type="wct")
        manager.save(state)
        manager.save(state)
        main, backup = manager._get_path(state.chapter_id), manager._get_backup_path(state.chapter_id)
        before = (main.read_bytes(), backup.read_bytes())
        # Enough blocks for the new JSON, insufficient for its backup copy.
        available = ((main.stat().st_size + 4095) // 4096) * 4096
        with self.full(leave_bytes=available), self.assertRaises(CheckpointError) as error:
            manager.save(state)
        self.assertEqual(error.exception.__cause__.errno, errno.ENOSPC)
        frames = traceback.extract_tb(error.exception.__cause__.__traceback__)
        self.assertIn("_atomic_copy", [frame.name for frame in frames])
        self.assertEqual((main.read_bytes(), backup.read_bytes()), before)
        self.no_temps()
        manager.save(state)

    @isolated
    def test_epub_survives_full_disk_and_rebuilds_after_release(self):
        from src.epub_builder import EPUBBuilder
        from src.exceptions import EPUBError
        builder = EPUBBuilder()
        builder.add_chapter("Bölüm 0", ["Korunan çeviri"])
        target = self.volume / "novel.epub"
        builder.build(str(target))
        before = target.read_bytes()
        with self.full(), self.assertRaises(EPUBError):
            builder.build(str(target))
        self.assertEqual(target.read_bytes(), before)
        self.no_temps()
        builder.add_chapter("Bölüm 11.5", ["Yeni çeviri"])
        builder.build(str(target))
        with zipfile.ZipFile(target) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
        self.assertNotEqual(target.read_bytes(), before)

    @isolated
    def test_settings_json_preserves_old_file_and_retries(self):
        from src.config import _atomic_write_json
        target = self.volume / "user_settings.json"
        _atomic_write_json(target, {"rpm": 14, "custom": "retained"})
        before = target.read_bytes()
        with self.full(), self.assertRaises(OSError) as error:
            _atomic_write_json(target, {"rpm": 16, "custom": "retained"})
        self.assertEqual(error.exception.errno, errno.ENOSPC)
        self.assertEqual(target.read_bytes(), before)
        self.no_temps()
        _atomic_write_json(target, {"rpm": 16, "custom": "retained"})
        self.assertEqual(json.loads(target.read_text())["rpm"], 16)

    @isolated
    def test_secret_file_writer_preserves_ciphertext_and_retries(self):
        # Exercise the real file writer; this does not exercise JNI/Keystore.
        from src.secret_store import _atomic_write_text
        target = self.volume / "gemini_api_key.enc"
        _atomic_write_text(target, "ENC:synthetic-old-ciphertext")
        before = target.read_bytes()
        with self.full(), self.assertRaises(OSError) as error:
            _atomic_write_text(target, "ENC:synthetic-new-ciphertext")
        self.assertEqual(error.exception.errno, errno.ENOSPC)
        self.assertEqual(target.read_bytes(), before)
        self.no_temps()
        _atomic_write_text(target, "ENC:synthetic-new-ciphertext")
        self.assertEqual(target.read_text(), "ENC:synthetic-new-ciphertext")

    @isolated
    def test_budget_refuses_new_reservation_and_keeps_pending_usage(self):
        from src.api_budget import APIBudget
        from src.exceptions import APIBudgetError
        budget = APIBudget(self.volume, 120, 0)
        first, _, _ = budget.reserve("synthetic-key", "synthetic-model")
        before = budget.path.read_bytes()
        with self.full(), self.assertRaises(APIBudgetError):
            budget.reserve("synthetic-key", "synthetic-model")
        self.assertEqual(budget.path.read_bytes(), before)
        self.no_temps()
        restored = APIBudget(self.volume, 120, 0)
        self.assertEqual(restored.stats(["synthetic-key"])["unknown"], 1)
        self.assertIn(first, json.loads(budget.path.read_text())["pending"])
        second, _, _ = restored.reserve("synthetic-key", "synthetic-model")
        self.assertIsNotNone(second)
        self.assertEqual(restored.stats(["synthetic-key"])["requests"], 2)

    @isolated
    def test_storage_migration_preserves_source_and_retries(self):
        from src.android_storage import prepare_android_storage
        from src.exceptions import ConfigValidationError
        legacy = CHILD_ROOT / "legacy"
        legacy.mkdir()
        (legacy / "user_settings.json").write_text('{"rpm":14}')
        before = (legacy / "user_settings.json").read_bytes()
        private = self.volume / "private"
        private.mkdir()
        with self.full(), self.assertRaises(ConfigValidationError):
            prepare_android_storage(private, legacy)
        self.assertFalse((private / "emt-data").exists())
        self.assertEqual((legacy / "user_settings.json").read_bytes(), before)
        live = prepare_android_storage(private, legacy)
        self.assertEqual((live / "user_settings.json").read_bytes(), before)
        self.assertEqual((legacy / "user_settings.json").read_bytes(), before)
        self.assertFalse((private / ".emt-data.pending").exists())


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--disk-full-child":
        CHILD_ROOT = Path(sys.argv[3]).resolve()
        unittest.main(argv=[sys.argv[0], sys.argv[2]])
    else:
        unittest.main()

"""Checkpoint ownership tests with real processes and threads; no network."""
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

from src.checkpoint import CheckpointManager, TranslationState, fcntl
from src.exceptions import CheckpointConflictError, CheckpointError


ROOT = Path(__file__).resolve().parents[1]
WORKER = r'''
import json
from pathlib import Path
import sys
import time
sys.path.insert(0, sys.argv[1])
from src.checkpoint import CheckpointManager
from src.exceptions import CheckpointConflictError
manager = CheckpointManager(sys.argv[2])
mode, name = sys.argv[3:5]
ready = manager.checkpoint_dir / (name + '.ready')
if mode == 'hold':
    with manager._mutation_lock():
        ready.touch()
        sys.stdin.read(1)
else:
    state = (manager.create_state('chapter', ['source']) if mode == 'new'
             else manager.load('chapter'))
    state.translated_paragraphs[0] = name
    state.current_index = 1
    write = manager._write_json_temp
    def slow_write(path, data):
        if path.name != manager.INDEX_FILENAME:
            time.sleep(0.15)  # Force overlapping read/check/write without a lock.
        return write(path, data)
    manager._write_json_temp = slow_write
    ready.touch()
    sys.stdin.read(1)
    try:
        manager.save(state)
        result = 'saved'
    except CheckpointConflictError:
        result = 'conflict'
    (manager.checkpoint_dir / (name + '.result')).write_text(result)
'''


@unittest.skipIf(fcntl is None, 'POSIX file locks required')
class CheckpointConcurrencyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.cp = CheckpointManager(str(self.root / 'cp'))

    def seed(self):
        state = self.cp.create_state('chapter', ['source'])
        self.cp.save(state)
        return state

    def worker(self, mode, name):
        process = subprocess.Popen(
            [sys.executable, '-c', WORKER, str(ROOT), str(self.cp.checkpoint_dir), mode, name],
            cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True,
        )
        def cleanup():
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=10)
        self.addCleanup(cleanup)
        deadline = time.monotonic() + 10
        while not (self.cp.checkpoint_dir / (name + '.ready')).exists():
            if process.poll() is not None:
                self.fail(process.communicate()[1])
            if time.monotonic() > deadline:
                self.fail('Checkpoint child process did not become ready')
            time.sleep(0.01)
        return process

    def test_stale_copies_from_same_manager_cannot_overwrite(self):
        self.seed()
        first = self.cp.load('chapter')
        stale = self.cp.load('chapter')
        first.translated_paragraphs[0] = 'İlk çeviri'
        self.cp.save(first)
        stale.status = 'failed'
        with self.assertRaises(CheckpointConflictError):
            self.cp.save(stale)
        self.assertEqual(self.cp.load('chapter').translated_paragraphs, ['İlk çeviri'])
        self.assertEqual(self.cp._read_state(self.cp._get_backup_path('chapter')).status, 'pending')

    def test_new_state_cannot_replace_existing_checkpoint(self):
        self.seed()
        with self.assertRaises(CheckpointConflictError):
            self.cp.save(self.cp.create_state('chapter', ['different source']))
        self.assertEqual(self.cp.load('chapter').original_paragraphs, ['source'])

    def test_delete_prevents_stale_resurrection(self):
        for delete in (lambda: self.cp.delete('chapter'), self.cp.delete_all):
            with self.subTest(delete=delete):
                state = self.seed()
                delete()
                with self.assertRaises(CheckpointConflictError):
                    self.cp.save(state)
                self.assertIsNone(self.cp.load('chapter'))
        self.assertTrue((self.cp.checkpoint_dir / self.cp.LOCK_FILENAME).exists())

    def test_external_change_detected_with_preserved_mtime_and_size(self):
        state = self.seed()
        path = self.cp._get_path('chapter')
        stat = path.stat()
        path.write_bytes(path.read_bytes().replace(b'source', b'edited'))
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with self.assertRaises(CheckpointConflictError):
            self.cp.save(state)
        self.assertEqual(self.cp.load('chapter').original_paragraphs, ['edited'])

    def test_recovered_state_can_be_saved_with_current_schema(self):
        state = self.seed()
        self.cp.save(state)
        self.cp._get_path('chapter').write_text('{bad')
        recovered = self.cp.load('chapter')
        recovered.translated_paragraphs[0] = 'Kurtarıldı'
        self.cp.save(recovered)
        data = json.loads(self.cp._get_path('chapter').read_text())
        self.assertEqual(data['schema_version'], TranslationState.schema_version)
        self.assertFalse(any(key.startswith('_') for key in data))
        self.assertEqual(self.cp.load('chapter').translated_paragraphs, ['Kurtarıldı'])

    def test_failed_write_releases_lock_and_allows_retry(self):
        state = self.seed()
        state.translated_paragraphs[0] = 'Yeni çeviri'
        with patch('src.checkpoint.os.replace', side_effect=OSError('disk full')):
            with self.assertRaises(CheckpointError):
                self.cp.save(state)
        self.cp.save(state)
        self.assertEqual(self.cp.load('chapter').translated_paragraphs, ['Yeni çeviri'])
        self.assertFalse(list(self.cp.checkpoint_dir.glob('*.tmp')))

    def test_real_process_writers_preserve_winner_and_backup(self):
        for mode in ('new', 'existing'):
            with self.subTest(mode=mode):
                self.cp.delete_all()
                if mode == 'existing':
                    self.seed()
                names = [mode + '-first', mode + '-second']
                processes = [self.worker(mode, name) for name in names]
                for process in processes:
                    process.stdin.write('x')
                    process.stdin.flush()
                for process in processes:
                    _, errors = process.communicate(timeout=10)
                    self.assertEqual(process.returncode, 0, errors)
                results = [(self.cp.checkpoint_dir / (name + '.result')).read_text() for name in names]
                self.assertCountEqual(results, ['saved', 'conflict'])
                winner = names[results.index('saved')]
                self.assertEqual(self.cp.load('chapter').translated_paragraphs, [winner])
                backup = self.cp._get_backup_path('chapter')
                if mode == 'existing':
                    self.assertEqual(self.cp._read_state(backup).translated_paragraphs, [''])
                else:
                    self.assertFalse(backup.exists())

    def test_process_lock_blocks_save_delete_and_recovery(self):
        state = self.seed()
        self.cp.save(state)
        self.cp._get_path('chapter').write_text('{bad')
        process = self.worker('hold', 'holder')
        with patch.object(self.cp, 'LOCK_TIMEOUT', 0.1):
            for operation in (lambda: self.cp.save(state), lambda: self.cp.delete('chapter'),
                              self.cp.delete_all, lambda: self.cp.load('chapter')):
                with self.subTest(operation=operation), self.assertRaises(CheckpointError):
                    operation()
        self.assertEqual(self.cp._get_path('chapter').read_text(), '{bad')
        _, errors = process.communicate('x', timeout=10)
        self.assertEqual(process.returncode, 0, errors)
        self.assertEqual(self.cp.load('chapter').translated_paragraphs, [''])

    def test_process_death_releases_lock(self):
        self.seed()
        process = self.worker('hold', 'killed-holder')
        process.kill()
        process.communicate(timeout=10)
        state = self.cp.load('chapter')
        state.translated_paragraphs[0] = 'Devam'
        self.cp.save(state)
        self.assertEqual(self.cp.load('chapter').translated_paragraphs, ['Devam'])

    def test_threads_using_same_manager_do_not_lose_updates(self):
        self.seed()
        states = [self.cp.load('chapter'), self.cp.load('chapter')]
        barrier = threading.Barrier(2)
        results = []
        def save(index):
            states[index].translated_paragraphs[0] = str(index)
            barrier.wait(timeout=5)
            try:
                self.cp.save(states[index])
                results.append(('saved', index))
            except CheckpointConflictError:
                results.append(('conflict', index))
        threads = [threading.Thread(target=save, args=(i,), daemon=True) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual([result for result, _ in results], ['saved', 'conflict'])
        winner = next(index for result, index in results if result == 'saved')
        self.assertEqual(self.cp.load('chapter').translated_paragraphs, [str(winner)])

    def test_unsupported_locking_fails_before_mutation(self):
        with patch('src.checkpoint.fcntl', None):
            with self.assertRaises(CheckpointError):
                self.cp.save(self.cp.create_state('chapter', ['source']))
        self.assertIsNone(self.cp.load('chapter'))

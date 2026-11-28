"""Small synthetic fixtures verify isolation/cancellation, not speed thresholds."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from src.checkpoint_benchmark import run_checkpoint_benchmark
from src.exceptions import TranslationCancelledError


class CheckpointBenchmarkTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_report_uses_small_synthetic_directory_and_preserves_user_data(self):
        checkpoints = self.root / 'checkpoints'; checkpoints.mkdir()
        sentinel = checkpoints / 'fixture.json'; sentinel.write_text('user-fixture')
        progress = Mock()
        with patch('src.config.get_platform_paths', side_effect=AssertionError('No user config')):
            report = run_checkpoint_benchmark(self.root, counts=(2, 4), cold_repeats=2, repeats=3,
                                              progress=progress, log=Mock(), runtime='offline-fixture')
        self.assertEqual(report['runtime'], 'offline-fixture')
        self.assertEqual(len(report['checkpoint_source_sha256']), 64)
        self.assertEqual([r['chapters'] for r in report['results']], [2, 4])
        for result in report['results']:
            self.assertEqual(result['paragraphs_per_chapter'], 100)
            self.assertEqual(result['first_listing_new_manager']['repeats'], 2)
            self.assertEqual(len(result['chunk_save_with_backup_and_index']['samples_ms']), 3)
            self.assertEqual(len(result['chunk_save_then_listing']['samples_ms']), 3)
        self.assertEqual(sentinel.read_text(), 'user-fixture')
        self.assertFalse(list((self.root / 'diagnostics').glob('.checkpoint-measure-*')))
        saved = self.root / 'diagnostics/checkpoint-performance.json'
        self.assertEqual(json.loads(saved.read_text()), report)
        self.assertEqual(progress.call_count, 2)

    def test_cancellation_during_fixture_creation_cleans_temporary_data_and_preserves_report(self):
        directory = self.root / 'diagnostics'; directory.mkdir()
        saved = directory / 'checkpoint-performance.json'; saved.write_text('previous-report')
        event = threading.Event()
        def cancel(message): event.set()
        with self.assertRaises(TranslationCancelledError):
            run_checkpoint_benchmark(self.root, counts=(3,), cold_repeats=1, repeats=1,
                                     cancel_event=event, progress=cancel, log=Mock())
        self.assertEqual(saved.read_text(), 'previous-report')
        self.assertFalse(list(directory.glob('.checkpoint-measure-*')))

    def test_failed_report_publish_preserves_previous_report_and_removes_fixtures(self):
        directory = self.root / 'diagnostics'; directory.mkdir()
        saved = directory / 'checkpoint-performance.json'; saved.write_text('previous-report')
        from src.config import _atomic_write_json
        def fail_report(target, data):
            if target == saved:
                raise OSError('fixture-disk-full')
            return _atomic_write_json(target, data)
        with patch('src.config._atomic_write_json', side_effect=fail_report) as write:
            with self.assertRaises(OSError):
                run_checkpoint_benchmark(self.root, counts=(1,), cold_repeats=1, repeats=1, log=Mock())
        self.assertEqual(saved.read_text(), 'previous-report')
        self.assertTrue(any(call.args[0] == saved for call in write.call_args_list))
        self.assertFalse(list(directory.glob('.checkpoint-measure-*')))

    def test_invalid_counts_or_cancelled_job_never_create_test_directories(self):
        for counts in [(), (0,), (2, 2), (True,)]:
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                run_checkpoint_benchmark(self.root, counts=counts)
        event = threading.Event(); event.set()
        with self.assertRaises(TranslationCancelledError):
            run_checkpoint_benchmark(self.root, cancel_event=event)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == '__main__':
    unittest.main()

"""Deferred summaries remain disposable under mutation, failure and restart."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from src.checkpoint import CheckpointManager


class CheckpointIndexTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='emt-checkpoint-index-')
        self.addCleanup(temporary.cleanup)
        self.manager = CheckpointManager(temporary.name, log=Mock())

    def seed(self, chapter_id):
        state = self.manager.create_state(chapter_id, ['source', 'next'], source_type='wct')
        self.manager.save(state)
        return state

    def test_chunk_saves_defer_snapshot_and_do_not_publish_unsaved_mutations(self):
        state = self.seed('arc7_chapter75B')
        self.manager.list_summaries()
        snapshot = self.manager._index_path.read_bytes()
        state.current_index = 1
        state.translated_paragraphs[0] = 'Kayıtlı çeviri'
        self.manager.save(state)
        self.assertEqual(self.manager._index_path.read_bytes(), snapshot)
        state.current_index = 2  # A live state is not the summary cache.
        summary, = self.manager.list_summaries()
        self.assertEqual(summary.current_index, 1)
        self.assertEqual(json.loads(self.manager._index_path.read_text())[state.chapter_id]['current_index'], 1)

    def test_query_after_local_save_includes_other_writer_changes_and_deletes(self):
        first = self.seed('arc7_chapter0')
        second = self.seed('arc7_chapter11.5')
        third = self.seed('arc7_chapter75B')
        self.manager.list_summaries()
        other = CheckpointManager(str(self.manager.checkpoint_dir), log=Mock())
        updated = other.load(second.chapter_id)
        updated.translated_paragraphs[0] = 'Başka yazar'
        updated.current_index = 1
        other.save(updated)
        other.delete(third.chapter_id)
        first.current_index = 1
        first.translated_paragraphs[0] = 'Yerel yazar'
        self.manager.save(first)
        summaries = {s.chapter_id: s for s in self.manager.list_summaries()}
        self.assertEqual(set(summaries), {first.chapter_id, second.chapter_id})
        self.assertEqual([s.current_index for s in summaries.values()], [1, 1])
        self.assertEqual(set(json.loads(self.manager._index_path.read_text())), set(summaries))

    def test_failed_snapshot_write_keeps_checkpoint_and_is_retried_on_next_query(self):
        state = self.seed('arc7_chapter0')
        self.manager.list_summaries()
        snapshot = self.manager._index_path.read_bytes()
        state.translated_paragraphs[0] = 'Yeni kayıt'
        state.current_index = 1
        self.manager.save(state)
        replace = os.replace

        def fail_snapshot(source, target):
            if Path(target) == self.manager._index_path:
                raise OSError('snapshot unavailable')
            return replace(source, target)

        with patch('src.checkpoint.os.replace', side_effect=fail_snapshot):
            self.assertEqual(self.manager.list_summaries()[0].current_index, 1)
        self.assertEqual(self.manager._index_path.read_bytes(), snapshot)
        self.assertFalse(list(self.manager.checkpoint_dir.glob('*.tmp')))
        self.assertEqual(self.manager.load(state.chapter_id).current_index, 1)
        self.manager.list_summaries()
        self.assertEqual(json.loads(self.manager._index_path.read_text())[state.chapter_id]['current_index'], 1)

    def test_restart_and_corrupt_source_ignore_stale_completed_snapshot(self):
        state = self.seed('arc7_chapter11.5')
        self.manager.list_summaries()
        self.manager.delete(state.chapter_id)
        restarted = CheckpointManager(str(self.manager.checkpoint_dir), log=Mock())
        self.assertEqual(restarted.list_summaries(), [])
        state = self.seed('arc7_chapter75B')
        self.manager.list_summaries()
        self.manager._get_path(state.chapter_id).write_text('{broken')
        self.assertEqual(self.manager.list_summaries(), [])
        self.assertEqual(CheckpointManager(str(self.manager.checkpoint_dir), log=Mock()).list_summaries(), [])


if __name__ == '__main__':
    unittest.main()

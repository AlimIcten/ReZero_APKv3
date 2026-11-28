"""Title/output stages and non-destructive checkpoint schema migration."""
import json
import os
from threading import Event
from unittest.mock import AsyncMock, patch

import test_regressions as fixtures
from src.checkpoint import CheckpointManager, TranslationState
from src.exceptions import (AndroidExportError, CheckpointCorruptedError, CheckpointError,
                            EPUBError, TranslationCancelledError, TranslationError)
from src.translator import TranslationResult


class WorkflowTests(fixtures.IsolatedFixtures):
    pipeline = fixtures.PipelineRegressions.pipeline

    def legacy(self, version=2):
        state = self.state()
        state.chapter_title = 'Chapter 1: Beginning'
        state.translated_chapter_title = 'Bölüm 1: Başlangıç'
        state.translated_paragraphs = ['Birinci çeviri', 'İkinci çeviri']
        state.current_index = 2
        state.status = 'completed'
        state.total_tokens = 123
        data = state.to_dict()
        if version < 3:
            for key in ('title_status', 'arc_title_status', 'text_status', 'epub_status', 'export_status'):
                data.pop(key)
        else:
            data.update(title_status='completed', text_status='completed', epub_status='completed', export_status='not_required')
        data.pop('chapter_key')
        data['schema_version'] = version
        path = self.cp._get_path(state.chapter_id)
        raw = json.dumps(data, ensure_ascii=False).encode('utf-8')
        path.write_bytes(raw)
        return path, raw

    def test_legacy_migration_read_is_non_destructive_and_backup_survives_saves(self):
        for version in (1, 2, 3):
            with self.subTest(version=version):
                self.cp.delete_all()
                path, raw = self.legacy(version)
                state = self.cp.load(path.stem)
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(state.schema_version, TranslationState.schema_version)
                self.assertEqual(state.text_status, 'completed')
                self.assertEqual(state.title_status, 'completed')
                self.assertEqual(state.total_tokens, 123)
                self.cp.save(state, backup=False)
                state.total_tokens += 1
                self.cp.save(state)
                backup = self.cp._get_schema_backup_path(state.chapter_id, version)
                self.assertEqual(backup.read_bytes(), raw)
                self.assertEqual(len(self.cp.list_summaries()), 1)
                # Rollback is possible without translating or changing chapter identities.
                path.write_bytes(backup.read_bytes())
                restored = CheckpointManager(str(self.cp.checkpoint_dir)).load(state.chapter_id)
                self.assertEqual(restored.total_tokens, 123)
                self.assertEqual(restored.translated_paragraphs, ['Birinci çeviri', 'İkinci çeviri'])
                self.assertTrue(self.cp.delete(state.chapter_id))
                self.assertFalse(backup.exists())

    def test_failed_migration_keeps_old_main_file_and_can_retry(self):
        path, raw = self.legacy()
        state = self.cp.load(path.stem)
        replace = os.replace
        def fail_main(source, target):
            if target == path:
                raise OSError('disk full')
            return replace(source, target)
        with patch('src.checkpoint.os.replace', side_effect=fail_main):
            with self.assertRaises(CheckpointError):
                self.cp.save(state)
        self.assertEqual(path.read_bytes(), raw)
        self.assertFalse(list(self.cp.checkpoint_dir.glob('*.tmp')))
        self.cp.save(state)
        self.assertEqual(json.loads(path.read_text())['schema_version'], TranslationState.schema_version)
        self.assertEqual(self.cp._get_schema_backup_path(state.chapter_id, 2).read_bytes(), raw)

    def test_legacy_completed_without_title_is_not_presented_as_complete(self):
        path, raw = self.legacy()
        data = json.loads(raw)
        data['translated_chapter_title'] = ''
        path.write_text(json.dumps(data))
        restored = self.cp.load(path.stem)
        self.assertFalse(restored.is_complete)
        self.assertEqual(restored.title_status, 'pending')
        self.assertEqual(restored.text_status, 'completed')

    def test_stage_values_and_schema_boolean_are_rejected(self):
        for key in ('title_status', 'arc_title_status', 'text_status', 'epub_status', 'export_status'):
            for bad in ([], None, 'unknown'):
                with self.subTest(key=key, bad=bad):
                    state = self.state(); setattr(state, key, bad)
                    with self.assertRaises(CheckpointCorruptedError): self.cp.save(state)
        with self.assertRaises(CheckpointCorruptedError):
            TranslationState.from_dict({'schema_version': True})

    def test_mark_completed_rejects_failed_or_missing_title(self):
        for failed in (False, True):
            state = self.state(); state.chapter_title = 'Chapter 1: Beginning'
            state.translated_paragraphs = ['Bir', 'İki']
            if failed:
                state.translated_chapter_title = 'Başlangıç'; state.title_status = 'failed'
            with self.assertRaises(CheckpointError): self.cp.mark_completed(state)

    async def test_title_failure_keeps_completed_text_and_retry_only_translates_title(self):
        state = self.state(); state.chapter_title = 'Chapter 1: Beginning'; self.cp.save(state)
        pipeline = self.pipeline()
        pipeline.translator.translate_title.side_effect = TranslationError('TITLE_TRANSLATION_FAILED')
        with patch('src.pipeline.build_epub_from_state') as build:
            self.assertFalse(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
            build.assert_not_called()
        restored = self.cp.load(state.chapter_id)
        self.assertEqual(restored.status, 'failed')
        self.assertEqual(restored.title_status, 'failed')
        self.assertEqual(restored.text_status, 'completed')
        self.assertEqual(restored.translated_paragraphs, ['Çevrildi', 'Çevrildi'])
        retry = self.pipeline()
        self.assertTrue(await retry.translate_chapter(arc_number=7, relative_index=1, source='wct'))
        retry.translator.translate_title.assert_awaited_once()
        retry.translator.translate_batch.assert_not_awaited()
        retry.translator.extract_new_glossary_terms.assert_not_awaited()
        restored = self.cp.load(state.chapter_id)
        self.assertEqual((restored.title_status, restored.text_status, restored.epub_status, restored.export_status),
                         ('completed', 'completed', 'completed', 'not_required'))

    async def test_invalid_empty_or_source_language_title_is_not_success(self):
        original = 'A sufficiently long unchanged English chapter title'
        for title in ('', '日本語', 'Bölüm 1: ' + original):
            with self.subTest(title=title):
                self.cp.delete_all()
                state = self.state(); state.chapter_title = original; self.cp.save(state)
                pipeline = self.pipeline(); pipeline.translator.translate_title.return_value = title
                self.assertFalse(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
                self.assertEqual(self.cp.load(state.chapter_id).title_status, 'failed')

    async def test_arc_title_failure_and_retry_preserves_other_translation(self):
        state = self.state(); state.source_type = 'syosetu'; state.arc_title = '第七章'
        state.chapter_title = '始まり'; self.cp.save(state)
        pipeline = self.pipeline()
        pipeline.translator.translate_title.side_effect = [TranslationError('TITLE_TRANSLATION_FAILED'), 'Bölüm 1: Başlangıç']
        self.assertFalse(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='syosetu'))
        restored = self.cp.load(state.chapter_id)
        self.assertEqual(restored.arc_title_status, 'failed')
        self.assertEqual(restored.title_status, 'completed')
        self.assertEqual(restored.text_status, 'completed')
        retry = self.pipeline(); retry.translator.translate_title.return_value = 'Yedinci Arc'
        self.assertTrue(await retry.translate_chapter(arc_number=7, relative_index=1, source='syosetu'))
        retry.translator.translate_title.assert_awaited_once()
        self.assertTrue(retry.translator.translate_title.call_args.kwargs['is_arc_title'])
        retry.translator.translate_batch.assert_not_awaited()

    async def test_epub_failure_retry_does_not_initialize_api(self):
        state = self.state(); state.translated_chapter_title = 'Bölüm 1: Başlangıç'
        state.translated_paragraphs = ['Bir', 'İki']; self.cp.mark_completed(state)
        pipeline = self.pipeline()
        with patch('src.pipeline.build_epub_from_state', side_effect=EPUBError('disk full')):
            self.assertFalse(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
        restored = self.cp.load(state.chapter_id)
        self.assertEqual((restored.text_status, restored.epub_status), ('completed', 'failed'))
        with patch.object(pipeline, '_ensure_translator', side_effect=AssertionError('API forbidden')):
            self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))

    async def test_export_failure_is_separate_and_reuses_existing_epub(self):
        state = self.state(); state.translated_chapter_title = 'Bölüm 1: Başlangıç'
        state.translated_paragraphs = ['Bir', 'İki']; self.cp.mark_completed(state)
        pipeline = self.pipeline()
        with patch('src.pipeline.platform', 'android'), patch('src.pipeline._export_epub_to_android', side_effect=AndroidExportError('FAILED', 'fixture')):
            self.assertFalse(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
        restored = self.cp.load(state.chapter_id)
        self.assertEqual((restored.text_status, restored.epub_status, restored.export_status),
                         ('completed', 'completed', 'failed'))
        with patch('src.pipeline.platform', 'android'), patch('src.pipeline._export_epub_to_android', return_value='Downloads/test.epub') as export, patch('src.pipeline.build_epub_from_state', side_effect=AssertionError('rebuild forbidden')), patch.object(pipeline, '_ensure_translator', side_effect=AssertionError('API forbidden')):
            self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
            export.assert_called_once()
        self.assertEqual(self.cp.load(state.chapter_id).export_status, 'completed')

    async def test_title_cancellation_saves_interrupted_without_output(self):
        state = self.state(); state.chapter_title = 'Chapter 1: Beginning'; self.cp.save(state)
        pipeline = self.pipeline(); pipeline.translator.translate_title.side_effect = TranslationCancelledError
        with patch('src.pipeline.build_epub_from_state') as build:
            with self.assertRaises(TranslationCancelledError):
                await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct')
            build.assert_not_called()
        self.assertEqual(self.cp.load(state.chapter_id).status, 'interrupted')

    async def test_cancel_after_export_does_not_export_again_on_resume(self):
        state = self.state(); state.translated_chapter_title = 'Bölüm 1: Başlangıç'
        state.translated_paragraphs = ['Bir', 'İki']; self.cp.mark_completed(state)
        pipeline = self.pipeline(); pipeline.cancel_event = Event()
        def export(path):
            pipeline.cancel_event.set()
            return 'Downloads/test.epub'
        with patch('src.pipeline.platform', 'android'), patch('src.pipeline._export_epub_to_android', side_effect=export):
            with self.assertRaises(TranslationCancelledError):
                await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct')
        restored = self.cp.load(state.chapter_id)
        self.assertEqual((restored.status, restored.epub_status, restored.export_status),
                         ('interrupted', 'completed', 'completed'))
        pipeline.cancel_event.clear()
        with patch('src.pipeline.platform', 'android'), patch('src.pipeline._export_epub_to_android', side_effect=AssertionError('export repeated')), patch.object(pipeline, '_ensure_translator', side_effect=AssertionError('API forbidden')):
            self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))

    async def test_title_repair_invalidates_preexisting_epub(self):
        state = self.state(); state.chapter_title = 'Chapter 1: Beginning'
        state.translated_chapter_title = 'Bölüm 1: Başlangıç'
        state.translated_paragraphs = ['Bir', 'İki']; self.cp.mark_completed(state)
        pipeline = self.pipeline()
        self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
        state = self.cp.load(state.chapter_id)
        state.title_status = 'failed'; state.status = 'failed'; self.cp.save(state)
        pipeline.translator.translate_title.return_value = 'Bölüm 1: Yeni Başlık'
        from src.epub_builder import build_epub_from_state
        with patch('src.pipeline.build_epub_from_state', wraps=build_epub_from_state) as build:
            self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
            build.assert_called_once()
        pipeline.translator.translate_batch.assert_not_awaited()
        self.assertEqual(self.cp.load(state.chapter_id).translated_chapter_title, 'Bölüm 1: Yeni Başlık')

    async def test_completed_outputs_do_not_rewrite_checkpoint_or_use_api(self):
        state = self.state(); state.translated_chapter_title = 'Bölüm 1: Başlangıç'
        state.translated_paragraphs = ['Bir', 'İki']; self.cp.mark_completed(state)
        pipeline = self.pipeline()
        self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
        with patch.object(pipeline, '_ensure_translator', side_effect=AssertionError('API forbidden')), patch.object(pipeline.checkpoint, 'save', side_effect=AssertionError('checkpoint rewrite forbidden')), patch('src.pipeline.build_epub_from_state', side_effect=AssertionError('EPUB rewrite forbidden')):
            self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))

    async def test_translator_exhausted_title_attempts_raise_instead_of_returning_source(self):
        for response in ('日本語', '', 'A sufficiently long unchanged English chapter title'):
            with self.subTest(response=response):
                with patch.object(self.translator, '_call_gemini', new=AsyncMock(return_value=(response, 0))), patch.object(self.translator, '_sleep_Responsive', new=AsyncMock()):
                    with self.assertRaises(TranslationError) as caught:
                        await self.translator.translate_title(
                            'A sufficiently long unchanged English chapter title', source_type='wct', chapter_key='1')
                self.assertEqual(caught.exception.code, 'TITLE_TRANSLATION_FAILED')

"""Source-specific progress and complete catalogs, using offline fixtures."""
import json
from copy import deepcopy
from unittest.mock import AsyncMock, patch

import test_regressions as fixtures
from src import config
from src.catalog_refresh import refresh_catalogs_sync
from src.checkpoint import CheckpointManager
from src.exceptions import CheckpointConflictError, ContentParseError
from src.scraper import Chapter, ChapterInfo
from src.toc_manager import TOCManager
from src.update_checker import check_for_new_chapters, get_local_progress


class SourceCatalogTests(fixtures.IsolatedFixtures):
    pipeline = fixtures.PipelineRegressions.pipeline

    def record(self, key, source='wct', done=True):
        state = self.cp.create_state(f'arc7_chapter{key}', ['Source paragraph.'], arc_number=7, source_type=source)
        if done:
            state.translated_paragraphs = ['Çeviri']; state.current_index = 1
            self.cp.mark_completed(state)
        else:
            self.cp.save(state)
        return state

    def catalog(self, keys, source='wct'):
        toc = TOCManager(self.root)
        toc.data[source]['7'] = {key: {'orig': f'Chapter {key}', 'url': f'https://example/chapter-{key}/'} for key in keys}
        toc.data.setdefault('catalogs', {}).setdefault(source, {})['7'] = {
            'complete': True, 'keys': keys, 'fetched_at': '2026-10-27T00:00:00+00:00'}
        self.assertTrue(toc.save())
        return toc

    def progress(self, source='wct'):
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        return get_local_progress(cfg, target_arc=7, source=source)

    def test_sources_coexist_without_changing_existing_storage(self):
        wct = self.record('1', 'wct')
        before = self.cp._get_path(wct.chapter_id).read_bytes()
        syo = self.record('1', 'syosetu')
        self.assertNotEqual(wct.chapter_id, syo.chapter_id)
        self.assertEqual(self.cp._get_path(wct.chapter_id).read_bytes(), before)
        self.assertEqual(self.cp.load_chapter(7, '1', 'wct').source_type, 'wct')
        self.assertEqual(self.cp.load_chapter(7, '1', 'syosetu').source_type, 'syosetu')
        with self.assertRaises(CheckpointConflictError): self.cp.load_chapter(7, '1')

    def test_two_fresh_source_states_allocate_safely_at_save(self):
        wct = self.cp.create_state('arc7_chapter1', ['WCT'], source_type='wct')
        syo = self.cp.create_state('arc7_chapter1', ['Syosetu'], source_type='syosetu')
        self.cp.save(wct); self.cp.save(syo)
        self.assertNotEqual(wct.chapter_id, syo.chapter_id)
        self.assertEqual(len(self.cp.list_all()), 2)
        with self.assertRaises(CheckpointConflictError):
            self.cp.save(self.cp.create_state('arc7_chapter1', ['Other'], source_type='wct'))

    def test_complete_catalog_chooses_gap_before_latest(self):
        self.catalog(['0', '1', '1.5', '2', '3'])
        self.record('1'); self.record('3')
        self.assertEqual(self.progress().next_chapter_to_translate, '0')
        self.record('0')
        self.assertEqual(self.progress().next_chapter_to_translate, '1.5')

    def test_complete_sparse_catalog_does_not_invent_absent_number(self):
        self.catalog(['11', '13']); self.record('11')
        self.assertEqual(self.progress().next_chapter_to_translate, '13')

    def test_complete_catalog_is_evidence_for_earlier_imported_gaps(self):
        self.catalog(['1', '2', '11']); self.record('11')
        self.assertEqual(self.progress().next_chapter_to_translate, '1')

    def test_all_complete_catalog_returns_no_fabricated_next_chapter(self):
        self.catalog(['11', '11.5']); self.record('11'); self.record('11.5')
        result = self.progress()
        self.assertTrue(result.catalog_complete)
        self.assertTrue(result.all_catalog_completed)
        self.assertEqual(result.next_chapter_to_translate, '')

    def test_other_source_completion_and_hints_are_not_shared(self):
        self.record('1', 'wct'); self.catalog(['1', '2'], 'syosetu')
        config.save_user_setting('cached_remote_keys_wct_arc7', ['75A'])
        result = self.progress('syosetu')
        self.assertEqual(result.last_completed_chapter, '0')
        self.assertEqual(result.next_chapter_to_translate, '1')
        self.assertEqual(self.progress('wct').last_completed_chapter, '1')

    def test_new_hint_after_old_complete_snapshot_is_conservative(self):
        self.catalog(['11']); self.record('11')
        config.save_user_setting('cached_remote_keys_wct_arc7', ['18'])
        result = self.progress()
        self.assertEqual(result.next_chapter_to_translate, '12')
        self.assertFalse(result.catalog_complete)
        self.assertFalse(result.all_catalog_completed)

    def test_unfinished_local_text_is_preserved_even_if_removed_from_catalog(self):
        self.catalog(['1']); self.record('1'); self.record('1.5', done=False)
        self.assertEqual(self.progress().next_chapter_to_translate, '1.5')

    def test_notification_uses_each_sources_own_completion(self):
        from src.toc_manager import TOCEntry
        self.record('20', 'wct'); self.record('2', 'syosetu')
        config.save_user_setting('seen_wct_arc7','19'); config.save_user_setting('seen_syo_arc7','1')
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        entries = {'wct': [TOCEntry(7,'20','WCT',source_type='wct')], 'syosetu':[TOCEntry(7,'2','JP',source_type='syosetu')]}
        with patch('src.update_checker.get_config', return_value=cfg), patch('src.update_checker.refresh_catalogs_sync',return_value=entries):
            result = check_for_new_chapters(7)
        self.assertTrue(result.has_new_wct); self.assertTrue(result.has_new_syosetu)
        self.assertEqual((self.progress('wct').last_completed_chapter,self.progress('syosetu').last_completed_chapter),('20','2'))

    async def test_completed_other_source_does_not_skip_requested_translation(self):
        syo = self.record('1', 'syosetu')
        pipeline = self.pipeline()
        chapter = Chapter(index=1, title='Chapter 1: Beginning', arc_number=7,
                          arc_title='', url='https://witchculttranslation.com/chapter-1/',
                          paragraphs=['A source paragraph.'], source_type='wct')
        with patch.object(pipeline, '_fetch_from_source', return_value=chapter):
            self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index='1', source='wct'))
        pipeline.translator.translate_batch.assert_awaited_once()
        self.assertEqual(self.cp.load(syo.chapter_id).source_type, 'syosetu')
        self.assertTrue(self.cp.load_chapter(7, '1', 'wct').is_complete)

    async def test_fallback_reuses_actual_source_without_completing_requested_source(self):
        self.record('1', 'syosetu')
        pipeline = self.pipeline()
        chapter = Chapter(index=1, title='始まり', arc_number=7, arc_title='',
                          url='https://ncode.syosetu.com/n2267be/1/',
                          paragraphs=['日本語'], source_type='syosetu')
        with patch.object(pipeline, '_fetch_from_source', return_value=chapter), patch.object(pipeline, '_ensure_translator', side_effect=AssertionError('API forbidden for completed fallback')):
            self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index='1', source='wct'))
        pipeline.translator.translate_batch.assert_not_awaited()
        self.assertIsNone(self.cp.load_chapter(7, '1', 'wct'))
        self.assertTrue(self.cp.load_chapter(7, '1', 'syosetu').is_complete)

    async def test_syosetu_complete_catalog_reads_all_pages_and_carries_arc_context(self):
        toc = TOCManager(self.root)
        def page(number):
            header = '<div class="p-eplist__chapter-title">第十章</div>' if number == 1 else ''
            next_link = '<a class="c-pager__item--next" href="?p=2">Next</a>' if number < 4 else ''
            return (f'<div class="p-eplist">{header}<div class="p-eplist__sublist">'
                    f'<a class="p-eplist__subtitle" href="/n2267be/{number}/">第十章{number} 『題』</a>'
                    f'</div></div>{next_link}')
        with patch('src.toc_manager.SyosetuScraper._fetch_page', new=AsyncMock(side_effect=[page(n) for n in range(1, 5)])) as fetch, patch('src.scraper.asyncio.sleep', new=AsyncMock()):
            entries = await toc.fetch_and_merge_toc('syosetu', 10, config.Config())
        self.assertEqual(fetch.await_count, 4)
        self.assertEqual([entry.chapter_key for entry in entries], ['1', '2', '3', '4'])
        self.assertEqual(toc.get_catalog_keys('syosetu', 10), ['1', '2', '3', '4'])
        self.assertEqual(TOCManager(self.root).get_catalog_keys('syosetu', 10), ['1', '2', '3', '4'])

    async def test_missing_later_page_does_not_replace_previous_complete_catalog(self):
        toc = self.catalog(['1'], 'syosetu')
        before = toc.cache_path.read_bytes()
        first = '<div class="p-eplist"><div class="p-eplist__chapter-title">第七章</div><div class="p-eplist__sublist"><a class="p-eplist__subtitle" href="/n2267be/1/">第七章１ 『題』</a></div></div><a class="c-pager__item--next">Next</a>'
        with patch('src.toc_manager.SyosetuScraper._fetch_page', new=AsyncMock(side_effect=[first, '<html>Broken page</html>'])), patch('src.scraper.asyncio.sleep', new=AsyncMock()):
            with self.assertRaises(ContentParseError): await toc.fetch_and_merge_toc('syosetu', 7, config.Config())
        self.assertEqual(toc.cache_path.read_bytes(), before)
        self.assertEqual(toc.get_catalog_keys('syosetu', 7), ['1'])

    async def test_catalog_write_failure_keeps_old_snapshot_and_memory(self):
        toc = self.catalog(['1'])
        before = toc.cache_path.read_bytes(); memory = deepcopy(toc.data)
        info = ChapterInfo(index=2, title='Chapter 2', chapter_key='2', arc_number=7, url='https://example/2/')
        with patch('src.toc_manager.WCTScraper.fetch_arc_toc_with_titles', return_value=[info]), patch('src.toc_manager.os.replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError): await toc.fetch_and_merge_toc('wct', 7, config.Config())
        self.assertEqual(toc.cache_path.read_bytes(), before)
        self.assertEqual(toc.data, memory)

    def test_removed_catalog_entry_is_archived_without_ghost_recommendation(self):
        toc = self.catalog(['1'])
        toc.data['wct']['7']['0'] = {'orig': 'Old prolog', 'tr': 'Korunan çeviri'}
        self.assertTrue(toc.save())
        self.assertEqual([entry.chapter_key for entry in toc.get_cached_entries('wct', 7)], ['1'])
        self.assertEqual(toc.data['wct']['7']['0']['tr'], 'Korunan çeviri')
        self.assertEqual(self.progress().next_chapter_to_translate, '1')

    def test_stale_toc_writer_cannot_erase_external_catalog_refresh(self):
        first = self.catalog(['1'])
        stale = TOCManager(self.root)
        current = self.catalog(['1', '2'])
        stale.data['wct']['7']['1']['tr'] = 'Stale local translation'
        self.assertFalse(stale.save())
        self.assertEqual(stale.get_catalog_keys('wct', 7), ['1', '2'])
        self.assertEqual(first.get_catalog_keys('wct', 7), ['1', '2'])
        self.assertEqual(TOCManager(self.root).data['wct'], current.data['wct'])

    def test_bad_catalog_metadata_is_partial_not_complete(self):
        toc = TOCManager(self.root)
        for bad in ({'wct': []}, {'wct': {'7': {'complete': True, 'keys': [[]]}}},
                    {'wct': {'7': {'complete': True, 'keys': ['missing']}}}):
            toc.data['catalogs'] = bad
            self.assertIsNone(toc.get_catalog_keys('wct', 7))
        with self.assertRaises(ValueError): toc.get_cached_entries('unknown-source', 7)

    def test_sync_refresh_bridge_works_outside_event_loop(self):
        wct = ChapterInfo(index=1, chapter_key='1', title='Chapter 1', arc_number=7, url='https://example/1/')
        syo = ChapterInfo(index=1, chapter_key='1', title='第七章１', arc_number=7, url='https://example/1/')
        with patch('src.toc_manager.WCTScraper.fetch_arc_toc_with_titles', return_value=[wct]), patch('src.toc_manager.SyosetuScraper.get_chapter_list', return_value=[syo]):
            result = refresh_catalogs_sync(config.Config(), 7)
        self.assertEqual(set(result), {'wct', 'syosetu'})

    async def test_sync_refresh_bridge_in_running_loop_keeps_successful_source(self):
        wct = ChapterInfo(index=1, chapter_key='1', title='Chapter 1', arc_number=7, url='https://example/1/')
        with patch('src.toc_manager.WCTScraper.fetch_arc_toc_with_titles', return_value=[wct]), patch('src.toc_manager.SyosetuScraper.get_chapter_list', side_effect=RuntimeError('offline')):
            result = refresh_catalogs_sync(config.Config(), 7)
        self.assertEqual(set(result), {'wct'})
        self.assertEqual(TOCManager(self.root).get_catalog_keys('wct', 7), ['1'])
        self.assertIsNone(TOCManager(self.root).get_catalog_keys('syosetu', 7))

    def test_full_checker_uses_catalog_and_reports_partial_failure(self):
        from src.release_tracker import ReleaseTracker
        toc = self.catalog(['1','1.5','2']); self.record('1')
        config.save_user_setting('seen_wct_arc7','1')
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        with patch('src.update_checker.get_config',return_value=cfg), patch('src.update_checker.refresh_catalogs_sync',return_value={'wct':toc.get_cached_entries('wct',7)}):
            result=check_for_new_chapters(7)
        self.assertEqual(result.recommended_chapter,'1.5')
        self.assertEqual(result.catalog_warnings,('syosetu',))
        self.assertEqual(ReleaseTracker(self.root).status()['sources']['wct']['keys'],['1','1.5','2'])

    async def test_empty_or_duplicate_catalog_does_not_gain_complete_marker(self):
        toc = TOCManager(self.root)
        info = ChapterInfo(index=1, title='Chapter 1', url='https://example/1/', chapter_key='1', arc_number=7)
        for entries in ([], [info, info]):
            with self.subTest(size=len(entries)), patch('src.toc_manager.WCTScraper.fetch_arc_toc_with_titles', return_value=entries):
                with self.assertRaises(ValueError): await toc.fetch_and_merge_toc('wct', 7, config.Config())
                self.assertIsNone(toc.get_catalog_keys('wct', 7))
        self.assertFalse(toc.cache_path.exists())

    def test_deleting_cache_removes_stale_complete_snapshot_from_memory(self):
        toc = self.catalog(['1', '2'])
        toc.cache_path.unlink()
        self.assertIsNone(toc.get_catalog_keys('wct', 7))
        self.assertEqual(toc.get_cached_entries('wct', 7), [])

    async def test_title_save_failure_is_not_reported_as_success(self):
        toc = self.catalog(['1'])
        before = toc.cache_path.read_bytes()
        cfg = config.Config(api_keys=[config.APIKeyEntry('fixture', ['test'])], glossary=config.GlossaryConfig(enabled=False))
        with patch.object(toc, 'save', return_value=False):
            with self.assertRaises(OSError): await toc.translate_missing_titles('wct', 7, cfg)
        self.assertEqual(toc.cache_path.read_bytes(), before)

    def test_new_interlude_below_latest_is_notified_once(self):
        self.catalog(['1', '3']); self.record('1'); self.record('3')
        from src.release_tracker import ReleaseTracker
        ReleaseTracker(self.root).observe({'wct': (7, ['1','3'])})
        config.save_user_setting('seen_wct_arc7', '3')
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        def refresh(*args):
            toc = self.catalog(['1', '1.5', '3'])
            return {'wct': toc.get_cached_entries('wct', 7)}
        with patch('src.update_checker.get_config', return_value=cfg), patch('src.update_checker.refresh_catalogs_sync', side_effect=refresh), patch('src.update_checker.fetch_syosetu_latest_chapter_sync', return_value=(7, '0', '')):
            first = check_for_new_chapters(7)
            from src.release_tracker import ReleaseTracker
            ReleaseTracker(self.root).deliver(lambda *args: True)
            second = check_for_new_chapters(7)
        self.assertTrue(first.has_new_wct)
        self.assertEqual(first.wct_latest, '3')
        self.assertIn('1.5', first.notification_title)
        self.assertEqual(first.recommended_chapter, '1.5')
        self.assertFalse(second.has_new_wct)

    def test_prolog_only_catalog_is_not_confused_with_unknown_latest(self):
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        def refresh(*args):
            toc = self.catalog(['0'])
            return {'wct': toc.get_cached_entries('wct', 7)}
        with patch('src.update_checker.get_config', return_value=cfg), patch('src.update_checker.refresh_catalogs_sync', side_effect=refresh), patch('src.update_checker.fetch_syosetu_latest_chapter_sync', return_value=(7, '0', '')):
            first = check_for_new_chapters(7)
            from src.release_tracker import ReleaseTracker
            ReleaseTracker(self.root).deliver(lambda *args: True)
            second = check_for_new_chapters(7)
        self.assertFalse(first.has_new_wct)
        self.assertNotIn('wct', first.catalog_warnings)
        self.assertEqual(first.wct_latest, '0')
        self.assertFalse(second.has_new_wct)

    def test_forced_full_catalog_check_uses_missing_key_even_below_completed_maximum(self):
        self.record('1'); self.record('3')
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        def refresh(*args):
            toc = self.catalog(['1', '2', '3'])
            return {'wct': toc.get_cached_entries('wct', 7)}
        with patch('src.update_checker.get_config', return_value=cfg), patch('src.update_checker.refresh_catalogs_sync', side_effect=refresh), patch('src.update_checker.fetch_syosetu_latest_chapter_sync', return_value=(7, '0', '')):
            result = check_for_new_chapters(7, force_notify_even_if_seen=True)
        self.assertFalse(result.has_new_wct)
        self.assertEqual(result.notification_title, '')
        self.assertEqual(self.progress().next_chapter_to_translate, '2')

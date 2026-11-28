"""Exact identities, collision-safe legacy storage and migration/rollback."""
import json
from unittest.mock import patch

import test_regressions as fixtures
from src.chapter_identity import (normalize_chapter_key, chapter_sort_key, chapter_in_range,
                                  fallback_range, resolve_legacy_key)
from src.checkpoint import CheckpointManager
from src.epub_builder import get_epub_path
from src.exceptions import CheckpointConflictError, ContentParseError
from src.scraper import WCTScraper, format_fixed_turkish_title
from src.toc_manager import TOCManager
from src import config
from tools.migrate_chapter_ids import migrate


class ChapterIdentityTests(fixtures.IsolatedFixtures):
    pipeline = fixtures.PipelineRegressions.pipeline

    def old_checkpoint(self, stored='75.1', actual='75A'):
        state = self.cp.create_state(f'arc7_chapter{stored}', ['Original paragraph.'],
                                     arc_number=7, source_type='wct',
                                     chapter_title=f'Chapter {actual}: Beginning',
                                     source_url=f'https://witchculttranslation.com/chapter-{actual.lower()}/')
        state.translated_chapter_title = f'Ara Bölüm {stored}: Başlangıç'
        state.translated_paragraphs = ['Korunan çeviri']
        state.current_index = 1
        state.status = 'completed'
        state.title_status = state.text_status = state.epub_status = 'completed'
        data = state.to_dict(); data.pop('chapter_key'); data['schema_version'] = 3
        path = self.cp._get_path(state.chapter_id)
        raw = json.dumps(data, ensure_ascii=False).encode()
        path.write_bytes(raw)
        return path, raw

    def test_exact_tokens_are_distinct_and_not_rounded(self):
        keys = ['75A', '75J', '75.1', '75.10', '75.01', '75.12345678901234567890123456789']
        self.assertEqual([normalize_chapter_key(key) for key in keys], keys)
        self.assertEqual(len(set(map(chapter_sort_key, keys))), len(keys))
        self.assertEqual(normalize_chapter_key('00075b'), '75B')
        self.assertEqual(normalize_chapter_key('0'), '0')
        self.assertEqual(normalize_chapter_key('75.0'), '75')

    def test_order_and_ranges_have_explicit_subchapter_policy(self):
        expected = ['75', '75.01', '75.1', '75.10', '75.1234', '75.5', '75A', '75B', '75J', '76']
        self.assertEqual(sorted(reversed(expected), key=chapter_sort_key), expected)
        self.assertTrue(chapter_in_range('75B', '75A', '75J'))
        self.assertFalse(chapter_in_range('75.1', '75A', '75J'))
        self.assertTrue(chapter_in_range('76J', '75', '76', include_trailing=True))
        self.assertFalse(chapter_in_range('76J', '75', '76'))
        self.assertTrue(chapter_in_range('75.1234567892', '75.1234567891', '75.1234567893'))
        with self.assertRaises(ValueError): fallback_range('75A', '75J')

    def test_invalid_identity_is_rejected_instead_of_becoming_zero(self):
        for key in ('', 'nan', 'inf', '-1', '75AA', '75.1B', '1e3', 'x', '../75'):
            with self.subTest(key=key), self.assertRaises(ValueError): normalize_chapter_key(key)

    def test_legacy_metadata_evidence_recovers_letter_and_long_fraction(self):
        self.assertEqual(resolve_legacy_key('75.1', 'Chapter 75A: Title'), '75A')
        self.assertEqual(resolve_legacy_key('75.10', '', 'https://example/chapter-75j/'), '75J')
        self.assertEqual(resolve_legacy_key('75.12', 'Chapter 75.12345: Title'), '75.12345')
        self.assertEqual(resolve_legacy_key('75.1', 'Unknown title'), '75.1')
        with self.assertRaises(ValueError):
            resolve_legacy_key('75.1', 'Chapter 75A: Title', 'https://example/chapter-75-1/')

    def test_checkpoint_resolves_legacy_letter_without_renaming_or_overwriting(self):
        path, raw = self.old_checkpoint()
        restored = self.cp.load_chapter(7, '75A')
        self.assertEqual(restored.chapter_id, 'arc7_chapter75.1')
        self.assertEqual(restored.chapter_key, '75A')
        self.assertEqual(path.read_bytes(), raw)
        self.assertIsNone(self.cp.load_chapter(7, '75.1'))
        numeric = self.cp.create_state('arc7_chapter75.1', ['Other source.'], arc_number=7)
        self.assertEqual(numeric.chapter_id, 'arc7_chapter75.1~exact')
        self.cp.save(numeric)
        self.assertEqual(self.cp.load_chapter(7, '75.1').chapter_id, numeric.chapter_id)
        self.assertEqual(self.cp.load_chapter(7, '75A').translated_paragraphs, ['Korunan çeviri'])
        self.assertEqual(path.read_bytes(), raw)

    def test_migration_has_permanent_schema3_backup_and_can_roll_back(self):
        path, raw = self.old_checkpoint()
        state = self.cp.load_chapter(7, '75A'); self.cp.save(state)
        state.total_tokens += 10; self.cp.save(state)
        backup = self.cp._get_schema_backup_path(state.chapter_id, 3)
        self.assertEqual(backup.read_bytes(), raw)
        self.assertEqual(json.loads(path.read_text())['chapter_key'], '75A')
        path.write_bytes(backup.read_bytes())
        old = CheckpointManager(str(self.cp.checkpoint_dir)).load_chapter(7, '75A')
        self.assertEqual(old.translated_paragraphs, ['Korunan çeviri'])
        self.assertEqual(old._loaded_schema_version, 3)

    def test_corrupt_legacy_letter_recovers_backup_before_creating_new_chapter(self):
        path, raw = self.old_checkpoint()
        self.cp._get_backup_path(path.stem).write_bytes(raw)
        path.write_text('{bad')
        restored = self.cp.load_chapter(7, '75A')
        self.assertEqual(restored.translated_paragraphs, ['Korunan çeviri'])
        self.assertEqual(path.read_bytes(), raw)

    def test_duplicate_exact_identity_is_reported_without_merging(self):
        path, raw = self.old_checkpoint()
        other = self.cp.create_state('arc7_chapter75A', ['Different source.'], arc_number=7)
        self.cp.save(other)
        with self.assertRaises(CheckpointConflictError): self.cp.load_chapter(7, '75A')
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(len(self.cp.list_all()), 2)

    def test_epub_paths_preserve_legacy_output_on_alias_collision(self):
        path, raw = self.old_checkpoint()
        legacy_output = self.root / 'ReZero_WCT_Arc7_Chap75.1.epub'
        legacy_output.write_bytes(b'old-book')
        letter = self.cp.load_chapter(7, '75A')
        numeric = self.cp.create_state('arc7_chapter75.1', ['Other source.'], arc_number=7, source_type='wct')
        letter_path = get_epub_path(letter, str(self.root), '75A')
        numeric_path = get_epub_path(numeric, str(self.root), '75.1')
        self.assertEqual(len({legacy_output, letter_path, numeric_path}), 3)
        self.assertEqual(legacy_output.read_bytes(), b'old-book')

    async def test_legacy_completed_letter_resumes_without_api_and_preserves_old_epub(self):
        path, raw = self.old_checkpoint()
        pipeline = self.pipeline()
        output = self.root / 'books'; output.mkdir()
        old_book = output / 'ReZero_WCT_Arc7_Chap75.1.epub'; old_book.write_bytes(b'old-book')
        with patch.object(pipeline, '_ensure_translator', side_effect=AssertionError('API forbidden')):
            self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index='75A', source='wct'))
        self.assertEqual(old_book.read_bytes(), b'old-book')
        self.assertTrue((output / 'ReZero_WCT_Arc7_Chap75A.epub').is_file())
        self.assertEqual(self.cp.load_chapter(7, '75A').chapter_key, '75A')

    def test_toc_migration_preserves_translation_and_original_backup(self):
        toc = TOCManager(self.root)
        old = {'wct': {'7': {'75.1': {'orig': 'Chapter 75A: Title', 'tr': 'Ara Bölüm 75.1: Başlık', 'url': 'https://example/chapter-75a/'},
                             '75.10': {'orig': 'Chapter 75J: Title', 'tr': '', 'url': 'https://example/chapter-75j/'}}}}
        toc.cache_path.write_text(json.dumps(old))
        toc = TOCManager(self.root)
        self.assertEqual([entry.chapter_key for entry in toc.get_cached_entries('wct', 7)], ['75A', '75J'])
        self.assertEqual(toc.get_cached_entries('wct', 7)[0].translated_title, 'Ara Bölüm 75A: Başlık')
        self.assertEqual(json.loads(toc.cache_path.read_text()), old)
        self.assertTrue(toc.save()); self.assertTrue(toc.save())
        backup = toc.cache_path.with_name(toc.cache_path.name + '.identity-v1.backup')
        self.assertEqual(json.loads(backup.read_text()), old)
        self.assertEqual(json.loads(toc.cache_path.read_text())['_chapter_identity_version'], 2)
        toc.cache_path.write_bytes(backup.read_bytes())
        self.assertEqual(TOCManager(self.root).get_cached_entries('wct', 7)[0].chapter_key, '75A')

    def test_toc_collision_blocks_saving_and_keeps_original_file(self):
        toc = TOCManager(self.root)
        raw = json.dumps({'wct': {'7': {'75.1': {'orig': 'Chapter 75A'}, '75A': {'orig': 'Chapter 75A'}}}})
        toc.cache_path.write_text(raw)
        toc = TOCManager(self.root)
        with self.assertRaises(ValueError): toc.get_cached_entries('wct', 7)
        self.assertFalse(toc.save())
        self.assertEqual(toc.cache_path.read_text(), raw)

    def test_failed_toc_migration_write_keeps_original_and_retry_works(self):
        toc = TOCManager(self.root)
        old = {'wct': {'7': {'75.1': {'orig': 'Chapter 75A: Title'}}}}
        raw = json.dumps(old); toc.cache_path.write_text(raw)
        toc = TOCManager(self.root)
        with patch('src.toc_manager.os.replace', side_effect=OSError('disk full')):
            self.assertFalse(toc.save())
        self.assertEqual(toc.cache_path.read_text(), raw)
        self.assertFalse(list(self.root.glob('*.tmp')))
        self.assertTrue(toc.save())
        self.assertEqual(TOCManager(self.root).get_cached_entries('wct', 7)[0].chapter_key, '75A')

    def test_invalid_or_conflicting_report_does_not_apply_partial_migration(self):
        path, raw = self.old_checkpoint()
        other = self.cp.create_state('arc7_chapter75A', ['Source.'], arc_number=7, source_type='wct'); self.cp.save(other)
        report = migrate(self.cp.checkpoint_dir, apply=True)
        self.assertTrue(report['errors']); self.assertEqual(report['applied'], 0)
        self.assertEqual(path.read_bytes(), raw)

    async def test_wct_parser_keeps_alphabetic_and_decimal_keys_distinct(self):
        html = '<div class="entry-content">' + ''.join(
            f'<a href="/chapter-{key.lower()}/">Chapter {key}: Title</a>'
            for key in ['75A', '75J', '75.1', '75.12345']) + '</div>'
        scraper = WCTScraper(delay_between_requests=0)
        with patch.object(scraper, '_fetch_html', return_value=html):
            entries = await scraper.fetch_arc_toc_with_titles(7)
        self.assertEqual({entry.chapter_key for entry in entries}, {'75A', '75J', '75.1', '75.12345'})
        self.assertEqual(format_fixed_turkish_title('75A', 'Ara Bölüm 75A: Başlık'), 'Ara Bölüm 75A: Başlık')

    async def test_wct_duplicate_explicit_key_is_not_fabricated_as_other_chapter(self):
        html = '<div class="entry-content"><a href="/one/">Chapter 75A: One</a><a href="/two/">Chapter 75A: Two</a></div>'
        scraper = WCTScraper(delay_between_requests=0)
        with patch.object(scraper, '_fetch_html', return_value=html):
            with self.assertRaises(ContentParseError): await scraper.fetch_arc_toc_with_titles(7)

    async def test_wct_split_number_with_stale_digit_links_keeps_99_distinct_from_9(self):
        html = '''<div class="entry-content"><ul>
            <li><a href="/chapter-9/">Chapter 9: Earlier</a></li>
            <li><a href="/chapter-98/">Chapter 98: Before</a></li>
            <li><a href="/chapter-99/">Chapter </a><a href="/chapter-98/">9</a><a href="/chapter-98/">9</a><a href="/chapter-99/">: Split title</a></li>
            </ul></div>'''
        scraper = WCTScraper(delay_between_requests=0)
        with patch.object(scraper, '_fetch_html', return_value=html):
            entries = await scraper.fetch_arc_toc_with_titles(7)
        self.assertEqual([entry.chapter_key for entry in entries], ['9', '98', '99'])
        self.assertTrue(entries[-1].url.endswith('/chapter-99/'))
        self.assertEqual(entries[-1].title, 'Chapter 99: Split title')

    async def test_wct_inline_markup_does_not_split_letter_or_decimal_identity(self):
        html = '''<div class="entry-content">
            <a href="/letter/">Chapter <b>75</b><i>B</i>: Letter</a>
            <a href="/fraction/">Chapter <b>11</b><i>.</i><b>5</b>: Fraction</a>
            </div>'''
        scraper = WCTScraper(delay_between_requests=0)
        with patch.object(scraper, '_fetch_html', return_value=html):
            entries = await scraper.fetch_arc_toc_with_titles(7)
        self.assertEqual([entry.chapter_key for entry in entries], ['75B', '11.5'])

    async def test_wct_neighbouring_chapter_links_do_not_share_parent_identity(self):
        html = '''<div class="entry-content"><p>
            <a href="/chapter-9/">Chapter 9: Earlier</a><br>
            <a href="/chapter-10/">Chapter 10: Next</a>
            </p></div>'''
        scraper = WCTScraper(delay_between_requests=0)
        with patch.object(scraper, '_fetch_html', return_value=html):
            entries = await scraper.fetch_arc_toc_with_titles(7)
        self.assertEqual([entry.chapter_key for entry in entries], ['9', '10'])

    def test_resume_uses_exact_identity_for_earlier_unfinished_letter(self):
        from src.update_checker import get_local_progress
        for key, done in [('75A', True), ('75B', False), ('75J', True)]:
            state = self.cp.create_state(f'arc7_chapter{key}', ['Source.'], arc_number=7)
            if done:
                state.translated_paragraphs = ['Çeviri']; state.current_index = 1; self.cp.mark_completed(state)
            else: self.cp.save(state)
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        self.assertEqual(get_local_progress(cfg, target_arc=7).next_chapter_to_translate, '75B')

    def test_legacy_remote_hint_does_not_invent_missing_numeric_alias(self):
        from src.update_checker import get_local_progress
        self.old_checkpoint()
        config.save_user_setting('cached_remote_keys_arc7', ['75.1'])
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        self.assertEqual(get_local_progress(cfg, target_arc=7).next_chapter_to_translate, '76')
        toc = TOCManager(self.root)
        toc.data['wct']['7'] = {'75.1': {'orig': 'Chapter 75.1: A distinct numeric chapter'}}
        toc.save()
        self.assertEqual(get_local_progress(cfg, target_arc=7).next_chapter_to_translate, '75.1')

    def test_migration_report_and_apply_do_not_rename_or_expose_text(self):
        path, raw = self.old_checkpoint()
        report = migrate(self.cp.checkpoint_dir)
        self.assertFalse(report['errors']); self.assertFalse(report['review_required'])
        self.assertNotIn('Korunan çeviri', json.dumps(report))
        self.assertEqual(path.read_bytes(), raw)
        applied = migrate(self.cp.checkpoint_dir, apply=True)
        self.assertEqual(applied['applied'], 1)
        self.assertTrue(path.exists())
        self.assertEqual(migrate(self.cp.checkpoint_dir, apply=True)['applied'], 0)
        self.assertEqual(migrate(self.cp.checkpoint_dir, {'arc7_chapter75.1': '75A'}, apply=True)['applied'], 0)

    def test_ambiguous_migration_needs_explicit_mapping_and_collision_is_rejected(self):
        path, raw = self.old_checkpoint(actual='75.1')
        report = migrate(self.cp.checkpoint_dir, apply=True)
        self.assertTrue(report['review_required']); self.assertEqual(report['applied'], 0)
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(migrate(self.cp.checkpoint_dir, {'arc7_chapter75.1': '75.1'}, apply=True)['applied'], 1)
        duplicate = self.cp.create_state('arc7_chapter75A', ['Source.'], arc_number=7); self.cp.save(duplicate)
        report = migrate(self.cp.checkpoint_dir, {'arc7_chapter75.1': '75A'}, apply=True)
        self.assertTrue(report['errors']); self.assertEqual(report['applied'], 0)

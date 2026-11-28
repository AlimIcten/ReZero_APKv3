"""Offline behavior and failure-path tests; no real API keys or remote I/O."""
import asyncio
import gzip
import json
import logging
import os
import sys
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config, http_pool
from src.api_manager import APIKeyManager, APIKeySlot
from src.checkpoint import CheckpointManager, TranslationState
from src.epub_builder import EPUBBuilder
from src.exceptions import (APIHTTPError, CheckpointConflictError, CheckpointCorruptedError, CheckpointError, EmptyResponseError, EPUBError,
    ModelCooldownError, PageNotFoundError, RateLimitError, ScrapingError,
    ScrapingHTTPError, TranslationCancelledError)
from src.glossary import Glossary
from src.logger import SensitiveLogFilter, mask_secret, mask_url
from src.pipeline import TranslationPipeline, _compute_contiguous_index, _sanitize_untranslated_in_state
from src.rate_limiter import RateLimiter, interruptible_sleep
from src.scraper import (SyosetuScraper, WCTScraper, _decompress_limited,
    _validated_source_url, format_fixed_turkish_title, normalize_chapter_key, strip_raw_title_prefix)
from src.translator import GeminiTranslator, TranslationResult, _post_json_sync, is_untranslated_output
from test_stress_suite import inline_to_thread


REAL_PLATFORM_PATHS = config.get_platform_paths


class IsolatedFixtures(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.paths = (self.root,) * 5
        for target in ('src.config.get_platform_paths', 'src.pipeline.get_platform_paths', 'src.glossary.get_platform_paths', 'src.catalog_refresh.get_platform_paths'):
            p = patch(target, return_value=self.paths); p.start(); self.addCleanup(p.stop)
        for target, value in [('asyncio.to_thread', inline_to_thread), ('src.config._config', None), ('src.glossary._glossary', None), ('src.rate_limiter._rate_limiter', None)]:
            p = patch(target, value); p.start(); self.addCleanup(p.stop)
        p = patch.dict(os.environ, {}, clear=False); p.start(); self.addCleanup(p.stop)
        p = patch('src.config._load_env_file'); p.start(); self.addCleanup(p.stop)
        p = patch('socket.create_connection', side_effect=AssertionError('Unexpected network')); p.start(); self.addCleanup(p.stop)
        self.cp = CheckpointManager(str(self.root / 'cp'))
        self.manager = APIKeyManager([APIKeySlot('test1', ['first', 'second']), APIKeySlot('test2', ['first', 'second'])])
        self.translator = GeminiTranslator(self.manager, RateLimiter(120, 0))

    def state(self):
        return self.cp.create_state('arc7_chapter1', ['A long source sentence to translate.', 'Second sentence.'], arc_number=7, source_type='wct')


class Sandbox(IsolatedFixtures):
    def test_checkpoint_legacy_migration(self):
        st = TranslationState.from_dict({'chapter_id': '1', 'original_paragraphs': ['a', 'b']})
        self.cp.save(st)
        self.assertEqual(self.cp.load('1').translated_paragraphs, ['', ''])

    def test_checkpoint_rejects_bad_types(self):
        for field, value in [('translated_paragraphs', 'xx'), ('original_paragraphs', [None, 'a']), ('current_index', True), ('total_paragraphs', -1), ('chapter_id', 42)]:
            with self.subTest(field=field):
                st = self.state(); setattr(st, field, value)
                with self.assertRaises(CheckpointCorruptedError): self.cp.save(st)

    def test_checkpoint_future_version(self):
        with self.assertRaises(CheckpointCorruptedError): TranslationState.from_dict({'schema_version': 999})

    def test_checkpoint_recovery_restores_disk_and_summary(self):
        st = self.state(); self.cp.save(st)
        st.current_index = 1; st.translated_paragraphs[0] = 'Türkçe'; self.cp.save(st)
        self.cp._get_path(st.chapter_id).write_text('{bad')
        self.assertEqual(self.cp.load(st.chapter_id).current_index, 0)
        self.assertEqual(self.cp._read_state(self.cp._get_path(st.chapter_id)).current_index, 0)
        self.assertEqual(self.cp.list_summaries()[0].current_index, 0)

    def test_checkpoint_resume_listing_recovers_backup(self):
        st = self.state(); self.cp.save(st); self.cp.save(st)
        self.cp._get_path(st.chapter_id).write_text('{bad')
        self.assertEqual(len(self.cp.list_interrupted()), 1)
        self.assertEqual(len(self.cp.list_all()), 1)

    def test_checkpoint_both_copies_corrupt(self):
        st = self.state(); self.cp.save(st); self.cp.save(st)
        for p in (self.cp._get_path(st.chapter_id), self.cp._get_backup_path(st.chapter_id)): p.write_text('null')
        with self.assertRaises(CheckpointCorruptedError): self.cp.load(st.chapter_id)

    def test_checkpoint_failed_write_preserves_previous(self):
        st = self.state(); self.cp.save(st)
        with patch('src.checkpoint.os.replace', side_effect=OSError('disk full')):
            with self.assertRaises(Exception): self.cp.save(st)
        self.assertIsNotNone(self.cp.load(st.chapter_id))
        self.assertFalse(list(self.cp.checkpoint_dir.glob('*.tmp')))

    def test_checkpoint_stats_delete(self):
        st = self.state(); self.cp.save(st)
        self.assertEqual(self.cp.get_stats()['in_progress'], 1)
        self.assertTrue(self.cp.delete(st.chapter_id)); self.assertFalse(self.cp.delete(st.chapter_id))
        self.assertEqual(self.cp.get_stats()['total'], 0)

    def test_contiguous_short_translation_list(self):
        st = self.state(); st.translated_paragraphs = ['Türkçe']
        self.assertEqual(_compute_contiguous_index(st), 1)

    def test_sanitize_untranslated(self):
        st = self.state(); st.translated_paragraphs = [st.original_paragraphs[0], '日本語']
        self.assertEqual(_sanitize_untranslated_in_state(st), 2)
        self.assertEqual(st.translated_paragraphs, ['', ''])

    def test_untranslated_check_keeps_vocal_dialogue_but_rejects_english_prose(self):
        for body in ('Au―! Uuu―, Uuuu―!!', 'Aaaah――! Hmmm...',
                     'Egh, raegh, eem, gh…', '――――――――――――――'):
            text = f'A speaker with a long name: [{body}]'
            with self.subTest(body=body):
                self.assertFalse(is_untranslated_output(text, text, 'wct'))
                self.assertTrue(is_untranslated_output(text, '', 'wct'))
                self.assertTrue(is_untranslated_output(text, 'ああ', 'wct'))
        for body in ('Please do not leave me!', 'He', 'Hi!', 'I', 'rough', 'rain', 'go', 'who'):
            text = f'A speaker with a long name: [{body}]'
            with self.subTest(body=body):
                self.assertTrue(is_untranslated_output(text, text, 'wct'))

    def test_resume_sanitizer_preserves_valid_vocal_dialogue(self):
        vocal = 'A speaker: [Au―! Uuu―, Uuuu―!!]'
        prose = 'This complete English sentence still needs translation.'
        state = self.cp.create_state('arc7_chapter1', [vocal, prose], source_type='wct')
        state.translated_paragraphs = [vocal, prose]
        self.assertEqual(_sanitize_untranslated_in_state(state), 1)
        self.assertEqual(state.translated_paragraphs, [vocal, ''])

    async def test_vocal_dialogue_does_not_retry_or_rotate_an_accepted_response(self):
        vocal = 'A speaker: [Au―! Uuu―, Uuuu―!!]'
        with patch.object(self.translator, '_call_gemini',
                          new=AsyncMock(return_value=(f'[1] {vocal}', 17))) as call, \
                patch.object(self.translator, '_sleep_Responsive', new=AsyncMock()) as sleep:
            result = await self.translator._translate_chunk([(0, vocal)], 'wct')
        self.assertEqual(result[0][1].translated, vocal)
        call.assert_awaited_once()
        sleep.assert_not_awaited()

    def test_api_strict_priority_and_quota_rotation(self):
        first = self.manager.get_next(); self.assertEqual(first.key, 'test1')
        self.manager.mark_rate_limited(first)
        self.assertEqual(self.manager.get_next().key, 'test2')
        self.manager.mark_model_unavailable('first')
        self.assertEqual(self.manager.get_next().model_name, 'second')

    def test_api_cooldown_recovery(self):
        with patch('src.api_manager.time.monotonic', return_value=100):
            self.manager.mark_model_unavailable('first', cooldown=10)
            self.manager.mark_model_unavailable('second', cooldown=10)
            with self.assertRaises(ModelCooldownError): self.manager.get_next()
        with patch('src.api_manager.time.monotonic', return_value=111):
            self.assertEqual(self.manager.get_next().model_name, 'first')

    def test_api_usage(self):
        first = self.manager.get_next(); self.manager.confirm_usage(first)
        self.assertEqual(first.requests_count, 1)
        self.assertEqual(first.slot.daily_requests, 1)
        self.assertEqual(self.manager.get_stats()['total_combinations'], 4)

    async def test_rate_window_exact_boundary(self):
        limiter = RateLimiter(1, 0)
        with patch('src.rate_limiter.time.monotonic', return_value=100): await limiter.acquire()
        with patch('src.rate_limiter.time.monotonic', return_value=160):
            self.assertEqual(limiter.get_remaining_rpm(), 1)
            await limiter.acquire()
            self.assertEqual(len(limiter._request_timestamps), 1)

    async def test_rate_cancel(self):
        event = Event(); event.set()
        with self.assertRaises(TranslationCancelledError): await self.translator.rate_limiter.acquire(event)
        with self.assertRaises(TranslationCancelledError): await interruptible_sleep(1, event)

    def test_backoff_bounded_under_many_failures(self):
        limiter = RateLimiter()
        for _ in range(2000): self.assertLessEqual(limiter.report_rate_limit_error(), 15)
        limiter.report_success(); self.assertEqual(limiter._consecutive_429, 0)

    def test_numbered_response_multiline(self):
        self.assertEqual(self.translator._parse_numbered_response('[1] İlk\ndevam\n[2] İkinci', 2), {1: 'İlk devam', 2: 'İkinci'})
        self.assertEqual(self.translator._parse_numbered_response('Tek satır', 1), {1: 'Tek satır'})

    async def test_tokens_not_lost_in_division(self):
        with patch.object(self.translator, '_call_gemini', return_value=('[1] Bir\n[2] İki', 5)):
            result = await self.translator._translate_chunk([(0, 'one'), (1, 'two')], 'wct')
        self.assertEqual(sum(r.tokens_used for _, r in result), 5)

    async def test_gemini_multipart_response(self):
        data = {'candidates': [{'content': {'parts': [{'text': 'Bir '}, {'text': 'iki'}]}}]}
        with patch('src.translator._post_json_sync', return_value=data):
            text, _ = await self.translator._call_gemini('p', 's', self.manager.get_next())
        self.assertEqual(text, 'Bir iki')

    async def test_gemini_blank_response(self):
        with patch('src.translator._post_json_sync', return_value={'candidates': [{'content': {'parts': [{'text': ' '}]}}]}):
            with self.assertRaises(EmptyResponseError): await self.translator._call_gemini('p', 's', self.manager.get_next())

    async def test_gemini_quota_error(self):
        with patch('src.translator._post_json_sync', side_effect=APIHTTPError(429)):
            with self.assertRaises(RateLimitError): await self.translator._call_gemini('p', 's', self.manager.get_next())

    async def test_title_cancellation_propagates_without_retry(self):
        with patch.object(self.translator, '_call_gemini', side_effect=TranslationCancelledError), patch.object(self.translator, '_sleep_Responsive') as sleep:
            with self.assertRaises(TranslationCancelledError): await self.translator.translate_title('A title', source_type='wct')
            sleep.assert_not_called()

    async def test_batch_preserves_separators_and_indices(self):
        async def chunk(items, *args, **kwargs):
            return [(i, TranslationResult(p, 'Türkçe', model_used='test')) for i, p in items]
        with patch.object(self.translator, '_translate_chunk', side_effect=chunk) as call:
            result = await self.translator.translate_batch(['one', '* * *', 'two'], chunk_size=1)
        self.assertEqual([r.translated for r in result], ['Türkçe', '* * *', 'Türkçe'])
        self.assertEqual(call.call_count, 2)

    def test_post_json_status_handling(self):
        with patch('src.http_pool.pooled_request_bytes', return_value=(200, {}, b'{"ok":true}')):
            self.assertTrue(_post_json_sync('https://example.org', {}, {})['ok'])
        with patch('src.http_pool.pooled_request_bytes', return_value=(503, {}, b'{"error":{"message":"busy"}}')):
            with self.assertRaises(APIHTTPError) as caught: _post_json_sync('https://example.org', {}, {})
        self.assertEqual(caught.exception.status_code, 503)
        self.assertNotIn('busy', str(caught.exception))

    def test_epub_xml_and_archive_structure(self):
        builder = EPUBBuilder(); builder.set_metadata('A & B', language='tr')
        builder.add_chapter('<Başlık>', [], credits=['A & B'], translator_notes=['<not>'])
        output = builder.build(str(self.root / 'book.epub'))
        with zipfile.ZipFile(output) as z:
            self.assertEqual(z.infolist()[0].filename, 'mimetype')
            self.assertEqual(z.infolist()[0].compress_type, zipfile.ZIP_STORED)
            for name in z.namelist():
                if name.endswith(('.xml', '.xhtml', '.opf', '.ncx')): ET.fromstring(z.read(name))

    def test_epub_requires_chapters(self):
        with self.assertRaises(EPUBError): EPUBBuilder().build(str(self.root / 'empty.epub'))

    def test_epub_failed_write_preserves_file(self):
        dest = self.root / 'book.epub'; dest.write_bytes(b'previous')
        builder = EPUBBuilder(); builder.add_chapter('t', ['p'])
        with patch('src.epub_builder.os.replace', side_effect=OSError('disk')):
            with self.assertRaises(EPUBError): builder.build(str(dest))
        self.assertEqual(dest.read_bytes(), b'previous')
        self.assertFalse(list(self.root.glob('*.tmp')))

    def test_titles(self):
        for raw, expected in [('Arc 10 Chapter 27: Title', 'Title'), ('第十章２７ 『始まり』', '始まり'), ('[1] Bölüm 27: Başlık', 'Başlık')]:
            with self.subTest(raw=raw): self.assertEqual(strip_raw_title_prefix(raw), expected)
        self.assertEqual(format_fixed_turkish_title('1.5', 'Ara Bölüm: Perde Arası'), 'Ara Bölüm 1.5: Perde Arası')
        self.assertEqual(format_fixed_turkish_title('0', 'Başlangıç'), 'Prolog: Başlangıç')
        self.assertEqual(normalize_chapter_key('75B'), '75B')

    def test_source_validation(self):
        for url in ['http://ncode.syosetu.com/x', 'https://evil.example/x']:
            with self.assertRaises(ScrapingError): _validated_source_url(url)
        self.assertEqual(_validated_source_url('https://ncode.syosetu.com/x'), 'https://ncode.syosetu.com/x')

    def test_gzip_limits(self):
        data = gzip.compress(b'hello')
        self.assertEqual(_decompress_limited(data, 'gzip', 'test'), b'hello')
        with patch('src.scraper._MAX_RESPONSE_BYTES', 3):
            with self.assertRaises(ScrapingError): _decompress_limited(data, 'gzip', 'test')
        with self.assertRaises(ScrapingError): _decompress_limited(b'bad', 'gzip', 'test')

    def test_wct_parse_fixture(self):
        markup = '<h1 class="entry-title">Chapter 1: Title</h1><div class="entry-content"><p>First sentence.</p><p>***</p><p>Second sentence.</p><p>Translator\'s notes:</p><p>A note.</p></div>'
        ch = WCTScraper().parse_chapter_html(markup, 'https://witchculttranslation.com/a', 7, 1)
        self.assertEqual(ch.paragraphs, ['First sentence.', '* * *', 'Second sentence.'])
        self.assertEqual(ch.translator_notes, ['A note.'])
        self.assertEqual(ch.title, 'Title')

    async def test_syosetu_parse_fixture(self):
        markup = '<h1 class="p-novel__title">Title</h1><div class="p-novel__body"><p>文章</p><p>***</p><p>続き</p></div>'
        scraper = SyosetuScraper()
        with patch.object(scraper, '_fetch_page', return_value=markup): ch = await scraper.get_chapter_content(1)
        self.assertEqual(ch.paragraphs, ['文章', '* * *', '続き'])

    async def test_scraper_retries_server_errors_not_404(self):
        for scraper, method in [(SyosetuScraper(delay_between_requests=0), '_fetch_page'), (WCTScraper(delay_between_requests=0), '_fetch_html')]:
            with self.subTest(scraper=type(scraper).__name__):
                with patch('src.scraper._fetch_url_sync', side_effect=[ScrapingHTTPError(503, 'url'), 'ok']):
                    self.assertEqual(await getattr(scraper, method)('https://ncode.syosetu.com/a'), 'ok')
                with patch('src.scraper._fetch_url_sync', side_effect=PageNotFoundError) as fetch:
                    with self.assertRaises(PageNotFoundError): await getattr(scraper, method)('https://ncode.syosetu.com/a')
                    self.assertEqual(fetch.call_count, 1)

    def test_settings_atomic_roundtrip(self):
        self.assertTrue(config.save_user_setting('a', 1)); self.assertTrue(config.save_user_setting('b', 2))
        self.assertEqual(config.load_user_settings(), {'a': 1, 'b': 2})
        (self.root / config.USER_SETTINGS_FILENAME).write_text('{bad')
        self.assertEqual(config.load_user_settings(), {})

    def test_android_paths_from_service(self):
        context = Mock(); context.getExternalFilesDir.return_value.getAbsolutePath.return_value = str(self.root)
        context.getFilesDir.return_value.getAbsolutePath.return_value = str(self.root / 'private')
        fake = SimpleNamespace(autoclass=lambda name: SimpleNamespace(mActivity=None) if name.endswith('PythonActivity') else SimpleNamespace(mService=context))
        with patch.dict(sys.modules, {'jnius': fake}), patch('src.config.platform', 'android'):
            paths = REAL_PLATFORM_PATHS()
        self.assertEqual(paths[1], self.root / 'private/emt-data')
        self.assertEqual(paths[2], self.root / 'private/emt-data/output')

    def test_log_secret_masking(self):
        secret = 'AIza' + 'x' * 30
        record = logging.LogRecord('test', 20, '', 1, 'url?key=%s', (secret,), None)
        SensitiveLogFilter().filter(record)
        self.assertNotIn(secret, record.getMessage())
        self.assertEqual(mask_url('https://a/b?key=secret#part'), 'https://a/b')
        self.assertEqual(mask_secret('12345678'), '...5678')


class HTTPPoolTests(unittest.TestCase):
    def setUp(self):
        self.pool_patch = patch.dict(http_pool._CONN_POOL, {}, clear=True); self.pool_patch.start(); self.addCleanup(self.pool_patch.stop)

    def connection(self, body=b'ok'):
        conn = Mock(); resp = conn.getresponse.return_value
        resp.status = 200; resp.getheaders.return_value = []; resp.read.return_value = body; resp.will_close = False
        return conn

    def test_reused_socket_timeout(self):
        conn = self.connection(); http_pool._CONN_POOL[('example.org', 443)] = [conn]
        self.assertIs(http_pool._acquire_conn('example.org', 443, 4), conn)
        conn.sock.settimeout.assert_called_once_with(4)

    def test_success_returns_connection(self):
        conn = self.connection()
        with patch.object(http_pool, '_acquire_conn', return_value=conn):
            self.assertEqual(http_pool.pooled_request_bytes('GET', 'https://example.org/a?q=1', {})[2], b'ok')
        self.assertEqual(http_pool._CONN_POOL[('example.org', 443)], [conn])

    def test_post_not_replayed_on_uncertain_delivery(self):
        conn = self.connection(); conn.getresponse.side_effect = ConnectionResetError
        with patch.object(http_pool, '_acquire_conn', return_value=conn):
            with self.assertRaises(ConnectionResetError): http_pool.pooled_request_bytes('POST', 'https://example.org', {})
        self.assertEqual(conn.request.call_count, 1)

    def test_get_retries_stale_connection(self):
        stale = self.connection(); stale.getresponse.side_effect = ConnectionResetError
        fresh = self.connection()
        with patch.object(http_pool, '_acquire_conn', side_effect=[stale, fresh]):
            self.assertEqual(http_pool.pooled_request_bytes('GET', 'https://example.org', {})[0], 200)
        stale.close.assert_called_once()

    def test_response_limit_closes_socket(self):
        conn = self.connection(b'1234')
        with patch.object(http_pool, '_acquire_conn', return_value=conn):
            with self.assertRaises(OverflowError): http_pool.pooled_request_bytes('GET', 'https://example.org', {}, max_bytes=3)
        conn.close.assert_called_once()

    def test_invalid_urls(self):
        for url in ['http://example.org', 'https://user:pass@example.org', '/path']:
            with self.subTest(url=url), self.assertRaises(ValueError): http_pool.pooled_request_bytes('GET', url, {})


class PipelineRegressions(IsolatedFixtures):
    def pipeline(self):
        cfg = config.Config(api_keys=[config.APIKeyEntry('test', ['test'])],
            output=config.OutputConfig(epub_dir=str(self.root / 'books'), checkpoint_dir=str(self.cp.checkpoint_dir), log_dir=str(self.root / 'logs')),
            glossary=config.GlossaryConfig(enabled=False))
        pipeline = TranslationPipeline(cfg)
        pipeline.translator = Mock()
        pipeline.translator.translate_title = AsyncMock(return_value='Bölüm 1: Başlık')
        pipeline.translator.extract_new_glossary_terms = AsyncMock(return_value=[])
        async def batch(paragraphs, **kwargs):
            results = [(i, TranslationResult(p, 'Çevrildi', model_used='test')) for i, p in enumerate(paragraphs)]
            kwargs['on_chunk_done'](results)
        pipeline.translator.translate_batch = AsyncMock(side_effect=batch)
        return pipeline

    async def test_completed_with_holes_is_repaired(self):
        st = self.state(); st.status = 'completed'; st.translated_chapter_title = 'Bölüm 1: Başlık'
        st.translated_paragraphs = ['Çeviri', '']; st.current_index = 2; self.cp.save(st)
        pipeline = self.pipeline()
        self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
        self.assertEqual(pipeline.translator.translate_batch.call_args.args[0], ['Second sentence.'])
        self.assertEqual(self.cp.load(st.chapter_id).translated_paragraphs, ['Çeviri', 'Çevrildi'])

    async def test_glossary_cancellation_prevents_export(self):
        st = self.state(); st.translated_paragraphs = ['Türkçe', 'Türkçe']; self.cp.save(st)
        pipeline = self.pipeline()
        pipeline.translator.extract_new_glossary_terms.side_effect = TranslationCancelledError
        with patch('src.pipeline.build_epub_from_state') as build:
            with self.assertRaises(TranslationCancelledError): await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct')
            build.assert_not_called()
        self.assertEqual(self.cp.load(st.chapter_id).status, 'interrupted')

    async def test_failed_translation_keeps_progress(self):
        st = self.state(); st.translated_paragraphs[0] = 'İlk çeviri'; st.current_index = 1; self.cp.save(st)
        pipeline = self.pipeline(); pipeline.translator.translate_batch.side_effect = RuntimeError('API failed')
        self.assertFalse(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
        restored = self.cp.load(st.chapter_id)
        self.assertEqual(restored.status, 'failed'); self.assertEqual(restored.translated_paragraphs[0], 'İlk çeviri')

    async def test_range_releases_locks_on_cancel(self):
        pipeline = self.pipeline(); pipeline.bg_manager = Mock()
        pipeline.translate_chapter = AsyncMock(side_effect=TranslationCancelledError)
        with self.assertRaises(TranslationCancelledError): await pipeline.translate_arc_range(7, 1, 1, source='wct')
        pipeline.bg_manager.release_locks.assert_called_once()

    async def test_checkpoint_conflict_stops_title_chunk_and_completion(self):
        for stage in ('title', 'chunk', 'completion'):
            with self.subTest(stage=stage):
                self.cp.delete_all()
                state = self.state()
                state.chapter_title = 'Chapter 1: Title'
                if stage != 'title':
                    state.translated_chapter_title = 'Bölüm 1: Başlık'
                if stage == 'completion':
                    state.translated_paragraphs = ['Çevrildi', 'Çevrildi']
                    state.current_index = 2
                self.cp.save(state)
                pipeline = self.pipeline()
                def competing_write(*args, **kwargs):
                    current = self.cp.load(state.chapter_id)
                    current.translated_paragraphs[0] = 'Diğer işlemin çevirisi'
                    current.current_index = 1
                    self.cp.save(current)
                    return 'Bölüm 1: Başlık'
                if stage == 'title':
                    pipeline.translator.translate_title.side_effect = competing_write
                elif stage == 'chunk':
                    batch = pipeline.translator.translate_batch.side_effect
                    async def conflicting_batch(*args, **kwargs):
                        competing_write()
                        return await batch(*args, **kwargs)
                    pipeline.translator.translate_batch.side_effect = conflicting_batch
                with patch('src.pipeline.build_epub_from_state', side_effect=competing_write) as build, patch.object(pipeline, '_mark_failed') as failed:
                    with self.assertRaises(CheckpointConflictError):
                        await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct')
                    failed.assert_not_called()
                    if stage != 'completion':
                        build.assert_not_called()
                self.assertEqual(self.cp.load(state.chapter_id).translated_paragraphs[0], 'Diğer işlemin çevirisi')
                if stage == 'title':
                    pipeline.translator.translate_batch.assert_not_called()

    async def test_range_releases_locks_and_stops_on_checkpoint_conflict(self):
        pipeline = self.pipeline(); pipeline.bg_manager = Mock()
        pipeline.translate_chapter = AsyncMock(side_effect=CheckpointConflictError('Kayıt değişti'))
        with self.assertRaises(CheckpointConflictError):
            await pipeline.translate_arc_range(7, 1, 1, source='wct')
        pipeline.translate_chapter.assert_awaited_once()
        pipeline.bg_manager.release_locks.assert_called_once()
        self.assertFalse(pipeline.bg_manager.finish_notification.call_args.kwargs['success'])

    async def test_title_checkpoint_lock_error_prevents_batch_translation(self):
        state = self.state(); state.chapter_title = 'Chapter 1: Title'; self.cp.save(state)
        pipeline = self.pipeline()
        with patch.object(pipeline.checkpoint, 'save', side_effect=CheckpointError('Kilit zaman aşımı')):
            with self.assertRaises(CheckpointError):
                await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct')
        pipeline.translator.translate_batch.assert_not_called()

    def test_glossary_failed_save_rolls_back(self):
        path = self.root / 'glossary.json'; path.write_text('{"terms":{}}')
        gl = Glossary(str(path))
        with patch.object(gl, '_save_user_glossary', return_value=False):
            self.assertFalse(gl.add_user_term('Halibel', 'Halibel'))
            self.assertEqual(gl.add_auto_learned_terms([('Halibel', 'Halibel')]), [])
        self.assertFalse(gl.has_term('Halibel')); self.assertEqual(gl.user_custom_terms, {})



class IntegrationFixtures(IsolatedFixtures):
    SYO_TOC = '''<div class="p-eplist"><div class="p-eplist__chapter-title">第七章</div>
    <div class="p-eplist__sublist"><a class="p-eplist__subtitle" href="/n2267be/10/">第七章１ 『始まり』</a></div>
    <div class="p-eplist__sublist"><a class="p-eplist__subtitle" href="/n2267be/11/">第七章 幕間 『休み』</a></div></div>'''
    WCT_TOC = '''<div class="entry-content"><a href="/chapter-1/">Chapter 1: Beginning</a><a href="/interlude/">Interlude: Rest</a></div>'''

    async def test_syosetu_toc_arc_mapping_and_cache(self):
        from src.pipeline import ArcManager
        scraper = SyosetuScraper(delay_between_requests=0)
        with patch.object(scraper, '_fetch_page', return_value=self.SYO_TOC):
            async with scraper:
                chapters = await scraper.get_chapter_list()
                subset = await scraper.get_chapter_list_for_arc(7)
        self.assertEqual([c.chapter_key for c in chapters], ['1', '1.5'])
        self.assertEqual([c.chapter_key for c in subset], ['1', '1.5'])
        arc = ArcManager(self.root)
        with patch('src.pipeline.SyosetuScraper.get_chapter_list', return_value=chapters): await arc.load_chapters(config.Config())
        arc.set_translated_title(7, 'Yedinci Arc')
        self.assertEqual(ArcManager(self.root).get_translated_title(7), 'Yedinci Arc')
        self.assertEqual(arc.get_global_index(7, '1.5'), 11)
        self.assertEqual(arc.get_relative_info_by_global(10), (7, '1'))
        self.assertEqual(arc.get_chapter_keys_in_range(7, '1', '2'), ['1', '1.5'])
        self.assertEqual(arc.get_arc_status(7, self.cp), (0, 2))
        self.assertEqual(arc.get_arc_list()[0][0], 7)

    async def test_wct_toc_and_fetch(self):
        scraper = WCTScraper(delay_between_requests=0)
        chapter_html = '<h1 class="entry-title">Chapter 1: Beginning</h1><div class="entry-content"><p>Story.</p></div>'
        with patch.object(scraper, '_fetch_html', side_effect=lambda url: self.WCT_TOC if '/arc-' in url else chapter_html):
            async with scraper:
                infos = await scraper.fetch_arc_toc_with_titles(7)
                toc = await scraper.fetch_arc_toc(7)
                chapter = await scraper.get_chapter(7, '1')
        self.assertEqual([c.chapter_key for c in infos], ['1', '1.5'])
        self.assertEqual(set(toc), {'1', '1.5'})
        self.assertEqual(chapter.total_paragraphs, 1); self.assertEqual(chapter.character_count, 6)

    async def test_pipeline_source_fallback(self):
        pipeline = TranslationPipeline(config.Config(output=config.OutputConfig(checkpoint_dir=str(self.root / 'cp'))))
        expected = Mock(source_type='syosetu')
        with patch('src.pipeline.WCTScraper.get_chapter', side_effect=PageNotFoundError), patch('src.pipeline.SyosetuScraper.get_chapter_content', return_value=expected):
            self.assertIs(await pipeline._fetch_from_source(7, 1, 10, 'wct'), expected)
            with self.assertRaises(PageNotFoundError): await pipeline._fetch_from_source(7, 1, 10, 'wct', allow_fallback=False)

    async def test_toc_merge_preserves_then_invalidates_translation(self):
        from src.toc_manager import TOCManager
        from src.scraper import ChapterInfo
        toc = TOCManager(self.root)
        chapter = ChapterInfo(index=1, title='Title', chapter_key='1', arc_number=7, url='https://witchculttranslation.com/chapter-1/')
        with patch('src.toc_manager.WCTScraper.fetch_arc_toc_with_titles', return_value=[chapter]):
            await toc.fetch_and_merge_toc('wct', 7, config.Config())
            toc.data['wct']['7']['1']['tr'] = 'Başlık'
            self.assertEqual((await toc.fetch_and_merge_toc('wct', 7, config.Config()))[0].translated_title, 'Başlık')
            chapter.title = 'Changed'
            self.assertEqual((await toc.fetch_and_merge_toc('wct', 7, config.Config()))[0].translated_title, '')

    async def test_toc_duplicate_response_count(self):
        from src.toc_manager import TOCManager
        toc = TOCManager(self.root); toc.data['wct']['7'] = {'1': {'orig': 'Chapter 1: A'}}
        cfg = config.Config(api_keys=[config.APIKeyEntry('test', ['test'])], glossary=config.GlossaryConfig(enabled=False))
        response = {'candidates': [{'content': {'parts': [{'text': '[1] Başlık\n[1] Başlık'}]}}]}
        with patch('src.toc_manager._post_json_sync', return_value=response):
            self.assertEqual(await toc.translate_missing_titles('wct', 7, cfg), 1)

    def test_update_source_parsers(self):
        from src.update_checker import fetch_syosetu_latest_chapter_sync, fetch_wct_latest_chapter_sync, get_interval_label
        with patch('src.update_checker._fetch_url_sync', return_value=self.WCT_TOC):
            self.assertEqual(fetch_wct_latest_chapter_sync(7, 'test'), '1.5')
        with patch('src.update_checker._fetch_url_sync', return_value=self.SYO_TOC):
            self.assertEqual(fetch_syosetu_latest_chapter_sync(7, 'test')[:2], (7, '1.5'))
        self.assertEqual(get_interval_label(0), 'Kapalı')

    def test_update_target_arc_does_not_use_other_arc_progress(self):
        from src.update_checker import check_for_new_chapters
        from src.toc_manager import TOCEntry
        st = self.cp.create_state('arc7_chapter20', ['a'], arc_number=7)
        st.translated_paragraphs = ['b']; st.current_index = 1; self.cp.mark_completed(st)
        config.save_user_setting('seen_wct_arc8', '1')
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        entry = TOCEntry(8, '2', 'Chapter 2')
        with patch('src.update_checker.get_config', return_value=cfg), patch('src.update_checker.refresh_catalogs_sync', return_value={'wct': [entry]}):
            result = check_for_new_chapters(target_arc=8)
        self.assertEqual(result.local_completed, '0'); self.assertTrue(result.has_new_wct)
        self.assertEqual((result.recommended_arc, result.recommended_chapter), (8, '2'))

    def test_transport_redirect_and_gzip(self):
        from src.scraper import _fetch_url_sync
        import urllib.error
        response = Mock(); response.info.return_value = {'Content-Encoding': 'gzip'}; response.read.return_value = gzip.compress(b'<html>ok</html>')
        response.__enter__ = Mock(return_value=response); response.__exit__ = Mock(return_value=False)
        redirect = urllib.error.HTTPError('https://ncode.syosetu.com/a', 302, 'redirect', {'Location': '/b'}, None)
        opener = Mock(); opener.open.side_effect = [redirect, response]
        with patch('src.scraper.urllib.request.build_opener', return_value=opener):
            self.assertEqual(_fetch_url_sync('https://ncode.syosetu.com/a', 'test'), '<html>ok</html>')
        self.assertEqual(opener.open.call_count, 2)

    def test_tls_validation_enabled(self):
        import ssl
        from src.tls import create_verified_context
        context = create_verified_context()
        self.assertTrue(context.check_hostname); self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_secret_store_rejects_fallback_and_reports_corruption(self):
        from src.secret_store import save_android_secret, load_android_secret
        from src.exceptions import SecretStorageError
        with patch('src.secret_store._android_cipher', side_effect=RuntimeError('unavailable')):
            self.assertFalse(save_android_secret(self.root, 'fake-test-secret'))
            self.assertFalse((self.root / 'gemini_api_key.enc').exists())
        (self.root / 'gemini_api_key.enc').write_text('ENC:bad')
        with self.assertRaises(SecretStorageError):
            load_android_secret(self.root)
        self.assertFalse(save_android_secret(self.root, ''))

    def test_secret_store_encrypted_roundtrip(self):
        from src.secret_store import save_android_secret, load_android_secret
        encrypt = Mock(); encrypt.getIV.return_value = list(b'0123456789ab'); encrypt.doFinal.return_value = list(b'cipher-with-tag-16')
        decrypt = Mock(); decrypt.doFinal.return_value = list(b'fake')
        with patch('src.secret_store._android_cipher', side_effect=[encrypt, decrypt, decrypt]):
            self.assertTrue(save_android_secret(self.root, 'fake')); self.assertEqual(load_android_secret(self.root), 'fake')
        self.assertTrue((self.root / 'gemini_api_key.enc').read_text().startswith('ENC:'))

    def test_service_always_stops(self):
        from service.main import run_ephemeral_check_service
        bg = Mock(); bg.is_scheduled_update_check.return_value = False; bg.schedule_update_check_alarm.side_effect = RuntimeError('alarm')
        with patch('service.main.get_background_manager', return_value=bg), patch('service.main.load_user_settings', return_value={'update_check_interval_hours': 6}), patch('service.main.check_for_new_chapters', side_effect=RuntimeError('offline')):
            with self.assertRaises(RuntimeError): run_ephemeral_check_service()
        bg.stop_ephemeral_service.assert_called_once()

    def test_job_service_does_not_replace_running_job_or_start_when_disabled(self):
        from service.main import run_ephemeral_check_service
        for hours in (0, 6):
            with self.subTest(hours=hours):
                bg = Mock()
                bg.is_scheduled_update_check.return_value = True
                result = SimpleNamespace(has_new_wct=False, has_new_syosetu=False, catalog_warnings=())
                with patch('service.main.get_background_manager', return_value=bg), \
                        patch('service.main.load_user_settings', return_value={'update_check_interval_hours': hours}), \
                        patch('service.main.check_for_new_chapters', return_value=result) as check:
                    run_ephemeral_check_service()
                self.assertEqual(check.call_count, int(hours > 0))
                bg.schedule_update_check_alarm.assert_not_called()
                bg.stop_ephemeral_service.assert_called_once()

    def test_legacy_check_respects_tracking_disabled_while_work_was_running(self):
        from service.main import run_ephemeral_check_service
        bg = Mock()
        bg.is_scheduled_update_check.return_value = False
        result = SimpleNamespace(has_new_wct=False, has_new_syosetu=False, catalog_warnings=())
        with patch('service.main.get_background_manager', return_value=bg), \
                patch('service.main.load_user_settings', side_effect=[{'update_check_interval_hours': 6}, {'update_check_interval_hours': 0}]), \
                patch('service.main.check_for_new_chapters', return_value=result):
            run_ephemeral_check_service()
        bg.schedule_update_check_alarm.assert_called_once_with(0)
        bg.stop_ephemeral_service.assert_called_once()

    def test_service_invalid_interval(self):
        from service.main import run_ephemeral_check_service
        bg = Mock()
        with patch('service.main.get_background_manager', return_value=bg), patch('service.main.load_user_settings', return_value={'update_check_interval_hours': 'broken'}), patch('service.main.check_for_new_chapters', return_value=SimpleNamespace(has_new_wct=False, has_new_syosetu=False)):
            run_ephemeral_check_service()
        bg.stop_ephemeral_service.assert_called_once(); bg.schedule_update_check_alarm.assert_not_called()


class DataIntegrityTests(IsolatedFixtures):
    def test_index_detects_external_rewrite_same_filename(self):
        st = self.state(); self.cp.save(st)
        self.assertEqual(self.cp.list_summaries()[0].current_index, 0)
        st.current_index = 1; st.translated_paragraphs[0] = 'Çeviri'
        self.cp._get_path(st.chapter_id).write_text(json.dumps(st.to_dict()))
        self.assertEqual(self.cp.list_summaries()[0].current_index, 1)
        self.assertEqual(CheckpointManager(str(self.cp.checkpoint_dir)).list_summaries()[0].current_index, 1)

    def test_index_ignores_malformed_or_stale_disk_summary(self):
        st = self.state(); self.cp.save(st)
        for bad in [[], {st.chapter_id: {'status': 'completed'}}, {st.chapter_id: None}]:
            with self.subTest(bad=bad):
                self.cp._index_path.write_text(json.dumps(bad))
                manager = CheckpointManager(str(self.cp.checkpoint_dir))
                self.assertEqual(manager.list_summaries()[0].status, 'pending')

    def test_index_only_reads_modified_chapter(self):
        first = self.state(); self.cp.save(first)
        second = self.cp.create_state('other', ['x']); self.cp.save(second)
        with patch.object(self.cp, '_read_state', wraps=self.cp._read_state) as read:
            self.cp.list_summaries(); read.assert_not_called()
            second.chapter_title = 'changed'
            self.cp._get_path('other').write_text(json.dumps(second.to_dict()))
            self.cp.list_summaries()
            read.assert_called_once_with(self.cp._get_path('other'), track_revision=False)

    def test_index_tracks_other_manager_delete_and_write(self):
        st = self.state(); self.cp.save(st)
        other = CheckpointManager(str(self.cp.checkpoint_dir))
        self.assertEqual(len(other.list_summaries()), 1)
        self.cp.delete(st.chapter_id)
        self.assertEqual(other.list_summaries(), [])
        self.cp.save(self.state())
        self.assertEqual(len(other.list_summaries()), 1)

    def test_failed_index_replace_leaves_no_temp_file(self):
        with patch('src.checkpoint.os.replace', side_effect=OSError('full')):
            self.cp._persist_index({})
        self.assertEqual(list(self.cp.checkpoint_dir.glob('*.tmp')), [])

    async def test_completed_epub_rebuilt_without_api_or_network(self):
        from src.epub_builder import get_epub_path
        for source in ['wct', 'syosetu']:
            with self.subTest(source=source):
                self.cp.delete_all()
                st = self.state(); st.source_type = source
                st.translated_paragraphs = ['Türkçe bir', 'Türkçe iki']
                st.translated_chapter_title = 'Bölüm 1: Başlık'; st.current_index = 2
                self.cp.mark_completed(st)
                cfg = config.Config(api_keys=[], output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir), epub_dir=str(self.root / source)))
                pipeline = TranslationPipeline(cfg)
                with patch.object(pipeline, '_ensure_translator', side_effect=AssertionError('API initialization forbidden')), patch.object(pipeline.arc_manager, 'load_chapters', side_effect=AssertionError('TOC network forbidden')):
                    self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source=source))
                    path = get_epub_path(st, cfg.output.epub_dir, 1)
                    self.assertTrue(path.is_file())
                    with patch('src.pipeline.build_epub_from_state', side_effect=AssertionError('unnecessary rebuild')):
                        self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source=source))
                self.assertEqual(self.cp.load(st.chapter_id).total_tokens, 0)

    async def test_completed_epub_write_error_preserves_translation(self):
        st = self.state(); st.translated_paragraphs = ['Bir', 'İki']; st.current_index = 2
        st.translated_chapter_title = 'Başlık'; self.cp.mark_completed(st)
        pipeline = TranslationPipeline(config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir), epub_dir=str(self.root/'books'))))
        with patch('src.pipeline.build_epub_from_state', side_effect=EPUBError('disk full')):
            self.assertFalse(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
        restored = self.cp.load(st.chapter_id)
        self.assertEqual(restored.translated_paragraphs, ['Bir', 'İki'])
        self.assertEqual(restored.status, 'failed')


class ResumeRecommendationTests(IsolatedFixtures):
    def record(self, key, completed=True, arc=7, source='wct'):
        st = self.cp.create_state(f'arc{arc}_chapter{key}', ['source'], arc_number=arc, source_type=source)
        if completed:
            st.translated_paragraphs = ['Çeviri']; st.current_index = 1
            self.cp.mark_completed(st)
        else:
            st.status = 'interrupted'; self.cp.save(st)
        return st

    def progress(self, arc=7):
        from src.update_checker import get_local_progress
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        return get_local_progress(cfg, target_arc=arc)

    def test_earlier_integer_hole_selected(self):
        self.record('1'); self.record('3')
        self.assertEqual(self.progress().next_chapter_to_translate, '2')

    def test_earlier_interrupted_interlude_selected(self):
        self.record('11'); self.record('11.5', completed=False); self.record('12')
        self.assertEqual(self.progress().next_chapter_to_translate, '11.5')

    def test_toc_prologue_and_interlude_not_skipped(self):
        from src.toc_manager import TOCManager
        toc = TOCManager(self.root)
        toc.data['wct']['7'] = {k: {'orig': k} for k in ['0', '1', '1.5', '2']}; toc.save()
        self.record('1'); self.record('2')
        self.assertEqual(self.progress().next_chapter_to_translate, '0')
        self.record('0')
        self.assertEqual(self.progress().next_chapter_to_translate, '1.5')

    def test_latest_only_cache_does_not_skip_unseen_chapters(self):
        self.record('11')
        config.save_user_setting('cached_remote_keys_arc7', ['18'])
        self.assertEqual(self.progress().next_chapter_to_translate, '12')

    def test_target_arc_uses_its_source(self):
        self.record('1', arc=7, source='syosetu')
        self.record('20', arc=8, source='wct')
        self.assertEqual(self.progress(7).preferred_source, 'syosetu')

    def test_notification_recommendation_preserves_gap(self):
        from src.update_checker import check_for_new_chapters
        from src.toc_manager import TOCEntry
        self.record('1'); self.record('3')
        config.save_user_setting('seen_wct_arc7', '3')
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        with patch('src.update_checker.get_config', return_value=cfg), patch('src.update_checker.refresh_catalogs_sync', return_value={'wct': [TOCEntry(7, '10', 'Chapter 10')]}):
            result = check_for_new_chapters(target_arc=7)
        self.assertTrue(result.has_new_wct)
        self.assertEqual(result.recommended_chapter, '10')  # Notification identifies the publication.
        self.assertEqual(self.progress().next_chapter_to_translate, '2')  # Gap finder remains separate.

    async def test_failed_export_retries_without_api(self):
        from src.exceptions import AndroidExportError
        st = self.record('1'); st.translated_chapter_title = 'Başlık'; self.cp.save(st)
        cfg = config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir), epub_dir=str(self.root/'books')))
        pipeline = TranslationPipeline(cfg)
        with patch('src.pipeline.platform', 'android'), patch.object(pipeline, '_ensure_translator', side_effect=AssertionError('API forbidden')):
            with patch('src.pipeline._export_epub_to_android', side_effect=AndroidExportError('FAILED', 'fixture')):
                self.assertFalse(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
            with patch('src.pipeline._export_epub_to_android', return_value='Downloads/test.epub') as export, patch('src.pipeline.build_epub_from_state', side_effect=AssertionError('existing EPUB must be reused')):
                self.assertTrue(await pipeline.translate_chapter(arc_number=7, relative_index=1, source='wct'))
                export.assert_called_once()
        self.assertTrue(self.cp.load(st.chapter_id).is_complete)

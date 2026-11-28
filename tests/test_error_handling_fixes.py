"""Genel hata yönetimi taraması sonrası regresyon testleri (12 düzeltme)."""
import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import MagicMock, patch
import urllib.error

from src import http_pool
from src.api_budget import APIBudget
from src.api_manager import APIKeyManager, APIKeySlot
from src.checkpoint import CheckpointManager
from src.config import APIKeyEntry, Config, GlossaryConfig, OutputConfig, RateLimitConfig
from src.exceptions import (
    AllKeysExhaustedError,
    APIHTTPError,
    APIPairUnavailableError,
    APITransportError,
    ScrapingHTTPError,
    TranslationCancelledError,
    TranslationError,
)
from src.pipeline import TranslationPipeline
from src.rate_limiter import RateLimiter
from src.scraper import Chapter, _fetch_url_sync
from src.toc_manager import TOCManager
from src.translator import GeminiTranslator

MODELS = ['gemini-3.5-flash-lite', 'gemini-3.1-flash-lite', 'gemini-3.8-flash', 'gemini-3.7-flash']


def ok_resp(text='[1] Merhaba'):
    return {
        'candidates': [{'content': {'parts': [{'text': text}]}, 'finishReason': 'STOP'}],
        'usageMetadata': {'totalTokenCount': 5},
    }


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    async def sleep(self, seconds, *_args, **_kwargs):
        self.now += max(0.0, seconds)


class ErrorHandlingFixesTests(TestCase):
    def setUp(self):
        self.clock = FakeClock()
        for target, value in (
            ('src.rate_limiter._rate_limiter', None),
            ('src.api_manager.time.monotonic', self.clock),
            ('src.api_manager.interruptible_sleep', self.clock.sleep),
            ('src.gemini_client.interruptible_sleep', self.clock.sleep),
            ('src.toc_manager.interruptible_sleep', self.clock.sleep),
            ('src.translator.GeminiTranslator._sleep_Responsive',
             lambda _self, d, ev=None: self.clock.sleep(d)),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    # 1. EmptyResponseError & APITransportError fallback
    def test_empty_response_falls_back_to_next_model(self):
        manager = APIKeyManager([APIKeySlot('key0', list(MODELS))])
        calls = []

        def post(url, params, payload, timeout):
            model = url.split('/models/')[1].split(':')[0]
            calls.append(model)
            if model == 'gemini-3.5-flash-lite':
                return {'candidates': [{'finishReason': 'SAFETY', 'content': {'parts': []}}]}
            return ok_resp('[1] Merhaba dünya')

        tr = GeminiTranslator(manager, RateLimiter(rpm=60, min_delay=0), post=post)
        tr._sleep_Responsive = lambda d, ev=None: self.clock.sleep(d)
        res = asyncio.run(tr._translate_chunk([(0, 'こんにちは世界')], 'syosetu'))
        self.assertEqual(calls, ['gemini-3.5-flash-lite', 'gemini-3.1-flash-lite'])
        self.assertEqual(res[0][1].model_used, 'gemini-3.1-flash-lite')

    def test_transport_error_falls_back_to_next_model_in_title_and_chunk(self):
        manager = APIKeyManager([APIKeySlot('key0', list(MODELS))])
        calls = []

        def post(url, params, payload, timeout):
            model = url.split('/models/')[1].split(':')[0]
            calls.append(model)
            if model == 'gemini-3.5-flash-lite':
                raise APITransportError(timed_out=True)
            return ok_resp('Başlık Denemesi')

        tr = GeminiTranslator(manager, RateLimiter(rpm=60, min_delay=0), post=post)
        tr._sleep_Responsive = lambda d, ev=None: self.clock.sleep(d)
        title = asyncio.run(tr.translate_title('テスト題名', source_type='syosetu', chapter_key='1'))
        self.assertIn('Başlık Denemesi', title)
        self.assertEqual(calls, ['gemini-3.5-flash-lite', 'gemini-3.1-flash-lite'])

    # 2 & 3. AllKeysExhaustedError stops range & does not overwrite notification
    def test_all_keys_exhausted_stops_arc_range_and_preserves_notification(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config(
                api_keys=[APIKeyEntry('key0', ['missing-model'])],
                output=OutputConfig(checkpoint_dir=str(root / 'cp'), epub_dir=str(root / 'epub')),
                glossary=GlossaryConfig(enabled=False),
                rate_limit=RateLimitConfig(rpm=60, delay_between_requests=0),
            )
            pipe = TranslationPipeline(config=cfg)
            pipe.bg_manager = MagicMock()
            fetched = []

            async def fake_fetch(arc_number, relative_index, chapter_index, requested_source, allow_fallback=True):
                fetched.append(str(relative_index))
                return Chapter(
                    index=int(relative_index),
                    title=f'Chapter {relative_index}: Title',
                    paragraphs=['Hello world paragraph.'],
                    url=f'https://example.org/{relative_index}',
                    arc_title='Arc 10',
                    arc_number=arc_number,
                    chapter_key=str(relative_index),
                    source_type='wct',
                )

            pipe._fetch_from_source = fake_fetch
            async def fake_toc(self_s, arc_num):
                return {str(i): f'https://example.org/{i}' for i in range(1, 6)}
            with patch('src.translator._post_json_sync', side_effect=APIHTTPError(404)), \
                    patch('src.pipeline.WCTScraper.fetch_arc_toc', fake_toc):
                asyncio.run(pipe.translate_arc_range(arc_number=10, start='1', end='5', source='wct'))

            # Yalnızca 1. bölüm çekilmeli; kota/model tükendiği için 2-5 çekilmemeli.
            self.assertEqual(fetched, ['1'])
            # Bildirim "Kota Doldu" olarak kalmalı, "Çeviri Tamamlandı" ile ezilmemeli.
            self.assertEqual(pipe.bg_manager.finish_notification.call_count, 1)
            kwargs = pipe.bg_manager.finish_notification.call_args.kwargs
            self.assertIn('Kota Doldu', kwargs['title'])
            self.assertFalse(kwargs['success'])

    def test_zero_completed_range_does_not_claim_success_in_notification(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config(
                api_keys=[APIKeyEntry('key0', ['m1'])],
                output=OutputConfig(checkpoint_dir=str(root / 'cp'), epub_dir=str(root / 'epub')),
                glossary=GlossaryConfig(enabled=False),
            )
            pipe = TranslationPipeline(config=cfg)
            pipe.bg_manager = MagicMock()

            async def fail_fetch(*args, **kwargs):
                raise RuntimeError('ağ hatası')

            pipe._fetch_from_source = fail_fetch
            asyncio.run(pipe.translate_arc_range(arc_number=10, start='1', end='1', source='wct'))
            kwargs = pipe.bg_manager.finish_notification.call_args.kwargs
            self.assertNotIn('[Tamam]', kwargs['title'])
            self.assertFalse(kwargs['success'])

    # 4. TOCManager 503 failover, error propagation, and cancellation preservation
    def test_toc_translate_rotates_on_503_and_raises_on_total_failure(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            toc = TOCManager(cache_dir=root)
            toc.data['wct'] = {'10': {'1': {'orig': 'Chapter 1: Hello', 'tr': '', 'url': 'https://example.org/1'}}}
            toc.save()
            cfg = Config(
                api_keys=[APIKeyEntry('key0', list(MODELS))],
                glossary=GlossaryConfig(enabled=False),
                rate_limit=RateLimitConfig(rpm=60, delay_between_requests=0),
            )
            seen_models = []

            def post_503_then_ok(url, params, payload, timeout):
                model = url.split('/models/')[1].split(':')[0]
                seen_models.append(model)
                if model != 'gemini-3.7-flash':
                    raise APIHTTPError(503)
                return ok_resp('[1] Merhaba')

            with patch('src.toc_manager._post_json_sync', side_effect=post_503_then_ok), \
                    patch('src.config.get_platform_paths', return_value=(root,) * 5):
                count = asyncio.run(toc.translate_missing_titles('wct', 10, cfg))
            self.assertEqual(count, 1)
            self.assertEqual(seen_models, MODELS)

            # Tümü başarısız olursa sessizce 0 dönmek yerine TranslationError fırlatmalı.
            toc.data['wct']['10']['2'] = {'orig': 'Chapter 2: Fail', 'tr': '', 'url': 'https://example.org/2'}
            toc.save()
            with patch('src.toc_manager._post_json_sync', side_effect=APITransportError(True)), \
                    patch('src.config.get_platform_paths', return_value=(root,) * 5):
                with self.assertRaises(TranslationError):
                    asyncio.run(toc.translate_missing_titles('wct', 10, cfg))

    def test_toc_cancel_not_masked_by_save_failure(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            toc = TOCManager(cache_dir=root)
            toc.data['wct'] = {'10': {'1': {'orig': 'Chapter 1: Hello', 'tr': '', 'url': 'https://example.org/1'}}}
            toc.save()
            cfg = Config(
                api_keys=[APIKeyEntry('key0', ['m1'])],
                glossary=GlossaryConfig(enabled=False),
                rate_limit=RateLimitConfig(rpm=60, delay_between_requests=0),
            )
            ev = Event()

            def cancel_during_post(*args, **kwargs):
                ev.set()
                raise TranslationCancelledError()

            with patch('src.toc_manager._post_json_sync', side_effect=cancel_during_post), \
                    patch.object(toc, 'save', return_value=False), \
                    patch('src.config.get_platform_paths', return_value=(root,) * 5):
                with self.assertRaises(TranslationCancelledError):
                    asyncio.run(toc.translate_missing_titles('wct', 10, cfg, cancel_event=ev))

    # 5. Disabled model's shared wait ignored
    def test_disabled_model_shared_wait_does_not_block_exhaustion(self):
        with TemporaryDirectory() as tmp:
            budget = APIBudget(Path(tmp), 60, 0, clock=self.clock)
            manager = APIKeyManager([APIKeySlot('key0', ['m1'])], budget=budget)
            pair = manager.get_next()
            budget.block(pair.key, pair.model_name, seconds=120)
            pair.is_active = False
            with self.assertRaises(AllKeysExhaustedError):
                manager.get_next()

    # 6. acquire_usage immediately raises APIPairUnavailableError on pair cooldown
    def test_acquire_usage_switches_immediately_when_pair_cooled_by_other_job(self):
        with TemporaryDirectory() as tmp:
            budget = APIBudget(Path(tmp), 60, 0, clock=self.clock)
            manager = APIKeyManager([APIKeySlot('key0', ['m1', 'm2'])], budget=budget)
            pair = manager.get_next()
            # Başka bir iş m1'i 120s beklemeye aldı.
            budget.block(pair.key, pair.model_name, seconds=120)
            before = self.clock.now
            with self.assertRaises(APIPairUnavailableError):
                asyncio.run(manager.acquire_usage(pair))
            self.assertEqual(self.clock.now, before)
            self.assertEqual(manager.get_next().model_name, 'm2')

    # 7. Single mark_rate_limited call on HTTP 429
    def test_http_429_marks_rate_limited_once(self):
        manager = APIKeyManager([APIKeySlot('key0', ['m1', 'm2'])])
        calls = {'n': 0}
        orig_mark = manager.mark_rate_limited

        def spy(*args, **kwargs):
            calls['n'] += 1
            return orig_mark(*args, **kwargs)

        manager.mark_rate_limited = spy

        def post(url, params, payload, timeout):
            if 'm1' in url:
                raise APIHTTPError(429, retry_after=60)
            return ok_resp('[1] Tamam')

        tr = GeminiTranslator(manager, RateLimiter(rpm=60, min_delay=0), post=post)
        tr._sleep_Responsive = lambda d, ev=None: self.clock.sleep(d)
        res = asyncio.run(tr._translate_chunk([(0, 'Hello')], 'wct'))
        self.assertEqual(res[0][1].model_used, 'm2')
        self.assertEqual(calls['n'], 1)

    # 8. last_active_arc setting failure does not mark completed chapter as failed
    def test_last_active_arc_save_failure_keeps_chapter_completed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config(
                api_keys=[APIKeyEntry('key0', ['m1'])],
                output=OutputConfig(checkpoint_dir=str(root / 'cp'), epub_dir=str(root / 'epub')),
                glossary=GlossaryConfig(enabled=False),
            )
            pipe = TranslationPipeline(config=cfg)
            state = pipe.checkpoint.create_state(
                chapter_id='arc10_chapter1',
                paragraphs=['Hello'],
                chapter_title='Chapter 1',
                arc_title='Arc 10',
                arc_number=10,
                source_url='https://example.org/1',
                source_type='wct',
            )
            state.translated_chapter_title = 'Bölüm 1: Merhaba'
            state.title_status = 'completed'
            state.arc_title_status = 'not_required'
            state.translated_paragraphs = ['Merhaba']
            state.current_index = 1
            state.text_status = 'completed'
            pipe.checkpoint.save(state)

            with patch('src.pipeline.save_user_setting', side_effect=OSError('disk lock')):
                ok = pipe._finish_outputs(state, '1')
            self.assertTrue(ok)
            reloaded = pipe.checkpoint.load('arc10_chapter1')
            self.assertTrue(reloaded.is_complete)
            self.assertNotEqual(reloaded.export_status, 'failed')

    # 9. Stale keep-alive connections discarded
    def test_http_pool_discards_stale_connections(self):
        http_pool._CONN_POOL.clear()
        fake_conn = MagicMock()
        fake_conn.sock = MagicMock()
        with patch('src.http_pool.time.monotonic', return_value=100.0):
            http_pool._release_conn('example.org', 443, fake_conn)
        with patch('src.http_pool.time.monotonic', return_value=100.0 + http_pool._MAX_IDLE_SECONDS + 5.0), \
                patch('src.http_pool.http.client.HTTPSConnection') as ctor:
            new_conn = MagicMock()
            ctor.return_value = new_conn
            acquired = http_pool._acquire_conn('example.org', 443, 10.0)
        self.assertIs(acquired, new_conn)
        fake_conn.close.assert_called_once()
        http_pool._CONN_POOL.clear()

    # 10. Scraper Retry-After on 503 and HTTP-date
    def test_scraper_parses_retry_after_on_503_and_http_date(self):
        future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=42), usegmt=True)
        for status, header, low in ((503, '17', 17.0), (429, future, 30.0)):
            err = urllib.error.HTTPError(
                'https://ncode.syosetu.com/n2267be/', status, 'Busy', {'Retry-After': header}, None
            )
            fake_opener = MagicMock()
            fake_opener.open.side_effect = err
            with patch('src.scraper.urllib.request.build_opener', return_value=fake_opener):
                with self.assertRaises(ScrapingHTTPError) as caught:
                    _fetch_url_sync('https://ncode.syosetu.com/n2267be/', 'Agent/1.0')
            self.assertEqual(caught.exception.status_code, status)
            self.assertGreaterEqual(caught.exception.retry_after, low)

    # 11. RateLimiter report_rate_limit_error updates min_delay and report_success resets it
    def test_rate_limiter_updates_and_resets_min_delay(self):
        rl = RateLimiter(rpm=12, min_delay=2.0)
        first = rl.report_rate_limit_error()
        self.assertGreater(rl.min_delay, 2.0)
        self.assertEqual(rl.min_delay, first)
        rl.report_success()
        self.assertEqual(rl.min_delay, 2.0)

"""Ortak Gemini sınırı: ağsız HTTP matrisi, sayaçlar ve kısmi yanıtlar."""
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from email.utils import format_datetime
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from src.api_manager import APIKeyManager, APIKeySlot
from src.exceptions import (APIHTTPError, APITransportError, AllKeysExhaustedError,
                            EmptyResponseError, RateLimitError, TranslationCancelledError)
from src.gemini_client import (GeminiClient, extract_text, parse_numbered_response,
                               parse_retry_after, post_json_sync, retry_delay)
from src.rate_limiter import RateLimiter
from src.toc_manager import TOCManager
from src.config import Config, APIKeyEntry
from test_regressions import IsolatedFixtures


def response(text='Türkçe yanıt', tokens=7):
    return {'candidates': [{'content': {'parts': [{'text': text}]}, 'finishReason': 'STOP'}],
            'usageMetadata': {'totalTokenCount': tokens}}


class HTTPContract(TestCase):
    def test_concurrent_attempt_reservations_do_not_exceed_daily_budget(self):
        manager = APIKeyManager([APIKeySlot('test', ['first'], daily_limit=17)])
        key = manager.get_next()
        def reserve(_):
            try:
                manager.confirm_usage(key)
                manager.record_tokens(key, 3)
                return True
            except AllKeysExhaustedError:
                return False
        with ThreadPoolExecutor(max_workers=8) as workers:
            accepted = list(workers.map(reserve, range(100)))
        self.assertEqual(sum(accepted), 17)
        stats = manager.get_stats()
        self.assertEqual(stats['total_requests'], 17)
        self.assertEqual(stats['unknown_usage_requests'], 0)
        self.assertEqual(stats['total_tokens'], 51)

    def test_retry_backoff_is_bounded(self):
        for attempt in (0, 1, 3, 8, 2000):
            delay = retry_delay(attempt)
            self.assertGreaterEqual(delay, min(30, 2 ** min(attempt, 5)))
            self.assertLessEqual(delay, 30.25)

    def test_http_status_matrix_and_redaction(self):
        secret = 'secret-payload-and-key'
        for status in (400, 401, 403, 404, 408, 429, 500, 503):
            with self.subTest(status=status), patch('src.http_pool.pooled_request_bytes',
                    return_value=(status, {'Retry-After': '19'}, secret.encode())) as transport:
                with self.assertRaises(APIHTTPError) as caught:
                    post_json_sync('https://example.org/api', {'key': secret}, {})
                error = caught.exception
                self.assertEqual(error.status_code, status)
                self.assertEqual(error.retry_after, 19)
                self.assertEqual(error.transient, status in (408, 429, 500, 503))
                self.assertNotIn(secret, str(error))
                self.assertNotIn(secret, transport.call_args.args[1])
                self.assertEqual(transport.call_args.kwargs['headers']['x-goog-api-key'], secret)

    def test_transport_matrix_and_redaction(self):
        for exception in (TimeoutError('secret'), OSError('secret')):
            with self.subTest(exception=type(exception)), patch('src.http_pool.pooled_request_bytes', side_effect=exception):
                with self.assertRaises(APITransportError) as caught:
                    post_json_sync('https://example.org', {}, {})
                self.assertEqual(caught.exception.timed_out, isinstance(exception, TimeoutError))
                self.assertNotIn('secret', str(caught.exception))

    def test_invalid_json_and_root_types(self):
        for raw in (b'broken', b'[]', b'null', b'"text"', b'\xff'):
            with self.subTest(raw=raw), patch('src.http_pool.pooled_request_bytes', return_value=(200, {}, raw)):
                with self.assertRaises(EmptyResponseError):
                    post_json_sync('https://example.org', {}, {})

    def test_invalid_key_reason_is_structured(self):
        raw = json.dumps({'error': {'message': 'secret', 'details': [{'reason': 'API_KEY_INVALID'}]}}).encode()
        with patch('src.http_pool.pooled_request_bytes', return_value=(400, {}, raw)):
            with self.assertRaises(APIHTTPError) as caught:
                post_json_sync('https://example.org', {}, {})
        self.assertTrue(caught.exception.invalid_key)
        self.assertEqual(caught.exception.code, 'API_AUTH_FAILED')

    def test_retry_after_seconds_date_and_invalid_values(self):
        now = datetime(2026, 10, 27, tzinfo=timezone.utc).timestamp()
        self.assertEqual(parse_retry_after(' 60 '), 60)
        self.assertEqual(parse_retry_after(format_datetime(datetime.fromtimestamp(now + 90, timezone.utc)), now), 90)
        self.assertEqual(parse_retry_after(format_datetime(datetime.fromtimestamp(now - 90, timezone.utc)), now), 0)
        for value in ('-1', '1.5', 'nan', 'inf', 'garbage', '', None, '١', '9' * 400):
            with self.subTest(value=value):
                self.assertEqual(parse_retry_after(value, now), 0)

    def test_text_parts_ignore_thought_and_validate_completion(self):
        data = response()
        data['candidates'][0]['content']['parts'] = [{'thought': True, 'text': 'gizli'}, {'text': 'Bir '}, {'text': 'iki'}]
        self.assertEqual(extract_text(data), 'Bir iki')
        for bad in ({}, {'candidates': []}, {'candidates': [None]}, response(' '),
                    {'candidates': [{'content': {'parts': [{'text': 5}]}}]}):
            with self.subTest(data=bad), self.assertRaises(EmptyResponseError):
                extract_text(bad)
        data['candidates'][0]['finishReason'] = 'MAX_TOKENS'
        with self.assertRaises(EmptyResponseError):
            extract_text(data)

    def test_numbered_order_multiline_duplicates_and_bounds(self):
        text = '[3] Üç\ndevam\n[1] Bir\n[2] İki\n[1] Bir\n[2] Başka\n[99] Dışarı\n[0] Sıfır'
        self.assertEqual(parse_numbered_response(text, 3), {3: 'Üç devam', 1: 'Bir'})
        self.assertEqual(parse_numbered_response('[8] Yanlış', 1), {})
        self.assertEqual(parse_numbered_response('Tek satır', 1), {1: 'Tek satır'})


class GeminiIntegration(IsolatedFixtures):
    async def test_400_fallback_counts_both_posts_and_tokens(self):
        with patch('src.translator._post_json_sync', side_effect=[APIHTTPError(400), response()]) as post:
            text, tokens = await self.translator._call_gemini('p', 's', self.manager.get_next())
        self.assertEqual((text, tokens), ('Türkçe yanıt', 7))
        self.assertEqual(post.call_count, 2)
        self.assertNotIn('systemInstruction', post.call_args.args[2])
        stats = self.manager.get_stats()
        self.assertEqual((stats['total_requests'], stats['failed_requests'], stats['total_tokens'], stats['unknown_usage_requests']), (2, 1, 7, 1))
        self.assertEqual(len(self.translator.rate_limiter._request_timestamps), 2)

    async def test_fallback_second_error_keeps_status_and_retry_after(self):
        key = self.manager.get_next()
        with patch('src.translator._post_json_sync', side_effect=[APIHTTPError(400), APIHTTPError(429, 123)]):
            with self.assertRaises(RateLimitError) as caught:
                await self.translator._call_gemini('p', 's', key)
        self.assertEqual(caught.exception.retry_after, 123)
        self.assertGreater(key._cooldown_until, 0)
        self.assertEqual(self.manager.get_stats()['failed_requests'], 2)

    async def test_permanent_statuses_disable_pair_without_cooldown(self):
        for status in (400, 403, 404):
            with self.subTest(status=status):
                key = self.manager.get_next()
                with patch('src.translator._post_json_sync', side_effect=APIHTTPError(status)) as post:
                    with self.assertRaises(APIHTTPError):
                        await self.translator._call_gemini('p', 's', key)
                self.assertFalse(key.is_active)
                self.assertEqual(key._cooldown_until, 0)
                self.assertEqual(post.call_count, 2 if status == 400 else 1)

    async def test_invalid_key_disables_all_models_on_that_slot(self):
        key = self.manager.get_next()
        with patch('src.translator._post_json_sync', side_effect=APIHTTPError(400, reason='API_KEY_INVALID')) as post:
            with self.assertRaises(APIHTTPError):
                await self.translator._call_gemini('p', 's', key)
        self.assertEqual(post.call_count, 1)
        self.assertFalse(key.slot.is_active)
        self.assertIsNot(self.manager.get_next().slot, key.slot)

    async def test_401_disables_key_and_keeps_other_key(self):
        key = self.manager.get_next()
        with patch('src.translator._post_json_sync', side_effect=APIHTTPError(401)):
            with self.assertRaises(APIHTTPError):
                await self.translator._call_gemini('p', 's', key)
        self.assertFalse(key.slot.is_active)
        self.assertIsNot(self.manager.get_next().slot, key.slot)

    async def test_permanent_model_error_terminates_title_and_chunk(self):
        for title in (True, False):
            manager = APIKeyManager([APIKeySlot('test', ['missing'])])
            self.translator.api_manager = manager
            self.translator.client.api_manager = manager
            with patch('src.translator._post_json_sync', side_effect=APIHTTPError(404)) as post, \
                    patch.object(self.translator, '_sleep_Responsive'):
                with self.assertRaises(AllKeysExhaustedError):
                    if title:
                        await self.translator.translate_title('A real title', source_type='wct')
                    else:
                        await self.translator._translate_chunk([(0, 'A paragraph')], 'wct')
            self.assertEqual(post.call_count, 1)

    async def test_timeout_and_unknown_token_usage_are_counted(self):
        key = self.manager.get_next()
        with patch('src.translator._post_json_sync', side_effect=APITransportError(True)):
            with self.assertRaises(APITransportError):
                await self.translator._call_gemini('p', 's', key)
        self.assertEqual(self.manager.get_stats()['total_requests'], 1)
        self.assertEqual(self.manager.get_stats()['failed_requests'], 1)
        self.assertEqual(self.manager.get_stats()['unknown_usage_requests'], 1)

    async def test_empty_response_still_accounts_server_usage(self):
        with patch('src.translator._post_json_sync', return_value=response('', 13)):
            with self.assertRaises(EmptyResponseError):
                await self.translator._call_gemini('p', 's', self.manager.get_next())
        self.assertEqual(self.manager.get_stats()['total_tokens'], 13)
        self.assertEqual(self.manager.get_stats()['unknown_usage_requests'], 0)

    async def test_missing_usage_metadata_remains_unknown(self):
        data = response(); data.pop('usageMetadata')
        with patch('src.translator._post_json_sync', return_value=data):
            text, tokens = await self.translator._call_gemini('p', 's', self.manager.get_next())
        self.assertEqual((text, tokens), ('Türkçe yanıt', 0))
        self.assertEqual(self.manager.get_stats()['unknown_usage_requests'], 1)

    async def test_503_retry_after_applies_to_selected_pair(self):
        key = self.manager.get_next()
        with patch('src.translator._post_json_sync', side_effect=APIHTTPError(503, 123)):
            with self.assertRaises(APIHTTPError) as caught:
                await self.translator._call_gemini('p', 's', key)
        self.assertEqual(caught.exception.retry_after, 123)
        self.assertGreater(key._cooldown_until, 0)
        self.assertIsNot(self.manager.get_next(), key)

    async def test_daily_attempt_limit_also_applies_to_400_fallback(self):
        self.manager.slots[0].daily_limit = 1
        with patch('src.translator._post_json_sync', side_effect=APIHTTPError(400)) as post:
            with self.assertRaises(AllKeysExhaustedError):
                await self.translator._call_gemini('p', 's', self.manager.get_next())
        self.assertEqual(post.call_count, 1)
        self.assertEqual(self.manager.slots[0].daily_requests, 1)

    async def test_cancelled_before_dispatch_does_not_consume_quota(self):
        event = Event(); event.set()
        with patch('src.translator._post_json_sync') as post:
            with self.assertRaises(TranslationCancelledError):
                await self.translator._call_gemini('p', 's', self.manager.get_next(), cancel_event=event)
        post.assert_not_called()
        self.assertEqual(self.manager.get_stats()['total_requests'], 0)

    async def test_cancelled_during_http_accounts_usage_and_discards_output(self):
        event = Event()
        def post(*args):
            event.set()
            return response()
        with patch('src.translator._post_json_sync', side_effect=post):
            with self.assertRaises(TranslationCancelledError):
                await self.translator._call_gemini('p', 's', self.manager.get_next(), cancel_event=event)
        self.assertEqual(self.manager.get_stats()['total_tokens'], 7)

    async def test_partial_chunk_only_resends_missing_indices(self):
        prompts = []
        def post(url, params, payload, timeout):
            prompts.append(deepcopy(payload))
            return response('[3] Üç\n[1] Bir\n[2] İki\n[2] Çelişki', 5) if len(prompts) == 1 else response('[2] İki', 7)
        with patch('src.translator._post_json_sync', side_effect=post), patch.object(self.translator, '_sleep_Responsive'):
            result = await self.translator._translate_chunk([(5, 'one'), (8, 'two'), (9, 'three')], 'wct')
        self.assertEqual([i for i, _ in result], [5, 8, 9])
        self.assertEqual([r.translated for _, r in result], ['Bir', 'İki', 'Üç'])
        self.assertEqual(sum(r.tokens_used for _, r in result), 12)
        retry = prompts[1]['contents'][0]['parts'][0]['text']
        self.assertIn('[2] two', retry)
        self.assertNotIn('[1] one', retry)
        self.assertNotIn('[3] three', retry)

    def toc_config(self):
        cfg = Config(); cfg.api_keys = [APIKeyEntry('test', ['first', 'second'])]
        cfg.rate_limit.rpm = 120; cfg.rate_limit.delay_between_requests = 0
        cfg.glossary.enabled = False
        return cfg

    def toc(self):
        toc = TOCManager(cache_dir=self.root)
        toc.data = {'wct': {'7': {str(i): {'orig': 'Chapter %s: English title %s' % (i, i), 'tr': ''} for i in (1, 2, 3)}}}
        self.assertTrue(toc.save())
        return toc

    async def test_toc_uses_shared_parts_and_partial_response_parser(self):
        toc = self.toc(); prompts = []
        def post(url, params, payload, timeout):
            prompts.append(deepcopy(payload))
            if len(prompts) == 1:
                return response('[3] Üç\n[1] Bir\n[2] İki\n[2] Çelişki')
            data = response()
            data['candidates'][0]['content']['parts'] = [{'thought': True, 'text': 'gizli'}, {'text': '[2] '}, {'text': 'İki'}]
            return data
        with patch('src.toc_manager._post_json_sync', side_effect=post):
            count = await toc.translate_missing_titles('wct', 7, self.toc_config())
        self.assertEqual(count, 3)
        self.assertEqual(len(prompts), 2)
        self.assertEqual([v['tr'] for v in toc.data['wct']['7'].values()], ['Bölüm 1: Bir', 'Bölüm 2: İki', 'Bölüm 3: Üç'])
        retry = prompts[1]['contents'][0]['parts'][0]['text']
        self.assertIn('[2]', retry)
        self.assertNotIn('[1]', retry)
        self.assertNotIn('[3]', retry)

    async def test_toc_cancellation_preserves_prior_partial_response(self):
        toc = self.toc(); event = Event(); calls = []
        def post(*args):
            calls.append(1)
            if len(calls) == 2:
                event.set()
            return response('[1] Bir')
        with patch('src.toc_manager._post_json_sync', side_effect=post):
            with self.assertRaises(TranslationCancelledError):
                await toc.translate_missing_titles('wct', 7, self.toc_config(), cancel_event=event)
        restored = TOCManager(cache_dir=self.root)
        self.assertEqual(restored.data['wct']['7']['1']['tr'], 'Bölüm 1: Bir')
        self.assertFalse(restored.data['wct']['7']['2']['tr'])

"""503/5xx yoğunluğunda modeller kullanıcı sırasıyla denenir (Arc 10/40 regresyonu)."""
import asyncio
from unittest import TestCase
from unittest.mock import patch

from src import api_manager as api_module
from src.api_manager import APIKeyManager, APIKeySlot
from src.exceptions import APIHTTPError, TranslationError
from src.rate_limiter import RateLimiter
from src.translator import GeminiTranslator

MODELS = ['gemini-3.5-flash-lite', 'gemini-3.1-flash-lite', 'gemini-3.8-flash', 'gemini-3.7-flash']


def ok(text='[1] Merhaba'):
    return {'candidates': [{'content': {'parts': [{'text': text}]}, 'finishReason': 'STOP'}],
            'usageMetadata': {'totalTokenCount': 5}}


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    async def sleep(self, seconds, *_args, **_kwargs):
        self.now += max(0.0, seconds)


class ModelFailoverTests(TestCase):
    def setUp(self):
        self.clock = FakeClock()
        for target, value in (('src.api_manager.time.monotonic', self.clock),
                              ('src.api_manager.interruptible_sleep', self.clock.sleep),
                              ('src.gemini_client.interruptible_sleep', self.clock.sleep)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make(self, keys=1, ok_models=()):
        manager = APIKeyManager([APIKeySlot(f'key{i}', list(MODELS)) for i in range(keys)])
        calls = []

        def post(url, params, payload, timeout):
            model = url.split('/models/')[1].split(':')[0]
            calls.append((model, params['key']))
            self.clock.now += 3
            if model in ok_models:
                return ok()
            raise APIHTTPError(503)

        translator = GeminiTranslator(manager, RateLimiter(), post=post)
        translator._sleep_Responsive = lambda delay, ev=None: self.clock.sleep(delay)
        return manager, translator, calls

    def test_fallback_selection_keeps_user_priority_order(self):
        manager = APIKeyManager([APIKeySlot('key0', list(MODELS))])
        first = manager.get_next()
        manager.mark_rate_limited(first, cooldown=60)
        # Eski kural "lite olmayan önce" diyerek 3.8-flash'ı seçiyordu.
        self.assertEqual(manager.get_next(is_fallback=True).model_name, 'gemini-3.1-flash-lite')

    def test_503_cools_model_on_every_key_and_grows(self):
        manager = APIKeyManager([APIKeySlot('key0', list(MODELS)), APIKeySlot('key1', list(MODELS))])
        pair = manager.get_next()
        manager.apply_http_error(pair, APIHTTPError(503))
        nxt = manager.get_next(is_fallback=True)
        self.assertEqual(nxt.model_name, 'gemini-3.1-flash-lite')
        first_wait = manager.mark_model_overloaded('gemini-3.5-flash-lite')
        self.assertGreater(first_wait, APIKeyManager.OVERLOAD_BASE_COOLDOWN)
        self.assertEqual(manager.mark_model_overloaded('gemini-3.5-flash-lite', 10_000), 10_000)
        manager.record_tokens(pair, 1)
        self.assertNotIn('gemini-3.5-flash-lite', manager._overload_strikes)

    def test_chunk_tries_every_model_in_order_during_503(self):
        _, translator, calls = self.make(ok_models={'gemini-3.7-flash'})
        result = asyncio.run(translator._translate_chunk([(0, 'こんにちは')], 'syosetu'))
        self.assertEqual([m for m, _ in calls], MODELS)
        self.assertEqual(result[0][1].model_used, 'gemini-3.7-flash')

    def test_persistent_503_rotates_all_models_and_waits_before_failing(self):
        _, translator, calls = self.make(keys=2)
        with self.assertRaises(TranslationError):
            asyncio.run(translator._translate_chunk([(0, 'こんにちは')], 'syosetu'))
        used = [m for m, _ in calls]
        self.assertEqual(used[:8], MODELS + MODELS)
        self.assertEqual(set(used), set(MODELS))
        self.assertGreaterEqual(len(used), translator._overload_budget())
        # Tek model aynı 503 fırtınasında ardışık tekrar edilmez.
        self.assertTrue(all(a != b for a, b in zip(used, used[1:])))
        self.assertGreater(self.clock.now - 1000.0, 300)

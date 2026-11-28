"""Shared API budget across real worker threads/event loops; no network."""
import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import tempfile
from threading import Barrier, Event, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src import config, rate_limiter
from src.exceptions import TranslationCancelledError
from src.toc_manager import TOCManager
from src.translator import create_translator


class Clock:
    def __init__(self):
        self.now = 0.0
        self.lock = Lock()

    def monotonic(self):
        with self.lock:
            return self.now

    def advance(self, seconds):
        with self.lock:
            self.now += seconds

    async def sleep(self, seconds, cancel_event=None):
        self.advance(seconds)
        await asyncio.sleep(0)


class RecordingWindow(deque):
    def __init__(self):
        super().__init__()
        self.grants = []

    def append(self, value):
        self.grants.append(value)
        super().append(value)


class RateLimiterTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        for target, value in (
            ('src.config.get_platform_paths', lambda: (self.directory,) * 5),
            ('src.api_budget.time', SimpleNamespace(time=self.clock.monotonic)),
            ('src.api_manager.interruptible_sleep', self.clock.sleep),
            ('src.rate_limiter._rate_limiter', None),
            ('src.rate_limiter.time', SimpleNamespace(monotonic=self.clock.monotonic)),
            ('src.rate_limiter.interruptible_sleep', self.clock.sleep),
        ):
            mock = patch(target, value); mock.start(); self.addCleanup(mock.stop)

    def cfg(self, rpm=2, delay=0):
        return config.Config(
            api_keys=[config.APIKeyEntry('offline-fixture', ['fixture-model'])],
            rate_limit=config.RateLimitConfig(rpm=rpm, delay_between_requests=delay),
            glossary=config.GlossaryConfig(enabled=False),
        )

    def test_reconfiguration_keeps_existing_clients_and_request_window(self):
        cfg = self.cfg(3)
        first = create_translator(cfg)
        asyncio.run(first.rate_limiter.acquire())
        cfg.rate_limit.rpm = 1
        self.assertIs(rate_limiter.configure_rate_limiter(cfg), first.rate_limiter)
        second = create_translator(cfg)
        self.assertIs(first.rate_limiter, second.rate_limiter)
        self.assertEqual(second.rate_limiter.get_remaining_rpm(), 0)
        self.assertEqual(asyncio.run(second.rate_limiter.acquire()), 60)

    def test_new_client_with_old_config_does_not_revert_live_policy(self):
        old = self.cfg(2)
        first = create_translator(old)
        newer = deepcopy(old); newer.rate_limit.rpm = 5
        newer.rate_limit.delay_between_requests = 0.5
        rate_limiter.configure_rate_limiter(newer)
        second = create_translator(old)
        self.assertIs(first.rate_limiter, second.rate_limiter)
        self.assertEqual((first.rate_limiter.rpm, first.rate_limiter.min_delay), (5, 0.5))

    def test_min_delay_applies_after_request_at_monotonic_zero(self):
        limiter = rate_limiter.RateLimiter(10, 2)
        asyncio.run(limiter.acquire())
        self.assertEqual(asyncio.run(limiter.acquire()), 2)

    def test_lower_rpm_waits_until_enough_old_requests_expire(self):
        limiter = rate_limiter.RateLimiter(3, 0)
        for _ in range(3):
            asyncio.run(limiter.acquire()); self.clock.advance(10)
        limiter.configure(1, 0)
        self.assertEqual(asyncio.run(limiter.acquire()), 50)
        self.assertEqual(list(limiter._request_timestamps), [80])

    def test_waiter_uses_increased_rpm_on_next_poll(self):
        limiter = rate_limiter.RateLimiter(1, 0)
        asyncio.run(limiter.acquire())

        async def change_policy(seconds, cancel_event=None):
            self.clock.advance(seconds)
            limiter.configure(2, 0)

        with patch('src.rate_limiter.interruptible_sleep', change_policy):
            self.assertEqual(asyncio.run(limiter.acquire()), 0.25)
        self.assertEqual(len(limiter._request_timestamps), 2)

    def test_waiter_rechecks_minimum_delay_after_settings_change(self):
        limiter = rate_limiter.RateLimiter(10, 1)
        asyncio.run(limiter.acquire())

        async def change_policy(seconds, cancel_event=None):
            self.clock.advance(seconds)
            limiter.configure(10, 3)

        with patch('src.rate_limiter.interruptible_sleep', change_policy):
            self.assertEqual(asyncio.run(limiter.acquire()), 3)

    def test_cancelled_waiter_does_not_reserve_capacity(self):
        limiter = rate_limiter.RateLimiter(1, 0)
        asyncio.run(limiter.acquire())
        cancel = Event()

        async def cancel_wait(seconds, cancel_event=None):
            cancel.set()

        with patch('src.rate_limiter.interruptible_sleep', cancel_wait):
            with self.assertRaises(TranslationCancelledError):
                asyncio.run(limiter.acquire(cancel))
        self.assertEqual(list(limiter._request_timestamps), [0])
        self.clock.advance(60)
        self.assertEqual(asyncio.run(limiter.acquire()), 0)

    def test_task_cancellation_leaves_limiter_available(self):
        limiter = rate_limiter.RateLimiter(1, 0)

        async def scenario():
            await limiter.acquire()
            waiting = asyncio.Event()

            async def block(seconds, cancel_event=None):
                waiting.set()
                await asyncio.Future()

            with patch('src.rate_limiter.interruptible_sleep', block):
                task = asyncio.create_task(limiter.acquire())
                await waiting.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError): await task
            self.clock.advance(60)
            await limiter.acquire()

        asyncio.run(scenario())
        self.assertEqual(list(limiter._request_timestamps), [60])

    def test_real_threads_share_sliding_window_and_delay(self):
        limiter = rate_limiter.RateLimiter(3, 0.5)
        window = RecordingWindow(); limiter._request_timestamps = window
        barrier = Barrier(6)

        def worker():
            barrier.wait(timeout=5)

            async def requests():
                for _ in range(5): await limiter.acquire()

            asyncio.run(requests())

        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(worker) for _ in range(6)]
            for future in futures: future.result(timeout=10)
        self.assertEqual(len(window.grants), 30)
        for previous, current in zip(window.grants, window.grants[1:]):
            self.assertGreaterEqual(current - previous, 0.5)
        for previous, current in zip(window.grants, window.grants[3:]):
            self.assertGreaterEqual(current - previous, 60)

    def test_real_threads_create_only_one_singleton(self):
        barrier = Barrier(8)

        def worker():
            barrier.wait(timeout=5)
            return create_translator(self.cfg()).rate_limiter

        with ThreadPoolExecutor(max_workers=8) as pool:
            limiters = list(pool.map(lambda _: worker(), range(8)))
        self.assertTrue(all(limiter is limiters[0] for limiter in limiters))

    def test_toc_and_chapter_use_the_same_budget_with_real_executors(self):
        cfg = self.cfg(1)
        translator = create_translator(cfg)
        barrier = Barrier(2)
        response = {'candidates': [{'content': {'parts': [{'text': '[1] Türkçe Başlık'}]}}]}
        with tempfile.TemporaryDirectory() as directory:
            toc = TOCManager(Path(directory))
            toc.data['wct']['7'] = {'1': {'orig': 'Chapter 1: Beginning'}}

            def worker(kind):
                barrier.wait(timeout=5)

                async def request():
                    if kind == 'toc':
                        operation = toc.translate_missing_titles('wct', 7, cfg)
                    else:
                        operation = translator._call_gemini('prompt', 'system', translator.api_manager.get_next())
                    return await asyncio.wait_for(operation, timeout=3)

                # Uygulama işçisiyle aynı yaşam döngüsü; gerçek to_thread
                # executor'ı kullanılır, inline test adaptörü kullanılmaz.
                loop = asyncio.new_event_loop()
                try:
                    return loop.run_until_complete(request())
                finally:
                    loop.close()

            with patch('src.toc_manager._post_json_sync', return_value=response) as toc_http, \
                    patch('src.translator._post_json_sync', return_value=response) as chapter_http, \
                    ThreadPoolExecutor(max_workers=2) as pool:
                tasks = [pool.submit(worker, kind) for kind in ('toc', 'chapter')]
                for task in tasks: task.result(timeout=10)
            self.assertEqual(toc_http.call_count, 1)
            self.assertEqual(chapter_http.call_count, 1)
            self.assertGreaterEqual(self.clock.monotonic(), 60)
            self.assertEqual(translator.rate_limiter.get_remaining_rpm(), 0)

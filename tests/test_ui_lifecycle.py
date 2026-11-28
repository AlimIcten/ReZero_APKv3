"""Shutdown, callback races and cooperative source cancellation; no network."""
import asyncio
from copy import deepcopy
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from src.ui_lifecycle import UIWorkController
from src.exceptions import TranslationCancelledError, ScrapingHTTPError
from src.scraper import SyosetuScraper, WCTScraper
from src.toc_manager import TOCManager
from src.config import Config
from src import update_checker


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.pending = []
        def schedule(callback, delay):
            event = Mock()
            self.pending.append((callback, event))
            return event
        self.jobs = UIWorkController(schedule)
        self.addCleanup(self.jobs.close)

    def test_close_cancels_queued_callbacks_and_rejects_new_work(self):
        callback = Mock()
        self.jobs.schedule(callback)
        self.jobs.close()
        self.assertTrue(self.jobs.cancel_event.is_set())
        for guarded, event in self.pending:
            event.cancel.assert_called_once()
            guarded(0)  # A dispatcher may already have dequeued it.
        callback.assert_not_called()
        self.assertIsNone(self.jobs.schedule(callback))
        self.assertIsNone(self.jobs.start(callback))

    def test_latest_updates_bound_queue_keep_order_and_respect_cancel_and_close(self):
        calls = []
        for value in range(1000):
            self.jobs.schedule_latest('progress', lambda dt, value=value: calls.append(value))
        self.assertEqual(len(self.jobs._callbacks), 1)
        self.jobs.schedule(lambda dt: calls.append('range'))
        self.jobs.schedule_latest('progress', lambda dt: calls.append('last'))
        for guarded, _ in self.pending:
            guarded(0)
        self.assertEqual(calls, ['range', 'last'])
        self.assertEqual(self.jobs._latest, {})

        cancel = threading.Event()
        callback = Mock()
        self.jobs.schedule_latest('progress', callback, cancel_event=cancel)
        cancel.set()
        self.pending[-1][0](0)
        self.assertEqual(self.jobs._latest, {})
        callback.assert_not_called()
        self.jobs.schedule_latest('progress', callback)
        self.jobs.close()
        for guarded, _ in self.pending:
            guarded(0)
        callback.assert_not_called()
        self.assertIsNone(self.jobs.schedule_latest('progress', callback))
        self.assertEqual(self.jobs._latest, {})

    def test_schedule_latest_forwards_optional_delay(self):
        recorded = []
        jobs = UIWorkController(lambda cb, delay: recorded.append((cb, delay)) or Mock())
        self.addCleanup(jobs.close)
        received = []
        jobs.schedule_latest('toc-filter', lambda dt: received.append(dt), 0.12)
        self.assertEqual(len(recorded), 1)
        self.assertAlmostEqual(recorded[0][1], 0.12)
        recorded[0][0](0.12)
        self.assertEqual(received, [0.12])

    def test_debounce_removes_only_the_selected_callback(self):
        first, second = Mock(), Mock()
        self.jobs.schedule(first); self.jobs.schedule(second)
        self.jobs.unschedule(first)
        for guarded, _ in self.pending:
            guarded(0)
        first.assert_not_called()
        second.assert_called_once_with(0)
        self.assertEqual(self.jobs._callbacks, {})

    def test_cancelled_job_discards_queued_progress_but_allows_completion(self):
        cancel = threading.Event()
        progress, completion = Mock(), Mock()
        self.jobs.schedule(progress, cancel_event=cancel)
        self.jobs.schedule(completion)
        cancel.set()
        for callback, _ in self.pending:
            callback(0)
        progress.assert_not_called()
        completion.assert_called_once_with(0)

    def test_close_waits_for_worker_and_discards_its_late_callback(self):
        entered, finished = threading.Event(), threading.Event()
        callback = Mock()
        def work():
            entered.set()
            self.jobs.cancel_event.wait(2)
            self.jobs.schedule(callback)
            finished.set()
        worker = self.jobs.start(work)
        self.assertTrue(entered.wait(2))
        self.jobs.close()
        self.assertTrue(finished.is_set())
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.jobs._workers, set())
        self.assertEqual(self.pending, [])

    def test_worker_and_scheduler_start_failures_do_not_leave_handles(self):
        with patch.object(self.jobs, '_thread_factory', return_value=Mock(start=Mock(side_effect=RuntimeError))):
            with self.assertRaises(RuntimeError):
                self.jobs.start(Mock())
        with patch.object(self.jobs, '_schedule', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.jobs.schedule(Mock())
        self.assertEqual(self.jobs._workers, set())
        self.assertEqual(self.jobs._callbacks, {})

    def test_callback_can_close_its_own_controller(self):
        self.jobs.schedule(lambda dt: self.jobs.close())
        self.pending[0][0](0)
        self.assertTrue(self.jobs.cancel_event.is_set())


class SourceCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_before_request_sends_nothing(self):
        cancel = threading.Event(); cancel.set()
        with patch('src.scraper._fetch_url_sync') as fetch:
            for scraper, method in ((SyosetuScraper(cancel_event=cancel), '_fetch_page'),
                                    (WCTScraper(cancel_event=cancel), '_fetch_html')):
                with self.assertRaises(TranslationCancelledError):
                    await getattr(scraper, method)('https://fixture.invalid/')
        fetch.assert_not_called()

    async def test_cancel_during_http_never_retries_or_returns_response(self):
        cancel = threading.Event()
        async def response(*args):
            cancel.set()
            return '<html>late response</html>'
        with patch('src.scraper.asyncio.to_thread', side_effect=response) as fetch:
            for cls, method in ((SyosetuScraper, '_fetch_page'), (WCTScraper, '_fetch_html')):
                cancel.clear()
                with self.assertRaises(TranslationCancelledError):
                    await getattr(cls(cancel_event=cancel), method)('https://fixture.invalid/')
            self.assertEqual(fetch.call_count, 2)

    async def test_cancel_interrupts_retry_after_wait(self):
        for cls, method in ((SyosetuScraper, '_fetch_page'), (WCTScraper, '_fetch_html')):
            cancel = threading.Event()
            entered = asyncio.Event()
            async def failed(*args):
                entered.set()
                raise ScrapingHTTPError(429, 'fixture', retry_after=300)
            with patch('src.scraper.asyncio.to_thread', side_effect=failed) as fetch:
                task = asyncio.create_task(getattr(cls(cancel_event=cancel), method)('https://fixture.invalid/'))
                await asyncio.wait_for(entered.wait(), 1)
                cancel.set()
                with self.assertRaises(TranslationCancelledError):
                    await asyncio.wait_for(task, 1)
                self.assertEqual(fetch.call_count, 1)

    async def test_cancelled_catalog_keeps_existing_snapshot_and_releases_job(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = TOCManager(Path(directory))
            self.assertTrue(manager.save())
            before, memory = manager.cache_path.read_bytes(), deepcopy(manager.data)
            cancel = threading.Event()
            async def late_result(*args):
                cancel.set()
                return []
            with patch('src.toc_manager.WCTScraper.fetch_arc_toc_with_titles', side_effect=late_result):
                with self.assertRaises(TranslationCancelledError):
                    await manager.fetch_and_merge_toc('wct', 7, Config(), cancel_event=cancel)
            self.assertEqual(manager.cache_path.read_bytes(), before)
            self.assertEqual(manager.data, memory)
            cancel.clear()
            with patch('src.toc_manager.WCTScraper.fetch_arc_toc_with_titles', new=AsyncMock(return_value=[])):
                with self.assertRaises(ValueError):  # Acquired the job; empty fixture is rejected.
                    await manager.fetch_and_merge_toc('wct', 7, Config(), cancel_event=cancel)


class UpdateCancellationTests(unittest.TestCase):
    def test_already_cancelled_checker_does_not_touch_config_or_network(self):
        cancel = threading.Event(); cancel.set()
        with patch.object(update_checker, 'get_config') as cfg:
            with self.assertRaises(TranslationCancelledError):
                update_checker.check_for_new_chapters(cancel_event=cancel)
        cfg.assert_not_called()

    def test_cancel_during_fallback_prevents_next_request(self):
        cancel = threading.Event()
        def first_page(*args, **kwargs):
            cancel.set()
            return '<a class="c-pager__item--last" href="?p=2">Last</a>'
        with patch.object(update_checker, '_fetch_url_sync', side_effect=first_page) as fetch:
            with self.assertRaises(TranslationCancelledError):
                update_checker.fetch_syosetu_latest_chapter_sync(7, 'fixture', cancel_event=cancel)
        self.assertEqual(fetch.call_count, 1)

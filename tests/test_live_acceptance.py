"""The opt-in acceptance runner itself is tested only with mocked HTTP/HTML."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, redirect_stderr
import io
import json
from pathlib import Path
import re
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from tools.live_acceptance import PostLimit, main, run_acceptance
from src.exceptions import TranslationCancelledError
from src.scraper import Chapter, ChapterInfo
from test_stress_suite import inline_to_thread


class LiveAcceptanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.options = SimpleNamespace(live=True, destination=self.root / 'acceptance',
            model='explicit-fixture-model', max_posts=12, timeout=30, wct=(7, '11.5'), syosetu=(7, '75B'))
        network = patch('socket.create_connection', side_effect=AssertionError('Offline acceptance tests'))
        network.start(); self.addCleanup(network.stop)

    def test_cli_refuses_network_without_explicit_live_flag(self):
        with redirect_stderr(io.StringIO()), patch('tools.live_acceptance.run_acceptance') as run:
            with self.assertRaises(SystemExit) as error:
                main(['--destination', str(self.options.destination), '--model', 'fixture',
                      '--wct', '7:0', '--syosetu', '7:75B', '--max-posts', '12'])
        self.assertEqual(error.exception.code, 2)
        run.assert_not_called()
        self.assertFalse(self.options.destination.exists())

    def test_missing_key_and_existing_destination_preserve_all_files(self):
        with self.assertRaises(ValueError):
            run_acceptance(self.options, '')
        self.assertFalse(self.options.destination.exists())
        self.options.destination.mkdir()
        sentinel = self.options.destination / 'config.json'
        sentinel.write_text('existing-user-fixture')
        with self.assertRaises(FileExistsError):
            run_acceptance(self.options, 'fixture-only')
        self.assertEqual(sentinel.read_text(), 'existing-user-fixture')

    def test_physical_post_limit_is_atomic_across_threads_and_failed_requests_count(self):
        post = Mock(side_effect=OSError('fixture failure'))
        event = threading.Event()
        limit = PostLimit(3, post, event)
        def attempt(_):
            try:
                limit()
            except (OSError, TranslationCancelledError):
                pass
        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(attempt, range(12)))
        self.assertEqual(post.call_count, 3)
        self.assertEqual(limit.count, 3)
        self.assertTrue(limit.limit_reached)
        self.assertTrue(event.is_set())

    def fixture_stack(self):
        patches = ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(patch('asyncio.to_thread', new=inline_to_thread))
        patches.enter_context(patch('src.pipeline.WCTScraper.get_chapter', new=AsyncMock(return_value=Chapter(
            1, 'Chapter 11.5: The gate', 'Arc 7', 7, 'https://witchculttranslation.com/fixture/',
            ['A source line.', 'A second source line.'], source_type='wct', chapter_key='11.5'))))
        patches.enter_context(patch('src.pipeline.SyosetuScraper.get_chapter_content', new=AsyncMock(return_value=Chapter(
            321, '第75B話 門', '第七章', 7, 'https://ncode.syosetu.com/n2267be/321/',
            ['門の前に立つ。', '次の言葉。'], source_type='syosetu', chapter_key='75B'))))
        patches.enter_context(patch('src.pipeline.SyosetuScraper.get_chapter_list', new=AsyncMock(return_value=[
            ChapterInfo(321, '第75B話 門', 'https://ncode.syosetu.com/n2267be/321/',
                        arc_title='第七章', arc_number=7, chapter_key='75B')])))
        # Keep real limiter/budget code, avoid waiting for wall-clock delay in fixtures.
        from src.session import AppSession
        create = AppSession.create_pipeline
        def configured(session, **kwargs):
            cfg = session.get_config()
            cfg.rate_limit.rpm, cfg.rate_limit.delay_between_requests = 120, 0
            return create(session, config=cfg, **kwargs)
        patches.enter_context(patch.object(AppSession, 'create_pipeline', configured))
        return patches

    @staticmethod
    def response(url, params, payload, timeout):
        prompt = payload['contents'][0]['parts'][0]['text']
        indices = re.findall(r'(?m)^\[(\d+)\]', prompt)
        text = ('\n'.join(f'[{i}] Kapı önünde geçen Türkçe cümle {i}.' for i in indices)
                if indices else 'Kapının Önünde')
        return {'candidates': [{'content': {'parts': [{'text': text}]}}],
                'usageMetadata': {'totalTokenCount': 8}}

    def test_full_runner_verifies_two_sources_epubs_and_request_free_repeat_without_saving_key(self):
        self.fixture_stack()
        post = Mock(side_effect=self.response)
        before_cwd = Path.cwd()
        report = run_acceptance(self.options, 'fixture-secret-not-for-report', post=post)
        self.assertTrue(report['passed'], report)
        self.assertEqual(report['status'], 'passed')
        self.assertEqual(report['posts_dispatched'], post.call_count)
        self.assertEqual(post.call_count, 5)
        self.assertEqual(Path.cwd(), before_cwd)
        for item in report['chapters']:
            self.assertTrue(item['source_matches'])
            self.assertTrue(item['epub_valid'])
            self.assertTrue(item['repeat_without_post'])
            self.assertEqual(item['paragraphs'], 2)
            self.assertEqual(item['translated_paragraphs'], 2)
        self.assertEqual(len(list(self.options.destination.glob('output/*.epub'))), 2)
        saved = self.options.destination / 'acceptance-report.json'
        self.assertEqual(json.loads(saved.read_text()), report)
        self.assertNotIn('fixture-secret-not-for-report', saved.read_text())
        self.assertNotIn('fixture-secret-not-for-report', (self.options.destination / 'config.json').read_text())
        self.assertFalse((self.options.destination / '.env').exists())

    def test_pipeline_failure_is_not_reported_as_acceptance(self):
        self.fixture_stack()
        with patch('src.pipeline.WCTScraper.get_chapter', new=AsyncMock(side_effect=RuntimeError('fixture'))):
            post = Mock(side_effect=AssertionError('No POST expected without source'))
            report = run_acceptance(self.options, 'fixture-only', post=post)
        self.assertFalse(report['passed'])
        self.assertEqual(report['chapters'][0]['error_type'], 'MissingCheckpoint')
        post.assert_not_called()

    def test_full_pipeline_cannot_exceed_configured_post_budget(self):
        self.fixture_stack()
        self.options.max_posts = 1
        post = Mock(side_effect=self.response)
        report = run_acceptance(self.options, 'fixture-only', post=post)
        self.assertFalse(report['passed'])
        self.assertEqual(post.call_count, 1)
        self.assertEqual(report['posts_dispatched'], 1)
        self.assertLess(len(report['chapters']), 2)

    def test_timeout_reports_failure_without_exception_contents(self):
        async def wait(*args):
            await asyncio.sleep(2)
        self.options.timeout = .01
        with patch('tools.live_acceptance.run_sources', side_effect=wait):
            report = run_acceptance(self.options, 'fixture-only', post=Mock())
        self.assertFalse(report['passed'])
        self.assertEqual(report['status'], 'timeout')
        self.assertEqual(report['posts_dispatched'], 0)


if __name__ == '__main__':
    unittest.main()

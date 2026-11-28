"""Explicit project sessions under shared-process and real-thread use."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import re
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from src.session import AppSession
from src.exceptions import TranslationCancelledError
from test_stress_suite import inline_to_thread


class SessionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        glossary = self.root / 'shared-base.json'
        glossary.write_text('{"terms":{"スバル":"Subaru","Subaru":"Subaru"}}')
        self.sessions = []
        for name in ('first', 'second'):
            root = self.root / name; root.mkdir()
            data = {'models': [name + '-model'],
                    'api_keys': [{'key': name + '-fixture', 'models': [name + '-model'],
                                  'daily_limit': 3, 'model_daily_limits': {name + '-model': 2}}],
                    'rate_limit': {'rpm': 120, 'delay_between_requests': 0},
                    'glossary': {'path': str(glossary)}}
            (root / 'config.json').write_text(json.dumps(data))
            session = AppSession(root, platform_name='linux')
            self.addCleanup(session.close)
            self.sessions.append(session)
        self.a, self.b = self.sessions
        network = patch('socket.create_connection', side_effect=AssertionError('Offline session tests'))
        network.start(); self.addCleanup(network.stop)

    def test_repositories_glossaries_and_arc_caches_are_owned_by_each_session(self):
        a, b = self.a.get_glossary(), self.b.get_glossary()
        self.assertIsNot(a, b)
        self.assertEqual(a.glossary_path, b.glossary_path)
        self.assertTrue(a.add_user_term('Halibel', 'Halibel'))
        self.assertFalse(b.has_term('Halibel'))
        cp = self.a.checkpoint_manager()
        state = cp.create_state('arc7_chapter75B', ['Source'], source_type='wct')
        cp.save(state)
        self.assertEqual(len(self.b.checkpoint_manager().list_summaries()), 0)
        first_toc, second_toc = self.a.get_toc_manager(), self.b.get_toc_manager()
        first_toc.data['wct'] = {'7': {'75B': {'orig': 'Chapter 75B: Fixture', 'tr': 'Başlık'}}}
        self.assertTrue(first_toc.save())
        self.assertEqual(second_toc.get_cached_entries('wct', 7), [])
        self.a.arc_manager().set_translated_title(7, 'Birinci Arc')
        self.assertNotEqual(self.b.arc_manager().get_translated_title(7), 'Birinci Arc')
        self.assertNotEqual(self.a.get_local_progress(source='wct').last_worked_chapter,
                            self.b.get_local_progress(source='wct').last_worked_chapter)

    def test_explicit_factories_never_fall_back_to_process_singletons(self):
        forbidden = ['src.config.get_platform_paths', 'src.config.get_config',
                     'src.pipeline.get_config', 'src.pipeline.get_background_manager',
                     'src.pipeline.create_translator', 'src.translator.get_config',
                     'src.translator.get_glossary', 'src.translator.get_rate_limiter',
                     'src.toc_manager.get_config', 'src.toc_manager.get_glossary',
                     'src.toc_manager.get_rate_limiter', 'src.update_checker.get_config',
                     'src.update_checker.load_user_settings']
        with ExitStack() as patches:
            for name in forbidden: patches.enter_context(patch(name, side_effect=AssertionError(name)))
            pipeline = self.a.create_pipeline()
            pipeline._ensure_translator()
            self.assertIs(pipeline.checkpoint, self.a.checkpoint_manager())
            self.assertEqual(pipeline.arc_manager.cache_path.parent, self.a.paths[1])
            self.assertIs(pipeline.translator.rate_limiter, self.a.rate_limiter)
            self.assertIs(pipeline.translator.glossary, self.a.get_glossary())
            self.assertEqual(pipeline.translator.api_manager.budget.path.parent, self.a.paths[1])
            self.assertIs(pipeline.logger, self.a.logger)
            self.assertIs(pipeline.translator.logger, self.a.logger)
            self.a.get_local_progress()

    def test_callbacks_and_limiter_updates_do_not_cross_projects(self):
        first, second = Mock(), Mock()
        self.a.register_ui_callback(first); self.b.register_ui_callback(second)
        self.a.logger.info('first-only-fixture')
        first.assert_called_once_with('first-only-fixture'); second.assert_not_called()
        self.b.get_config()
        self.b.rate_limiter.record_dispatch()
        before = (self.b.rate_limiter.rpm, self.b.rate_limiter.min_delay, list(self.b.rate_limiter._request_timestamps))
        self.assertTrue(self.a.save_user_rpm(24))
        self.assertEqual((self.b.rate_limiter.rpm, self.b.rate_limiter.min_delay,
                          list(self.b.rate_limiter._request_timestamps)), before)
        self.a.close()
        self.a.logger.info('closed-fixture')
        self.b.logger.info('second-only-fixture')
        first.assert_called_once(); second.assert_called_once_with('second-only-fixture')
        self.assertEqual(self.b.get_config().api_keys[0].key, 'second-fixture')
        with self.assertRaises(RuntimeError): self.a.create_pipeline()

    def test_real_threads_translate_using_only_their_keys_models_budgets_and_callbacks(self):
        barrier = threading.Barrier(2)
        requests = []
        listeners = [Mock(), Mock()]
        for session, listener in zip(self.sessions, listeners): session.register_ui_callback(listener)
        def post_for(name):
            def post(url, params, payload, timeout):
                requests.append((name, params['key'], url.split('/models/', 1)[1].split(':')[0]))
                barrier.wait(timeout=5)
                return {'candidates': [{'content': {'parts': [{'text': 'Türkçe Başlık'}]}}],
                        'usageMetadata': {'totalTokenCount': 9}}
            return post
        for name, session in zip(('first', 'second'), self.sessions): session.post_json = post_for(name)
        translators = [session.create_translator() for session in self.sessions]
        def translate(translator):
            return asyncio.run(translator.translate_title('Chapter 1: An English title', 'wct', chapter_key='1'))
        with patch('asyncio.to_thread', new=inline_to_thread), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(translate, translators))
        self.assertEqual(results, ['Bölüm 1: Türkçe Başlık'] * 2)
        self.assertEqual(set(requests), {('first', 'first-fixture', 'first-model'),
                                         ('second', 'second-fixture', 'second-model')})
        self.assertIsNot(translators[0].rate_limiter, translators[1].rate_limiter)
        for session, translator in zip(self.sessions, translators):
            self.assertEqual(translator.api_manager.get_stats()['total_requests'], 1)
            self.assertEqual(translator.api_manager.get_stats()['total_tokens'], 9)
            self.assertTrue((session.paths[1] / '.api-budget.json').exists())

    def test_full_pipelines_write_distinct_checkpoints_epubs_and_progress_without_global_services(self):
        from src.scraper import Chapter
        pipelines, posts = [], []
        for label, session in zip(('Birinci', 'İkinci'), self.sessions):
            def post(url, params, payload, timeout, label=label):
                prompt = payload['contents'][0]['parts'][0]['text']
                indices = re.findall(r'(?m)^\[(\d+)\]', prompt)
                text = ('\n'.join(f'[{i}] {label} oturum için çevrilen paragraf {i}.' for i in indices)
                        if indices else label + ' Başlık')
                return {'candidates': [{'content': {'parts': [{'text': text}]}}],
                        'usageMetadata': {'totalTokenCount': 9}}
            session.post_json = Mock(side_effect=post); posts.append(session.post_json)
            pipeline = session.create_pipeline(); pipelines.append(pipeline)
        def chapter(*args, **kwargs):
            return Chapter(1, 'Chapter 11.5: A clear title', 'Arc 7', 7,
                           'https://witchculttranslation.com/arc-7-chapter-11-5/',
                           ['first source line here.', 'another source line here.'], source_type='wct', chapter_key='11.5')
        async def translate():
            return await asyncio.gather(*(p.translate_chapter(1, relative_index='11.5', arc_number=7, source='wct')
                                          for p in pipelines))
        with patch('asyncio.to_thread', new=inline_to_thread), \
                patch('src.pipeline.WCTScraper.get_chapter', new=AsyncMock(side_effect=chapter)):
            self.assertEqual(asyncio.run(translate()), [True, True])
        for label, session, pipeline, post in zip(('Birinci', 'İkinci'), self.sessions, pipelines, posts):
            state = session.checkpoint_manager().load_chapter(7, '11.5', source='wct')
            self.assertTrue(state.is_complete)
            self.assertIn(label, state.translated_paragraphs[0])
            self.assertTrue(list(Path(pipeline.config.output.epub_dir).glob('*.epub')))
            self.assertEqual(session.load_user_settings()['last_active_arc'], 7)
            self.assertEqual(post.call_count, 2)
            self.assertEqual(pipeline.translator.api_manager.get_stats()['total_requests'], 2)
        self.assertNotEqual(pipelines[0].checkpoint.checkpoint_dir, pipelines[1].checkpoint.checkpoint_dir)
        before = posts[0].call_count
        with patch('src.pipeline.WCTScraper.get_chapter', new=AsyncMock(side_effect=AssertionError('Completed chapter is local'))):
            self.assertTrue(asyncio.run(pipelines[0].translate_chapter(1, relative_index='11.5', arc_number=7, source='wct')))
        self.assertEqual(posts[0].call_count, before)

    def test_toc_translation_uses_each_session_model_budget_and_cache(self):
        managers = []
        for label, session in zip(('Birinci', 'İkinci'), self.sessions):
            session.post_json = Mock(return_value={
                'candidates': [{'content': {'parts': [{'text': '[1] ' + label + ' Başlık'}]}}],
                'usageMetadata': {'totalTokenCount': 5}})
            manager = session.get_toc_manager(); managers.append(manager)
            manager.data['wct'] = {'7': {'1': {'orig': 'Chapter 1: An English title', 'tr': ''}}}
            self.assertTrue(manager.save())
        async def translate():
            return await asyncio.gather(*(manager.translate_missing_titles('wct', 7) for manager in managers))
        with patch('asyncio.to_thread', new=inline_to_thread):
            self.assertEqual(asyncio.run(translate()), [1, 1])
        for label, session, manager in zip(('Birinci', 'İkinci'), self.sessions, managers):
            self.assertIn(label, manager.get_cached_entries('wct', 7)[0].translated_title)
            self.assertEqual(session.post_json.call_count, 1)
            self.assertEqual(json.loads((session.paths[1] / '.api-budget.json').read_text())['keys'].__len__(), 1)

    def test_cancelled_toc_job_counts_response_but_never_publishes_after_session_close(self):
        manager = self.a.get_toc_manager()
        manager.data['wct'] = {'7': {'1': {'orig': 'Chapter 1: An English title', 'tr': ''}}}
        self.assertTrue(manager.save())
        def post(*args):
            self.a.close()
            return {'candidates': [{'content': {'parts': [{'text': '[1] Türkçe Başlık'}]}}],
                    'usageMetadata': {'totalTokenCount': 5}}
        self.a.post_json = Mock(side_effect=post)
        progress = Mock()
        with patch('asyncio.to_thread', new=inline_to_thread):
            with self.assertRaises(TranslationCancelledError):
                asyncio.run(manager.translate_missing_titles('wct', 7, progress_cb=progress))
        progress.assert_not_called()
        self.assertEqual(json.loads(manager.cache_path.read_text())['wct']['7']['1']['tr'], '')
        self.assertEqual(self.a.post_json.call_count, 1)

    def test_checkers_write_only_their_own_settings(self):
        from src.release_tracker import ReleaseTracker
        from src.toc_manager import TOCEntry
        self.a.save_user_setting('seen_wct_arc7', '1')
        with patch('src.update_checker.refresh_catalogs_sync', return_value={'wct': [TOCEntry(7, '2', 'Chapter 2')]}):
            result = self.a.check_for_new_chapters(target_arc=7)
        self.assertTrue(result.has_new_wct)
        self.assertEqual([e['key'] for e in ReleaseTracker(self.a.paths[1]).pending()], ['2'])
        self.assertFalse((self.b.paths[1] / 'release_tracker.json').exists())
        self.assertEqual(self.b.load_user_settings(), {})

    def test_closing_session_cancels_its_pipeline_without_cancelling_other_session(self):
        first, second = self.a.create_pipeline(), self.b.create_pipeline()
        first.cancel_event.set()
        self.assertFalse(self.a.cancel_event.is_set())
        self.assertFalse(second.cancel_event.is_set())
        fresh = self.a.create_pipeline()
        self.a.close()
        self.assertTrue(fresh.cancel_event.is_set())
        self.assertFalse(second.cancel_event.is_set())

    def test_close_during_http_keeps_usage_but_does_not_return_or_retry_translation(self):
        listener = Mock(); self.a.register_ui_callback(listener)
        def post(*args):
            self.a.close()
            self.a.logger.info('must-not-reach-ui')
            return {'candidates': [{'content': {'parts': [{'text': 'Türkçe Başlık'}]}}],
                    'usageMetadata': {'totalTokenCount': 9}}
        post_mock = Mock(side_effect=post); self.a.post_json = post_mock
        translator = self.a.create_translator()
        with patch('asyncio.to_thread', new=inline_to_thread):
            with self.assertRaises(TranslationCancelledError):
                asyncio.run(translator.translate_title('Chapter 1: An English title', 'wct', chapter_key='1'))
        self.assertEqual(post_mock.call_count, 1)
        self.assertEqual(translator.api_manager.get_stats()['total_requests'], 1)
        self.assertEqual(translator.api_manager.get_stats()['total_tokens'], 9)
        self.assertNotIn('must-not-reach-ui', [call.args[0] for call in listener.call_args_list])
        self.assertFalse(self.b.cancel_event.is_set())

    def test_session_close_interrupts_waiting_job_ownership_before_any_api(self):
        from src.job_coordinator import JobCoordinator
        pipeline = self.a.create_pipeline()
        async def run():
            async with JobCoordinator(pipeline.checkpoint.checkpoint_dir).claim('chapter-translation'):
                task = asyncio.create_task(pipeline.translate_chapter(1, relative_index='1', arc_number=7, source='wct'))
                await asyncio.sleep(.05)
                self.a.close()
                with self.assertRaises(TranslationCancelledError): await asyncio.wait_for(task, 1)
        asyncio.run(run())

    def test_background_service_uses_injected_session_and_stops_on_failure(self):
        from service.main import run_ephemeral_check_service
        background = Mock()
        background.is_scheduled_update_check.return_value = False
        self.a._background = background
        self.assertTrue(self.a.save_user_setting('update_check_interval_hours', 6))
        with patch.object(self.a, 'check_for_new_chapters', side_effect=RuntimeError('fixture')), \
                patch('service.main.load_user_settings', side_effect=AssertionError('global settings')), \
                patch('service.main.get_background_manager', side_effect=AssertionError('global background')):
            run_ephemeral_check_service(services=self.a)
        background.stop_ephemeral_service.assert_called_once()
        background.schedule_update_check_alarm.assert_called_once_with(6)
        self.assertEqual(self.b.load_user_settings(), {})

    def test_service_initialization_failure_still_stops_without_api_retry(self):
        from service.main import main
        background = Mock()
        with patch('src.session.AppSession.from_platform', side_effect=RuntimeError('storage fixture')), \
                patch('service.main.get_background_manager', return_value=background), \
                patch('service.main.check_for_new_chapters') as check:
            main()
        check.assert_not_called()
        background.stop_ephemeral_service.assert_called_once()

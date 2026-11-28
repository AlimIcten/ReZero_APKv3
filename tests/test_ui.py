"""Kivy integration checks; explicitly skipped when Kivy is unavailable."""
import importlib.util
import json
from dataclasses import asdict
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from src.ui_lifecycle import UIWorkController
from unittest.mock import AsyncMock, Mock, patch


@unittest.skipUnless(importlib.util.find_spec('kivy'), 'Kivy runtime required')
class UITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kivy_home = tempfile.TemporaryDirectory()
        os.environ['KIVY_HOME'] = cls.kivy_home.name
        os.environ['KIVY_NO_ARGS'] = '1'
        import main
        cls.main = main

    @classmethod
    def tearDownClass(cls):
        cls.kivy_home.cleanup()

    def make_owner(self):
        """Inject legacy test doubles explicitly; production uses AppSession."""
        owner = Mock()
        services = SimpleNamespace()
        names = ('get_config', 'get_platform_paths', 'get_glossary', 'get_toc_manager',
                 'get_background_manager', 'load_user_settings', 'save_user_setting',
                 'save_user_models', 'save_user_rpm', 'save_user_api_key', 'get_logger',
                 'get_local_progress', 'get_resume_target', 'get_update_check_status', 'deliver_pending_notifications', 'check_for_new_chapters', 'build_epub_from_state')
        for name in names:
            setattr(services, name, lambda *a, _name=name, **kw: getattr(self.main, _name)(*a, **kw))
        services.checkpoint_manager = lambda directory: self.main.CheckpointManager(directory)
        services.translation_lock = self.main._ACTIVE_JOB_LOCK
        owner.services = services
        return owner

    def test_range_validation(self):
        for text in ['nan', 'inf', '1-inf', '-1', '4-2', '']:
            with self.subTest(text=text), self.assertRaises(ValueError): self.main.parse_range(text)
        self.assertEqual(self.main.parse_range('1-2.5'), ('1', '2.5'))
        self.assertEqual(self.main.parse_range('0'), ('0', '0'))
        self.assertEqual(self.main.parse_range('75A-75J'), ('75A', '75J'))
        self.assertEqual(self.main.parse_range('75.1234567891-75.1234567892'), ('75.1234567891', '75.1234567892'))
        with self.assertRaises(ValueError): self.main.parse_range('75J-75A')

    def test_checkpoint_measurement_publishes_only_on_ui_callback_and_handles_delayed_error(self):
        report = {'results': [{'chapters': 2, 'first_listing_new_manager': {'p95_ms': 3},
                   'listing_warm': {'p95_ms': 1}, 'chunk_save_with_backup_and_index': {'p95_ms': 2}}]}
        with tempfile.TemporaryDirectory() as directory:
            for outcome in (report, OSError('fixture')):
                with self.subTest(outcome=type(outcome).__name__):
                    callbacks = []
                    owner = SimpleNamespace(_benchmark_busy=False, is_running=False,
                        _toc_busy=False, _checking_updates=False, btn_benchmark=Mock(),
                        btn_copy_benchmark=Mock(disabled=True), update_status=Mock(), append_log=Mock(),
                        services=SimpleNamespace(get_platform_paths=lambda: (None, Path(directory)),
                            cancellation=lambda event: event, get_logger=lambda: Mock()))
                    def start(target): target(); return object()
                    owner._ui_jobs = SimpleNamespace(start=start, schedule=lambda cb: callbacks.append(cb),
                                                     cancel_event=self.main.threading.Event())
                    with patch('src.checkpoint_benchmark.run_checkpoint_benchmark',
                               side_effect=outcome if isinstance(outcome, Exception) else None,
                               return_value=report) as measure:
                        self.main.EMTAppLayout._on_checkpoint_benchmark(owner, None)
                    self.assertTrue(owner.btn_benchmark.disabled)
                    self.assertTrue(owner._benchmark_busy)
                    measure.assert_called_once()
                    for callback in callbacks: callback(0)
                    self.assertFalse(owner._benchmark_busy)
                    self.assertFalse(owner.btn_benchmark.disabled)
                    if isinstance(outcome, Exception):
                        self.assertIn('tamamlanamadı', owner.update_status.call_args.args[0])
                        self.assertTrue(owner.btn_copy_benchmark.disabled)
                    else:
                        self.assertEqual(owner._benchmark_report, report)
                        self.assertFalse(owner.btn_copy_benchmark.disabled)
                        with patch.object(self.main.Clipboard, 'copy') as copy:
                            self.main.EMTAppLayout._copy_benchmark_report(owner, None)
                        self.assertEqual(json.loads(copy.call_args.args[0]), report)

    def test_separate_translation_views_own_inputs_and_target_their_controller(self):
        from src.ui.views import TranslationView, ViewAttribute
        first, second = Mock(), Mock()
        views = [TranslationView(first, name='first'), TranslationView(second, name='second')]
        for view in views: view.build_content()
        self.assertIsNot(views[0].arc_input, views[1].arc_input)
        views[0].range_input.text = '75A'
        self.assertNotEqual(views[1].range_input.text, '75A')
        views[0].start_btn.dispatch('on_press')
        first.start_translation.assert_called_once_with(views[0].start_btn)
        second.start_translation.assert_not_called()
        class Owner:
            arc_input = ViewAttribute('screen', 'arc_input')
        owner = Owner(); owner.screen = views[0]
        self.assertIs(owner.arc_input, views[0].arc_input)

    def test_recycle_rows_use_injected_callbacks_instead_of_running_app(self):
        first, second = Mock(), Mock()
        row = self.main.TOCRecycleRow(action_callback=first, chapter_key='11.5', is_done=False)
        other = self.main.TOCRecycleRow(action_callback=second, chapter_key='75B', is_done=True)
        library = self.main.LibraryRecycleRow(action_callback=first, chapter_id='arc7_chapter1', can_read=True)
        glossary = self.main.GlossaryRecycleRow(delete_callback=first, src_term='Halibel', is_custom=True)
        with patch.object(self.main.App, 'get_running_app', side_effect=AssertionError('global UI owner')):
            row._on_action_pressed(None)
            first.assert_called_once_with('11.5', False); second.assert_not_called()
            other._on_action_pressed(None)
            second.assert_called_once_with('75B', True)
            library._on_read(None)
            first.assert_called_with('arc7_chapter1', 'read', None)
            glossary._on_del(None)
            first.assert_called_with('Halibel')

    def test_two_layouts_keep_settings_logs_widgets_jobs_and_cancellation_separate(self):
        from src.session import AppSession
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            glossary = base / 'glossary.json'; glossary.write_text('{"terms":{"Subaru":"Subaru"}}')
            sessions, layouts = [], []
            try:
                for name in ('first', 'second'):
                    root = base / name; root.mkdir()
                    (root / 'config.json').write_text(json.dumps({
                        'models': [name + '-model'],
                        'api_keys': [{'key': name + '-fixture', 'models': [name + '-model']}],
                        'glossary': {'path': str(glossary)}}))
                    session = AppSession(root, platform_name='linux'); sessions.append(session)
                    layout = self.main.EMTAppLayout(services=session); layouts.append(layout)
                    layout._prefill_api_key()
                first, second = layouts
                self.assertEqual(first.saved_api_keys, ['first-fixture'])
                self.assertEqual(second.saved_api_keys, ['second-fixture'])
                self.assertEqual(first.api_key_input.text, '')
                self.assertEqual(second.api_key_input.text, '')
                self.assertEqual((first.user_models, second.user_models), (['first-model'], ['second-model']))
                sessions[0].logger.info('only-first-root-fixture')
                self.assertIn('only-first-root-fixture', first._pending_logs)
                self.assertNotIn('only-first-root-fixture', second._pending_logs)
                self.assertIsNot(first.api_key_input, second.api_key_input)
                self.assertTrue(sessions[0].translation_lock.acquire(blocking=False))
                try:
                    self.assertTrue(sessions[1].translation_lock.acquire(blocking=False))
                    sessions[1].translation_lock.release()
                    first.is_running = True; first.request_stop()
                    self.assertTrue(first._cancel_event.is_set())
                    self.assertFalse(second._cancel_event.is_set())
                finally:
                    sessions[0].translation_lock.release()
            finally:
                for layout in layouts:
                    layout._ui_alive = False
                    layout._ui_jobs.close()
                    layout.services.unregister_ui_callback(layout.append_log)
                for session in sessions: session.close()

    def test_delayed_error_callbacks(self):
        for method in ['_on_fetch_toc_pressed', '_on_translate_toc_titles_pressed', '_on_check_new_chapters_now']:
            with self.subTest(method=method):
                scheduled = []
                owner = self.make_owner()
                owner._ui_jobs = UIWorkController(lambda cb, delay: self.main.Clock.schedule_once(cb, delay), lambda **kw: self.main.threading.Thread(**kw))
                owner._toc_busy = False; owner._checking_updates = False
                owner.toc_selected_source = 'wct'; owner.toc_selected_arc = 7
                owner.arc_input.text = '7'
                toc = Mock(); toc.get_cached_entries.return_value = []
                toc.fetch_and_merge_toc = AsyncMock(side_effect=RuntimeError('fixture failure'))
                def thread(target, **kwargs): return Mock(start=target)
                with patch.object(self.main.threading, 'Thread', side_effect=thread), patch.object(self.main.Clock, 'schedule_once', side_effect=lambda cb, *args: scheduled.append(cb)), patch.object(self.main, 'get_toc_manager', return_value=toc), patch.object(self.main, 'check_for_new_chapters', side_effect=RuntimeError('fixture failure')):
                    getattr(self.main.EMTAppLayout, method)(owner, None)
                self.assertTrue(scheduled)
                for callback in scheduled: callback(0)
                if method.startswith('_on_check'):
                    owner.append_log.assert_called_with('[Kontrol Hatası]: fixture failure')
                else:
                    self.assertIn('fixture failure', owner.toc_arc_title_lbl.text)

    def test_build_all_tabs_and_lifecycle(self):
        from src.config import Config, OutputConfig, GlossaryConfig
        from src.toc_manager import TOCManager
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cfg = Config(output=OutputConfig(epub_dir=str(root/'out'), checkpoint_dir=str(root/'cp'), log_dir=str(root/'logs')), glossary=GlossaryConfig(enabled=False))
            with patch.object(self.main, 'get_config', return_value=cfg), patch.object(self.main, 'load_user_settings', return_value={}), patch.object(self.main, 'get_toc_manager', return_value=TOCManager(root)), patch.object(self.main, 'get_glossary', side_effect=RuntimeError('disabled for smoke')), patch.object(self.main.EMTAppLayout, '_maybe_run_periodic_check_on_startup'), patch('src.config.get_platform_paths', return_value=(root,)*5):
                from src.session import AppSession
                (root / 'config.json').write_text(json.dumps(asdict(cfg)))
                services = AppSession(paths=(root, root, root/'out', root/'cp', root/'logs'), platform_name='linux')
                self.addCleanup(services.close)
                app = self.main.EMTTranslatorApp(services=services)
                app.root = app.build()
                self.assertEqual(set(app.root.sm.screen_names), {'translate', 'toc', 'gallery', 'library', 'models', 'settings'})
                for tab in app.root.sm.screen_names: app.root.switch_tab(tab)
                app.on_start(); self.assertTrue(app.on_pause()); app.on_resume()
                self.main.Clock.schedule_once(lambda dt: app.stop(), 0.35)
                with patch.object(app, 'build', return_value=app.root):
                    app.run()
                self.assertFalse(app.root._ui_alive)

    def test_background_results_do_not_update_closed_ui(self):
        for method in ['_on_fetch_toc_pressed', '_on_translate_toc_titles_pressed', '_on_check_new_chapters_now']:
            with self.subTest(method=method):
                owner = self.make_owner()
                pending = []
                owner._ui_jobs = UIWorkController(
                    lambda cb, delay: pending.append(cb), lambda **kw: Mock(start=kw['target']))
                owner._toc_busy = False; owner._checking_updates = False
                owner.toc_selected_source = 'wct'; owner.toc_selected_arc = 7
                owner.arc_input.text = '7'
                toc = Mock()
                toc.fetch_and_merge_toc = AsyncMock(return_value=[])
                toc.get_cached_entries.return_value = [Mock()]
                toc.translate_missing_titles = AsyncMock(return_value=1)
                result = SimpleNamespace(has_new_wct=True, has_new_syosetu=False)
                with patch.object(self.main, 'get_toc_manager', return_value=toc), \
                        patch.object(self.main, 'check_for_new_chapters', return_value=result), \
                        patch.object(self.main, 'get_background_manager') as background:
                    getattr(self.main.EMTAppLayout, method)(owner, None)
                    self.assertTrue(pending)
                    owner._ui_jobs.close()
                    for callback in pending: callback(0)
                    background.assert_not_called()
                owner.refresh_toc_view_from_cache.assert_not_called()
                owner.refresh_smart_resume_banner.assert_not_called()
                owner.append_log.assert_not_called()

    def test_startup_notification_is_suppressed_after_shutdown(self):
        owner = self.make_owner()
        pending = []
        owner._ui_jobs = UIWorkController(lambda cb, delay: pending.append(cb), lambda **kw: Mock(start=kw['target']))
        result = SimpleNamespace(has_new_wct=True, has_new_syosetu=False, notification_title='fixture', notification_body='fixture', catalog_warnings=())
        with patch.object(self.main, 'load_user_settings', return_value={'update_check_interval_hours': 6}), \
                patch.object(self.main, 'get_update_check_status', return_value={'pending': []}), \
                patch.object(self.main, 'deliver_pending_notifications', return_value=True) as deliver, \
                patch.object(self.main, 'check_for_new_chapters', return_value=result), \
                patch.object(self.main, 'get_background_manager'):
            self.main.EMTAppLayout._maybe_run_periodic_check_on_startup(owner)
            self.assertTrue(pending)
            deliver.assert_called_once()  # Posting while open is independent of queued UI work.
            owner._ui_jobs.close()
            for callback in pending: callback(0)
            deliver.assert_called_once()  # Closing cannot repost through a stale callback.
            owner.refresh_smart_resume_banner.assert_not_called()

    def test_reenable_api_uses_only_saved_configuration_and_reports_failures(self):
        from src.config import Config, APIKeyEntry
        owner = self.make_owner(); owner.is_running = False; owner._toc_busy = False
        cfg = Config(api_keys=[APIKeyEntry('saved-fixture', ['first', 'second'])])
        with patch.object(self.main, 'get_config', return_value=cfg), \
                patch.object(self.main, 'get_platform_paths', return_value=(Path('/tmp'),)*5), \
                patch.object(self.main, 'APIBudget') as budget:
            budget.return_value.reenable.return_value = 2
            self.main.EMTAppLayout._reenable_api_from_ui(owner, None)
            budget.return_value.reenable.assert_called_once_with([('saved-fixture', 'first'), ('saved-fixture', 'second')])
            budget.return_value.reenable.side_effect = OSError('fixture')
            self.main.EMTAppLayout._reenable_api_from_ui(owner, None)
            owner.update_status.assert_called_with('Hata: API engelleri açılamadı; bütçe kaydı korundu.')
            budget.reset_mock()
            owner._toc_busy = True
            self.main.EMTAppLayout._reenable_api_from_ui(owner, None)
            budget.assert_not_called()

    def test_failed_settings_save_keeps_display_and_alarm(self):
        owner = self.make_owner()
        owner.current_rpm = 20; owner.rpm_val_label.text = '20 RPM'
        with patch.object(self.main, 'save_user_rpm', return_value=False):
            self.main.EMTAppLayout._step_rpm(owner, 2)
        self.assertEqual(owner.current_rpm, 20)
        self.assertEqual(owner.rpm_val_label.text, '20 RPM')
        owner.check_interval_hours = 0; owner.btn_interval_cycle.text = 'Kapalı'
        with patch.object(self.main, 'save_user_setting', return_value=False), patch.object(self.main, 'get_background_manager') as background:
            self.main.EMTAppLayout._cycle_update_check_interval(owner, None)
            background.assert_not_called()
        self.assertEqual(owner.check_interval_hours, 0)
        self.assertEqual(owner.btn_interval_cycle.text, 'Kapalı')

    def test_failed_model_edits_keep_active_order_and_input(self):
        owner = self.make_owner(); owner.is_running = False
        owner.user_models = ['first', 'second']; owner.new_model_input.text = 'third'
        owner._persist_models = lambda message, models: self.main.EMTAppLayout._persist_models(owner, message, models)
        with patch.object(self.main, 'save_user_models', return_value=False) as save:
            self.main.EMTAppLayout._move_model(owner, 0, 1)
            save.assert_called_with(['second', 'first'], expected_models=['first', 'second'])
            self.main.EMTAppLayout._delete_model(owner, 0)
            self.main.EMTAppLayout._on_add_model(owner, None)
            self.main.EMTAppLayout._on_reset_default_models(owner, None)
        self.assertEqual(owner.user_models, ['first', 'second'])
        self.assertEqual(owner.new_model_input.text, 'third')

    def test_cancelled_translation_progress_does_not_overwrite_stop_status(self):
        import threading
        owner = self.make_owner(); owner._ui_alive = True
        pending = []
        owner._ui_jobs = UIWorkController(lambda cb, delay: pending.append(cb))
        owner.status_label.text = 'Durdurma istendi'
        owner.progress_detail_label.text = 'old'
        cancel = threading.Event()
        self.main.EMTAppLayout.update_status(owner, 'Çevriliyor', cancel_event=cancel)
        self.main.EMTAppLayout.update_range_progress(owner, 1, 2, 'fixture', cancel_event=cancel)
        self.main.EMTAppLayout.update_chapter_progress(owner, 1, 2, 'fixture', cancel_event=cancel)
        cancel.set()
        for callback in pending: callback(0)
        self.assertEqual(owner.status_label.text, 'Durdurma istendi')
        self.assertEqual(owner.progress_detail_label.text, 'old')

    def test_failed_key_save_is_visible_in_settings_and_keeps_saved_indicator(self):
        owner = self.make_owner()
        owner.api_key_input.text = 'offline-fixture'
        owner.key_indicator_btn.text = 'API: 1 Anahtar Hazır'
        owner.key_indicator_btn.btn_color = (0, 1, 0, 1)
        with patch.object(self.main, 'save_user_api_key', return_value=False):
            self.main.EMTAppLayout._save_api_key_from_ui(owner, None)
        self.assertEqual(owner.key_indicator_btn.text, 'API: 1 Anahtar Hazır')
        self.assertEqual(owner.key_indicator_btn.btn_color, (0, 1, 0, 1))
        self.assertEqual(owner.api_key_input.text, 'offline-fixture')
        message = owner.append_log.call_args.args[0]
        self.assertIn('kaydedilemedi', message)
        self.assertNotIn('offline-fixture', message)
        owner.update_status.assert_called_once_with('Hata: API anahtarı kaydedilemedi.')

    def test_api_key_list_adds_clears_input_and_deletes_single_click(self):
        from src.session import AppSession
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = AppSession(root, platform_name='linux')
            self.addCleanup(session.close)
            layout = self.main.EMTAppLayout(services=session)
            self.addCleanup(layout._ui_jobs.close, 0)
            layout._prefill_api_key()
            self.assertEqual(layout.saved_api_keys, [])
            self.assertEqual(layout.api_key_input.text, '')

            layout.api_key_input.text = 'AIzaFirstKeyFixture1234'
            layout._save_api_key_from_ui(None)
            self.assertEqual(layout.saved_api_keys, ['AIzaFirstKeyFixture1234'])
            self.assertEqual(layout.api_key_input.text, '')
            self.assertEqual(layout.key_indicator_btn.text, 'API hazır (1)')
            self.assertEqual(len(layout.settings_screen.api_keys_list_box.children), 1)

            layout.api_key_input.text = 'AIzaSecondKeyFixture5678'
            layout._save_api_key_from_ui(None)
            self.assertEqual(layout.saved_api_keys, ['AIzaFirstKeyFixture1234', 'AIzaSecondKeyFixture5678'])
            self.assertEqual(layout.api_key_input.text, '')
            self.assertEqual(layout.key_indicator_btn.text, 'API hazır (2)')
            self.assertEqual(len(layout.settings_screen.api_keys_list_box.children), 2)

            # Duplicate key is ignored and clears input
            layout.api_key_input.text = 'AIzaFirstKeyFixture1234'
            layout._save_api_key_from_ui(None)
            self.assertEqual(len(layout.saved_api_keys), 2)
            self.assertEqual(layout.api_key_input.text, '')

            # Single-click delete first key, then last key
            layout._delete_api_key_at(0)
            self.assertEqual(layout.saved_api_keys, ['AIzaSecondKeyFixture5678'])
            self.assertEqual(layout.key_indicator_btn.text, 'API hazır (1)')
            layout._delete_api_key_at(0)
            self.assertEqual(layout.saved_api_keys, [])
            self.assertEqual(layout.key_indicator_btn.text, 'Anahtar ekle')
            self.assertEqual(session.get_config(reload=True).api_keys, [])

    def test_failed_key_save_does_not_start_translation_with_unsaved_key(self):
        owner = self.make_owner()
        owner.is_running = False
        owner.arc_input.text = '7'; owner.range_input.text = '1'
        owner.api_key_input.text = 'offline-fixture'; owner.selected_source = 'wct'
        with patch.object(self.main, 'save_user_api_key', return_value=False), \
                patch.object(self.main, '_ACTIVE_JOB_LOCK') as job_lock, \
                patch.object(self.main.threading, 'Thread') as thread:
            self.main.EMTAppLayout.start_translation(owner, None)
        job_lock.acquire.assert_not_called()
        thread.assert_not_called()
        owner.update_status.assert_called_once_with('Hata: API anahtarı kaydedilemedi; çeviri başlatılmadı.')

    def test_foreground_starts_before_worker_and_start_failures_restore_ui(self):
        for mode in ('success', 'service_error', 'thread_error'):
            with self.subTest(mode=mode):
                owner = self.make_owner()
                owner.is_running = False
                owner.arc_input.text = '7'; owner.range_input.text = '1-1'
                owner.api_key_input.text = 'offline-fixture'; owner.selected_source = 'syosetu'
                owner.user_models = ['fixture-model']; owner._cancel_event = threading.Event()
                owner.services.translation_lock = Mock()
                events = []
                guard, worker = Mock(), Mock()
                def start_service():
                    events.append('service')
                    if mode == 'service_error': raise RuntimeError('fixture')
                def start_worker():
                    events.append('worker')
                    if mode == 'thread_error': raise RuntimeError('fixture')
                guard.start.side_effect = start_service
                worker.start.side_effect = start_worker
                with patch.object(self.main, 'platform', 'android'), \
                        patch.object(self.main, 'save_user_api_key', return_value=True), \
                        patch.object(self.main, 'TranslationForegroundGuard', return_value=guard) as factory, \
                        patch.object(self.main.threading, 'Thread', return_value=worker) as thread:
                    self.main.EMTAppLayout.start_translation(owner, None)
                factory.assert_called_once_with(owner._cancel_event, enabled=True)
                if mode == 'success':
                    self.assertEqual(events, ['service', 'worker'])
                    self.assertTrue(owner.is_running)
                    self.assertIs(thread.call_args.kwargs['args'][-1], guard)
                    guard.close.assert_not_called()
                    owner.services.translation_lock.release.assert_not_called()
                else:
                    self.assertFalse(owner.is_running)
                    self.assertIsNone(owner._worker)
                    self.assertFalse(owner.reset_cp_btn.disabled)
                    self.assertFalse(owner.reset_all_btn.disabled)
                    self.assertFalse(owner.btn_lib_clear_all.disabled)
                    guard.close.assert_called_once()
                    owner.services.translation_lock.release.assert_called_once()
                    if mode == 'service_error': thread.assert_not_called()

    def test_library_labels_failed_stage(self):
        from src.checkpoint import TranslationState
        from src.ui.library import library_entry
        for field, label in (('title_status', 'BAŞLIK'), ('arc_title_status', 'ARC'),
                             ('epub_status', 'EPUB'), ('export_status', 'AKTARIM')):
            with self.subTest(field=field):
                state = TranslationState(chapter_id='test', status='failed')
                setattr(state, field, 'failed')
                row = self.main.LibraryRecycleRow()
                row.refresh_view_attrs(None, 0, library_entry(state, Mock()).data)
                self.assertIn(label + ' HATASI', row.sub_lbl.text)

    def test_narrow_library_card_keeps_long_title_and_identity_inside_their_rows(self):
        from kivy.metrics import dp
        from kivy.uix.boxlayout import BoxLayout
        from kivy.uix.label import Label
        from src.checkpoint import TranslationState
        from src.ui.library import library_entry
        state = TranslationState(chapter_id='arc7_chapter75B', chapter_key='75B', arc_number=7,
            status='completed', translated_chapter_title='Uzun Türkçe bölüm başlığı ' * 8)
        card = self.main.LibraryRecycleRow()
        card.refresh_view_attrs(None, 0, library_entry(state, Mock()).data)
        card.width = dp(336)
        card.do_layout()
        for child in card.walk():
            if isinstance(child, BoxLayout): child.do_layout()
        labels = [child for child in card.walk() if type(child) is Label]
        self.assertTrue(any('75B' in child.text for child in labels))
        self.assertTrue(any(child.text == state.translated_chapter_title for child in labels))
        for label in labels:
            label.texture_update()
            self.assertFalse(label.markup)
            self.assertLessEqual(label.texture_size[1], label.height + 1, label.text)

    def test_legacy_letter_loads_exact_form_and_completion_key(self):
        from src.checkpoint import TranslationState
        state = TranslationState(chapter_id='arc7_chapter75.1', chapter_key='75A', arc_number=7, status='completed')
        owner = self.make_owner()
        owner.toc_selected_source = state.source_type
        self.main.EMTAppLayout._load_state_into_form(owner, state)
        self.assertEqual(owner.range_input.text, '75A')
        with patch.object(self.main, 'get_config', return_value=Mock()), patch.object(self.main, 'CheckpointManager') as manager:
            manager.return_value.list_summaries.return_value = [state]
            done = self.main.EMTAppLayout._get_completed_chapter_ids_fast(owner)
        self.assertEqual(done, {'arc7_chapter75A'})

    def test_toc_completion_and_open_are_source_specific(self):
        from src.checkpoint import TranslationState
        states = [TranslationState(chapter_id='arc7_chapter1', chapter_key='1', arc_number=7, status='completed', source_type='wct'),
                  TranslationState(chapter_id='arc7_chapter2', chapter_key='2', arc_number=7, status='completed', source_type='syosetu')]
        owner = self.make_owner(); owner.toc_selected_source = 'wct'; owner.toc_selected_arc = 7
        with patch.object(self.main, 'get_config', return_value=Mock()), patch.object(self.main, 'CheckpointManager') as manager:
            manager.return_value.list_summaries.return_value = states
            manager.return_value.load_chapter.return_value = states[0]
            done = self.main.EMTAppLayout._get_completed_chapter_ids_fast(owner)
            self.main.EMTAppLayout.on_toc_row_action(owner, '1', True)
            manager.return_value.load_chapter.assert_called_once_with(7, '1', source='wct')
        self.assertEqual(done, {'arc7_chapter1'})
        owner._open_completed_epub.assert_called_once_with(states[0])

    def test_completed_catalog_does_not_fill_empty_range(self):
        owner = self.make_owner(); owner.selected_source = 'wct'; owner.arc_input.text = '7'
        owner.range_input.text = '11'
        progress = SimpleNamespace(active_arc=7, next_chapter_to_translate='', last_completed_chapter='11', last_worked_chapter='11')
        with patch.object(self.main, 'get_resume_target', return_value=progress) as get_progress, patch.object(self.main, 'load_user_settings', return_value={}):
            self.main.EMTAppLayout.refresh_smart_resume_banner(owner)
        get_progress.assert_called_once_with(source='wct')
        self.assertTrue(owner.btn_load_next.disabled)
        self.assertEqual(owner.btn_load_next.text, 'Fihrist Tamamlandı')
        self.main.EMTAppLayout._on_apply_smart_next_chapter(owner, None)
        self.assertEqual(owner.range_input.text, '11')

    def test_partial_catalog_check_is_not_announced_as_up_to_date(self):
        owner = self.make_owner(); owner._checking_updates = False; owner.arc_input.text = '7'
        owner._ui_jobs = UIWorkController(lambda cb, delay: self.main.Clock.schedule_once(cb, delay), lambda **kw: self.main.threading.Thread(**kw))
        result = SimpleNamespace(arc_number=7, local_completed='1', wct_latest='1', syosetu_latest='0',
                                 has_new_wct=False, has_new_syosetu=False, catalog_warnings=('syosetu',))
        scheduled = []
        def thread(target, **kwargs): return Mock(start=target)
        with patch.object(self.main.threading, 'Thread', side_effect=thread), patch.object(self.main.Clock, 'schedule_once', side_effect=lambda cb, *args: scheduled.append(cb)), patch.object(self.main, 'check_for_new_chapters', return_value=result):
            self.main.EMTAppLayout._on_check_new_chapters_now(owner, None)
        for callback in scheduled: callback(0)
        owner.update_status.assert_called_once_with('Kontrol kısmi; kayıtlı fihrist korundu.')

    def test_selected_reset_preserves_the_other_source(self):
        from src.checkpoint import TranslationState
        states = [TranslationState(chapter_id='arc7_chapter1', chapter_key='1', arc_number=7, source_type='wct'),
                  TranslationState(chapter_id='arc7_chapter1~syosetu', chapter_key='1', arc_number=7, source_type='syosetu')]
        owner = self.make_owner(); owner.is_running = False; owner.selected_source = 'wct'
        owner.arc_input.text = '7'; owner.range_input.text = '1'
        with patch.object(self.main, 'get_config', return_value=Mock()), patch.object(self.main, 'CheckpointManager') as manager:
            manager.return_value.list_summaries.return_value = states
            self.main.EMTAppLayout.clear_selected_checkpoints(owner, None)
            manager.return_value.delete.assert_called_once_with('arc7_chapter1')

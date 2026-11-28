"""Translation screen acceptance with synthetic sessions; no provider/phone data."""
import importlib.util
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(importlib.util.find_spec('kivy'), 'Kivy runtime required')
class TranslationScreenTests(unittest.TestCase):
    def settle(self):
        from kivy.clock import Clock
        from kivy.lang import Builder
        for _ in range(5):
            Clock.tick()
            Builder.sync()

    def test_wrapped_status_and_sticky_action_fit_phone_sizes_and_large_type(self):
        from tools.benchmark_ui import synthetic_layout
        from kivy.metrics import dp
        from src.ui.widgets import FlowLabel
        for width, height, scale in ((360, 800, 1), (412, 915, 1), (360, 640, 1.5)):
            with self.subTest(width=width, height=height), tempfile.TemporaryDirectory() as directory:
                with synthetic_layout(Path(directory), width=width, height=height, fontscale=scale) as layout:
                    view = layout.translate_screen
                    message = 'Hata: İ/ı 日本語 [b] Uzun durum mesajı kesilmeden okunmalı. ' * 5
                    layout.update_status(message)
                    self.settle()
                    self.assertEqual(layout.status_label.text, message)
                    self.assertFalse(layout.status_label.markup)
                    self.assertFalse(layout.status_label.shorten)
                    self.assertGreaterEqual(layout.status_label.height, layout.status_label.texture_size[1])
                    self.assertLessEqual(layout.status_label.texture_size[0], layout.status_label.width + 1)
                    start_bottom = layout.start_btn.to_window(*layout.start_btn.pos)[1]
                    view_bottom = view.to_window(*view.pos)[1]
                    self.assertGreaterEqual(start_bottom, view_bottom)
                    self.assertLessEqual(start_bottom + layout.start_btn.height, view_bottom + view.height)
                    self.assertLessEqual(view.viewport.y, view.viewport.top)
                    view.operations_disclosure.expanded = True
                    self.settle()
                    for button in (layout.start_btn, layout.btn_load_next, layout.btn_src_wct,
                                   layout.btn_src_syo, view.btn_arc_minus, view.btn_arc_plus,
                                   layout.reset_cp_btn, layout.reset_all_btn,
                                   view.log_disclosure.toggle, view.operations_disclosure.toggle):
                        self.assertGreaterEqual(button.height, dp(48))
                        self.assertGreaterEqual(button.width, dp(48))
                    for field in (layout.arc_input, layout.range_input):
                        self.assertGreaterEqual(field.height, dp(48))
                    for label in view.walk():
                        if isinstance(label, FlowLabel):
                            self.assertGreaterEqual(label.height, label.texture_size[1])

    def test_details_close_without_touch_presence_or_widget_callback_growth(self):
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            view = layout.translate_screen
            self.settle()
            before = sum(1 for _ in view.walk())
            callbacks = len(layout._ui_jobs._callbacks)
            for _ in range(50):
                for panel in (view.log_disclosure, view.operations_disclosure):
                    self.assertIsNone(panel.content.parent)
                    panel.toggle.dispatch('on_release')
                    self.assertIs(panel.content.parent, panel)
                    panel.toggle.dispatch('on_release')
                    self.assertIsNone(panel.content.parent)
            self.settle()
            self.assertEqual(sum(1 for _ in view.walk()), before)
            self.assertEqual(len(layout._ui_jobs._callbacks), callbacks)
            self.assertFalse(layout.is_running)

    def test_selection_keeps_exact_keys_and_source_without_writes_or_starting_work(self):
        from tools.benchmark_ui import synthetic_layout
        from src.update_checker import LocalProgressInfo
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            with patch.object(layout.services, 'create_pipeline') as pipeline, \
                    patch('socket.create_connection', side_effect=AssertionError('Unexpected network')):
                for source in ('wct', 'syosetu'):
                    for key in ('0', '11.5', '75B'):
                        progress = LocalProgressInfo(active_arc=7, next_chapter_to_translate=key)
                        with patch.object(layout.services, 'get_resume_target', return_value=progress) as read:
                            layout.set_source(source)
                            layout.btn_load_next.dispatch('on_press')
                            read.assert_called_with(source=source)
                        self.assertEqual(layout.arc_input.text, '7')
                        self.assertEqual(layout.range_input.text, key)
                        self.assertIn('WCT' if source == 'wct' else 'Syosetu', layout.resume_info_lbl.text)
                        self.assertFalse(layout.is_running)
                pipeline.assert_not_called()
            self.assertFalse((Path(directory) / '.env').exists())
            self.assertFalse((Path(directory) / 'gemini_api_key.enc').exists())
            self.assertFalse(list((Path(directory) / 'checkpoints').glob('arc*.json')))

    def test_progress_and_logs_burst_keeps_queue_bounded_and_cancellation_wins(self):
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            self.settle()
            cancel = threading.Event()
            def emit():
                for value in range(1000):
                    layout.update_chapter_progress(value, 1000, 'fixture', cancel_event=cancel)
                    layout.update_status('Çevriliyor ' + str(value), cancel_event=cancel)
                    layout.append_log('[Çeviri]: ' + str(value))
            worker = threading.Thread(target=emit)
            worker.start()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertLessEqual(len(layout._ui_jobs._callbacks), 3)
            self.settle()
            self.assertEqual(layout.progress_bar.val, 999)
            self.assertEqual(layout.status_label.text, 'Çevriliyor 999')
            self.assertLessEqual(len(layout.log_label.text.splitlines()), 220)
            self.assertLessEqual(len(layout.mini_log_label.text.splitlines()), 15)
            layout.update_chapter_progress(1000, 1000, 'late', cancel_event=cancel)
            layout.update_status('late', cancel_event=cancel)
            cancel.set()
            layout.update_status('Durdurma istendi')
            self.settle()
            self.assertEqual(layout.progress_bar.val, 999)
            self.assertEqual(layout.status_label.text, 'Durdurma istendi')

    def test_arc_edit_refreshes_resume_context_without_filling_or_starting(self):
        from tools.benchmark_ui import synthetic_layout
        from src.update_checker import LocalProgressInfo
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            self.settle()
            layout.range_input.text = '11.5-75B'
            def progress(*, source):
                return LocalProgressInfo(active_arc=10, next_chapter_to_translate='75B')
            with patch.object(layout.services, 'get_resume_target', side_effect=progress):
                layout.arc_input.text = '8'
                self.settle()
            self.assertIn('Arc 10', layout.resume_info_lbl.text)
            self.assertEqual(layout.range_input.text, '11.5-75B')
            self.assertFalse(layout.is_running)

    def test_double_start_stops_single_worker_and_finishing_restores_controls(self):
        import main
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.api_key_input.text = 'offline-fixture'
            guard, worker = Mock(), Mock()
            with patch.object(layout.services, 'save_user_api_key', return_value=True), \
                    patch.object(main, 'TranslationForegroundGuard', return_value=guard), \
                    patch.object(main.threading, 'Thread', return_value=worker) as factory:
                layout.start_btn.dispatch('on_press')
                layout.start_btn.dispatch('on_press')
                factory.assert_called_once()
                worker.start.assert_called_once()
                self.assertTrue(layout.is_running)
                self.assertTrue(layout._cancel_event.is_set())
                self.assertTrue(layout.start_btn.disabled)
                self.assertTrue(layout.reset_cp_btn.disabled)
                self.assertTrue(layout.reset_all_btn.disabled)
                # The synthetic worker never ran; release its ownership here.
                layout.services.translation_lock.release()
                layout._on_translation_finished(0)
                self.assertFalse(layout.is_running)
                self.assertFalse(layout.start_btn.disabled)
                self.assertTrue(layout.start_btn.text.startswith('Çeviriyi Başlat'))
                self.assertFalse(layout.reset_cp_btn.disabled)
                self.assertFalse(layout.reset_all_btn.disabled)

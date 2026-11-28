"""Worker service without Kivy, Java, HTTP or shared application state."""
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from src.config import Config, APIKeyEntry
from src.exceptions import TranslationCancelledError
from src.translation_controller import TranslationController


class TranslationControllerTests(unittest.TestCase):
    def setUp(self):
        self.config = Config(api_keys=[APIKeyEntry('saved-fixture', ['old-model'], 3, {'new-model': 1})])
        self.config.models = ['old-model']
        self.provider = Mock(return_value=self.config)
        self.pipeline = SimpleNamespace(translate_arc_range=AsyncMock(return_value=1))
        self.factory = Mock(return_value=self.pipeline)
        self.cancel = threading.Event()
        self.status, self.progress, self.range, self.log = [Mock() for _ in range(4)]
        self.release, self.finished = Mock(), Mock()
        self.controller = TranslationController(config_provider=self.provider, pipeline_factory=self.factory,
            cancel_event=self.cancel, status_callback=self.status, progress_callback=self.progress,
            range_callback=self.range, log_callback=self.log, release_job=self.release, on_finished=self.finished)

    def test_snapshot_keeps_key_and_model_limits_and_forwards_exact_chapter_keys(self):
        self.controller.run('saved-fixture', ['new-model'], 'wct', 7, '75A', '75B')
        cfg = self.factory.call_args.kwargs['config']
        self.assertIsNot(cfg, self.config)
        self.assertEqual(cfg.api_keys[0].daily_limit, 3)
        self.assertEqual(cfg.api_keys[0].model_daily_limits, {'new-model': 1})
        self.assertEqual(cfg.api_keys[0].models, ['new-model'])
        self.assertEqual(self.config.api_keys[0].models, ['old-model'])
        args = self.pipeline.translate_arc_range.call_args.kwargs
        self.assertEqual((args['arc_number'], args['start'], args['end'], args['source']), (7, '75A', '75B', 'wct'))
        self.release.assert_called_once(); self.finished.assert_called_once()

    def test_progress_callbacks_carry_the_job_cancellation_event(self):
        self.controller.run('', [], 'syosetu', 7, '0', '11.5')
        self.factory.call_args.kwargs['status_callback']('fixture')
        self.factory.call_args.kwargs['progress_callback'](1, 2, 'fixture')
        self.pipeline.translate_arc_range.call_args.kwargs['range_progress_cb'](1, 3, 'fixture')
        self.status.assert_called_once_with('fixture', cancel_event=self.cancel)
        self.progress.assert_called_once_with(1, 2, 'fixture', cancel_event=self.cancel)
        self.range.assert_called_once_with(1, 3, 'fixture', cancel_event=self.cancel)

    def test_cancel_before_start_does_not_load_config_or_construct_pipeline(self):
        self.cancel.set()
        self.controller.run('', [], 'wct', 7, '1', '1')
        self.provider.assert_not_called(); self.factory.assert_not_called()
        self.status.assert_called_once_with('Çeviri durduruldu; ilerleme kaydedildi.')
        self.release.assert_called_once(); self.finished.assert_called_once()

    def test_cancel_is_reported_separately_from_other_translation_errors(self):
        self.pipeline.translate_arc_range.side_effect = TranslationCancelledError()
        self.controller.run('', [], 'wct', 7, '1', '1')
        self.status.assert_called_once_with('Çeviri durduruldu; ilerleme kaydedildi.')
        self.log.assert_called_once_with('[Bilgi]: Çeviri kontrollü olarak durduruldu.')
        self.release.assert_called_once(); self.finished.assert_called_once()

    def test_loop_creation_failure_still_releases_the_job_and_finishes_ui(self):
        with patch('src.translation_controller.asyncio.new_event_loop', side_effect=OSError('fixture')):
            self.controller.run('', [], 'wct', 7, '1', '1')
        self.status.assert_called_once_with('Hata: fixture')
        self.release.assert_called_once(); self.finished.assert_called_once()

    def test_missing_keys_and_factory_error_both_release_ownership(self):
        for mode in ('missing', 'factory_error'):
            with self.subTest(mode=mode):
                if mode == 'missing': self.config.api_keys = []
                else:
                    self.config.api_keys = [APIKeyEntry('fixture')]
                    self.factory.side_effect = RuntimeError('fixture')
                self.controller.run('', [], 'wct', 7, '1', '1')
                self.release.assert_called_once(); self.finished.assert_called_once()
                self.release.reset_mock(); self.finished.reset_mock()

    def test_foreground_failure_prevents_pipeline_and_always_releases_ownership(self):
        guard = Mock(failure=None)
        guard.__enter__ = Mock(side_effect=RuntimeError('foreground unavailable'))
        self.controller.run('', [], 'wct', 7, '1', '1', guard)
        self.provider.assert_not_called(); self.factory.assert_not_called()
        guard.close.assert_called_once()
        self.release.assert_called_once(); self.finished.assert_called_once()
        self.status.assert_called_once_with('Hata: foreground unavailable')

    def test_foreground_is_closed_on_success_error_and_cancel(self):
        for error in (None, RuntimeError('fixture'), TranslationCancelledError()):
            with self.subTest(error=error):
                guard = Mock(failure=None)
                guard.__enter__ = Mock()
                self.pipeline.translate_arc_range.side_effect = error
                self.controller.run('', [], 'wct', 7, '1', '1', guard)
                guard.__enter__.assert_called_once(); guard.close.assert_called_once()

    def test_native_timeout_is_reported_as_a_service_stop(self):
        guard = Mock(failure='Android arka plan servisinin süre sınırına ulaşıldı.')
        guard.__enter__ = Mock()
        self.pipeline.translate_arc_range.side_effect = TranslationCancelledError()
        self.controller.run('', [], 'wct', 7, '1', '1', guard)
        self.status.assert_called_once_with(guard.failure + ' İlerleme korundu.')

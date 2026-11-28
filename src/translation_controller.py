"""Translation worker orchestration with injected services and UI callbacks."""
import asyncio
from copy import deepcopy

from .config import APIKeyEntry, DEFAULT_GEMINI_MODELS
from .exceptions import TranslationCancelledError


class TranslationController:
    def __init__(self, *, config_provider, pipeline_factory, cancel_event,
                 status_callback, progress_callback, range_callback, log_callback,
                 release_job, on_finished):
        self.config_provider = config_provider
        self.pipeline_factory = pipeline_factory
        self.cancel_event = cancel_event
        self.status_callback = status_callback
        self.progress_callback = progress_callback
        self.range_callback = range_callback
        self.log_callback = log_callback
        self.release_job = release_job
        self.on_finished = on_finished

    def run(self, user_key, active_models, source, arc_num, start_ch, end_ch, background_guard=None):
        loop = None
        try:
            if background_guard is not None:
                background_guard.__enter__()
            if self.cancel_event.is_set():
                raise TranslationCancelledError()
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            cfg = deepcopy(self.config_provider())
            models = list(active_models or cfg.models or DEFAULT_GEMINI_MODELS)
            cfg.models = models
            if user_key:
                # The UI already persisted the keys. Keep configured per-key
                # and per-model limits instead of replacing them with defaults.
                previous = {entry.key: entry for entry in cfg.api_keys}
                cfg.api_keys = [deepcopy(previous[key]) if key in previous else APIKeyEntry(key=key)
                                for key in (k.strip() for k in user_key.split(',')) if key]
            if not cfg.api_keys:
                self.status_callback('Hata: API anahtarı girilmedi!')
                return
            for entry in cfg.api_keys:
                entry.models = list(models)

            def status(text):
                self.status_callback(text, cancel_event=self.cancel_event)

            def progress(current, total, info):
                self.progress_callback(current, total, info, cancel_event=self.cancel_event)

            def range_progress(current, total, info):
                self.range_callback(current, total, info, cancel_event=self.cancel_event)

            pipeline = self.pipeline_factory(config=cfg, status_callback=status,
                                             progress_callback=progress, cancel_event=self.cancel_event)
            loop.run_until_complete(pipeline.translate_arc_range(
                arc_number=arc_num, start=start_ch, end=end_ch, source=source,
                range_progress_cb=range_progress, chapter_progress_cb=progress))
        except TranslationCancelledError:
            failure = getattr(background_guard, 'failure', None)
            self.status_callback((failure + ' İlerleme korundu.') if failure else
                                 'Çeviri durduruldu; ilerleme kaydedildi.')
            self.log_callback('[Bilgi]: Çeviri kontrollü olarak durduruldu.')
        except Exception as exc:
            self.status_callback(f'Hata: {exc}')
            self.log_callback(f'[Kritik Hata]: {exc}')
        finally:
            try:
                try:
                    if background_guard is not None:
                        background_guard.close()
                finally:
                    if loop is not None:
                        loop.close()
            finally:
                try:
                    self.release_job()
                finally:
                    self.on_finished()

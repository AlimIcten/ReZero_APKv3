"""Composition root for one project's settings, repositories and UI listeners.

Pass this object to pipelines/checkers or to EMTAppLayout(services=...).
Separate roots never use process config/glossary/limiter/repository singletons.
"""
import os
from pathlib import Path
import threading
import uuid

from .config_store import ConfigStore
from .logger import EMTLogger, UICallbackRegistry


class AppSession:
    def __init__(self, root=None, *, paths=None, store=None, environment=None,
                 platform_name=None, log=None, background=None, post_json=None):
        if paths is None:
            if store is not None:
                paths = store.paths
            elif root is not None:
                root = Path(root).resolve()
                app = Path(__file__).resolve().parent.parent
                paths = (app, root, root / 'output', root / 'checkpoints', root / 'logs')
            else:
                from .config import get_platform_paths
                paths = get_platform_paths()
        self.paths = tuple(Path(p).resolve() for p in paths)
        self.store = store or ConfigStore(self.paths, environment=environment, platform_name=platform_name)
        if self.store.paths != self.paths:
            raise ValueError('Config store and session paths must match')
        self.rate_limiter = self.store.limiter
        self.translation_lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.callbacks = UICallbackRegistry() if log is None else log.callbacks
        if self.callbacks is None:
            raise ValueError('An injected session logger must have a private callback registry')
        self.logger = log or EMTLogger('emt.session.' + uuid.uuid4().hex, str(self.paths[4]),
                                      callbacks=self.callbacks, isolated=True)
        self._background = background
        self.post_json = post_json
        self._glossaries, self._checkpoints = {}, {}
        self._toc = None
        self._illustrations = None
        self._illustration_cache = None
        self._glossary_sync = None
        self._lock = threading.RLock()
        self._closed = False
        try:
            user_voices_path = self.paths[1] / "user_character_voices.json"
            if user_voices_path.is_file():
                from .character_voices import reload_character_voices
                reload_character_voices(user_voices_path)
        except Exception:
            pass

    @classmethod
    def from_platform(cls):
        from .config import get_platform_paths
        # Compatibility input only: a session never writes the process env.
        environment = {k: v for k, v in os.environ.items()
                       if k == 'GEMINI_API_KEYS' or k.startswith('GEMINI_API_MODELS')}
        return cls(paths=get_platform_paths(), environment=environment)

    def _check_open(self):
        if self._closed:
            raise RuntimeError('Uygulama oturumu kapalı.')

    def get_platform_paths(self):
        return self.paths

    def get_config(self, *, reload=False):
        self._check_open()
        return self.store.get_config(reload=reload)

    def load_user_settings(self):
        self._check_open()
        return self.store.load_user_settings()

    def save_user_setting(self, key, value):
        self._check_open()
        return self.store.save_user_setting(key, value)

    def save_user_settings(self, changes):
        self._check_open()
        return self.store.save_user_settings(changes)

    def save_user_rpm(self, value):
        self._check_open()
        return self.store.save_user_rpm(value)

    def save_user_models(self, models, *, expected_models=None):
        self._check_open()
        return self.store.save_user_models(models, expected_models=expected_models)

    def save_user_api_key(self, key):
        self._check_open()
        return self.store.save_user_api_key(key)

    def clear_user_api_keys(self):
        self._check_open()
        return self.store.clear_user_api_keys()

    def get_glossary(self, path=None):
        from .glossary import Glossary
        self._check_open()
        path = Path(path or self.get_config().glossary.path).resolve()
        with self._lock:
            if path not in self._glossaries:
                self._glossaries[path] = Glossary(str(path), user_dir=self.paths[1], log=self.logger)
            return self._glossaries[path]

    def checkpoint_manager(self, directory=None):
        from .checkpoint import CheckpointManager
        self._check_open()
        directory = Path(directory or self.get_config().output.checkpoint_dir).resolve()
        with self._lock:
            if directory not in self._checkpoints:
                self._checkpoints[directory] = CheckpointManager(str(directory), log=self.logger)
            return self._checkpoints[directory]

    def get_read_status_store(self):
        from .read_status import ReadStatusStore
        self._check_open()
        with self._lock:
            if getattr(self, '_read_status', None) is None:
                self._read_status = ReadStatusStore(self.paths[1])
            return self._read_status

    def get_app_update_manager(self):
        from .app_update import AppUpdateManager
        self._check_open()
        with self._lock:
            if getattr(self, '_app_update', None) is None:
                self._app_update = AppUpdateManager(self.paths[1])
            return self._app_update

    def get_glossary_sync_manager(self):
        from .glossary_sync import GlossarySyncManager
        self._check_open()
        with self._lock:
            if getattr(self, '_glossary_sync', None) is None:
                self._glossary_sync = GlossarySyncManager(self)
            return self._glossary_sync

    def get_api_key_usage_summary(self, api_key: str) -> dict:
        """Kalıcı APIBudget kaydından anahtar bazlı günlük kullanım özetini (0 ağ çağrısı) okur."""
        self._check_open()
        try:
            from .api_budget import APIBudget
            budget = APIBudget(self.paths[1])
            return budget.stats([api_key])
        except Exception:
            return {"requests": 0, "tokens": 0, "unknown": 0, "failed": 0}

    def get_toc_manager(self):
        from .toc_manager import TOCManager
        self._check_open()
        with self._lock:
            if self._toc is None:
                self._toc = TOCManager(self.paths[1], services=self, log=self.logger)
            return self._toc

    def get_illustration_repository(self):
        from .wiki_illustrations import IllustrationRepository
        self._check_open()
        with self._lock:
            if self._illustrations is None:
                self._illustrations = IllustrationRepository(self.paths[1], log=self.logger)
            return self._illustrations

    def get_illustration_cache(self):
        from .illustration_cache import IllustrationCache
        self._check_open()
        with self._lock:
            if self._illustration_cache is None:
                self._illustration_cache = IllustrationCache(self.paths[1] / 'illustrations_cache')
            return self._illustration_cache

    def arc_manager(self):
        from .pipeline import ArcManager
        self._check_open()
        # ArcManager has a job-local cache, unlike the revision-aware TOC.
        # Keep that lifetime so a later job reloads another writer's titles.
        return ArcManager(self.paths[1], log=self.logger)

    def get_background_manager(self):
        from .android_notify import AndroidBackgroundManager
        self._check_open()
        with self._lock:
            if self._background is None:
                self._background = AndroidBackgroundManager(log=self.logger)
            return self._background

    def create_translator(self, config=None):
        from .translator import create_translator
        self._check_open()
        return create_translator(config or self.get_config(), services=self)

    def create_pipeline(self, **kwargs):
        from .pipeline import TranslationPipeline
        self._check_open()
        kwargs['cancel_event'] = self.cancellation(kwargs.get('cancel_event'))
        return TranslationPipeline(services=self, **kwargs)

    def cancellation(self, job=None):
        from .cancellation import combine_cancellation
        return combine_cancellation(self.cancel_event, job)

    def get_local_progress(self, config=None, **kwargs):
        from .update_checker import get_local_progress
        self._check_open()
        return get_local_progress(config or self.get_config(), services=self, **kwargs)

    def get_resume_target(self, *, source):
        from .resume import get_resume_target
        self._check_open()
        return get_resume_target(self.get_config(), source=source, services=self)

    def check_for_new_chapters(self, **kwargs):
        from .update_checker import check_for_new_chapters
        self._check_open()
        return check_for_new_chapters(services=self, **kwargs)

    def deliver_pending_notifications(self):
        from .update_checker import deliver_pending_notifications
        self._check_open()
        return deliver_pending_notifications(services=self)

    def get_update_check_status(self):
        from .update_checker import get_update_check_status
        self._check_open()
        return get_update_check_status(services=self)

    def build_epub_from_state(self, *args, **kwargs):
        from .epub_builder import build_epub_from_state
        return build_epub_from_state(*args, log=self.logger, **kwargs)

    def export_epub(self, path):
        from .pipeline import _export_epub_to_android
        return _export_epub_to_android(path, log=self.logger)

    def setup_logger(self, log_dir):
        self._check_open()
        self.logger.reconfigure(log_dir)

    def register_ui_callback(self, callback):
        self._check_open()
        self.callbacks.register(callback)

    def unregister_ui_callback(self, callback):
        self.callbacks.unregister(callback)

    def get_logger(self):
        return self.logger

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self.cancel_event.set()
            self.callbacks.close()
            try:
                if self._background is not None:
                    self._background.release_locks()
            finally:
                try:
                    from . import http_pool
                    http_pool.close_all()
                except Exception:
                    pass
                self.logger.close()
                self._glossaries.clear()
                self._checkpoints.clear()
                self._toc = None
                self._illustrations = None
                self._illustration_cache = None
                self._read_status = None
                self._app_update = None
                self._glossary_sync = None

    def __enter__(self):
        self._check_open()
        return self

    def __exit__(self, *exc):
        self.close()

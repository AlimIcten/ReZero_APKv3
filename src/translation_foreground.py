"""Tie a native foreground service to one UI translation worker, without keys."""
import threading
import time
import uuid

from .exceptions import TranslationCancelledError


class TranslationForegroundGuard:
    def __init__(self, cancel_event, *, enabled=False, timeout=10.0):
        self.cancel_event = cancel_event
        self.enabled = enabled
        self.timeout = timeout
        self.token = uuid.uuid4().hex
        self._service = self._context = None
        self._closed = threading.Event()
        self._watcher = None
        self.failure = None

    def start(self):
        """Called from the visible UI before starting the Python worker."""
        if not self.enabled:
            return
        from jnius import autoclass
        activity = autoclass('org.kivy.android.PythonActivity').mActivity
        if activity is None:
            raise RuntimeError('Çeviri servisi için etkin Android ekranı bulunamadı.')
        service = autoclass('org.emt.background.TranslationForegroundService')
        context = activity.getApplicationContext()
        service.begin(context, self.token)
        self._service, self._context = service, context

    def __enter__(self):
        if not self.enabled:
            return self
        if self._service is None:
            raise RuntimeError('Arka plan çeviri servisi başlatılmadı.')
        deadline = time.monotonic() + self.timeout
        while True:
            if self.cancel_event.is_set():
                raise TranslationCancelledError()
            state = str(self._service.getState(self.token))
            if state == 'running':
                break
            if state != 'starting' or time.monotonic() >= deadline:
                raise RuntimeError('Arka plan çeviri servisi hazır olmadı; çeviri başlatılmadı.')
            self.cancel_event.wait(.05)
        self._watcher = threading.Thread(target=self._watch, name='emt-foreground', daemon=True)
        self._watcher.start()
        return self

    def _watch(self):
        while not self._closed.wait(.25):
            try:
                state = str(self._service.getState(self.token))
            except Exception:
                state = 'failed'
            if state != 'running':
                self.failure = ('Android arka plan servisinin süre sınırına ulaşıldı.'
                                if state == 'timeout' else 'Android arka plan çeviri servisi durdu.')
                self.cancel_event.set()
                return

    def close(self):
        if self._closed.is_set():
            return
        self._closed.set()
        if self._watcher is not None:
            self._watcher.join(timeout=1)
        if self._service is not None:
            try:
                self._service.finish(self._context, self.token)
            except Exception:
                pass

    def __exit__(self, *exc):
        self.close()

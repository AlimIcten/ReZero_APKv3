"""Serialize settings publication, with durable rollback before readers resume.

The journal contains previous file bytes (desktop .env may contain secrets).
It is private mode 0600, never logged, and removed after commit/recovery.
API budgets use the same outer lock, so rollback cannot erase concurrent usage.
"""
import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import threading
import time

from .exceptions import ConfigValidationError, TranslationCancelledError

_process_lock = threading.RLock()
_owned = threading.local()
_JOURNAL = '.settings-transaction.json'
_FILES = {'.env', 'gemini_api_key.enc', 'user_models.json',
          'user_settings.json', '.api-budget.json'}
_ENV = ('GEMINI_API_KEYS', 'GEMINI_API_MODELS')


def _sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_bytes(target, content):
    fd, temporary = tempfile.mkstemp(prefix=f'.{target.name}.', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _write_journal(directory, journal):
    _write_bytes(directory / _JOURNAL, json.dumps(journal, allow_nan=False).encode('utf-8'))
    _sync_directory(directory)


def _recover(directory):
    target = directory / _JOURNAL
    if not target.exists():
        return
    try:
        journal = json.loads(target.read_bytes())
        if (not isinstance(journal, dict) or journal.get('version') != 1
                or journal.get('status') not in ('prepared', 'committed')
                or not isinstance(journal.get('before'), dict)
                or not journal['before'] or not set(journal['before']) <= _FILES):
            raise ValueError()
        # Validate *all* entries before changing any file.
        before = {name: None if value is None else base64.b64decode(value, validate=True)
                  for name, value in journal['before'].items()}
        if journal['status'] == 'prepared':
            for name, content in before.items():
                path = directory / name
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    _write_bytes(path, content)
            _sync_directory(directory)
        target.unlink()
        _sync_directory(directory)
    except Exception:
        raise ConfigValidationError(
            'Yarım kalan ayar kaydı kurtarılamadı; mevcut dosyalar korunarak işlemler durduruldu.'
        ) from None


@contextmanager
def configuration_guard(directory, cancel_event=None):
    """Reentrant thread/process guard; never wait for API/network while held."""
    from .config import _settings_write_lock, SETTINGS_LOCK_TIMEOUT
    directory = Path(directory).resolve()
    identity = str(directory)
    deadline = time.monotonic() + SETTINGS_LOCK_TIMEOUT
    while not _process_lock.acquire(timeout=0.05):
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError()
        if time.monotonic() >= deadline:
            raise ConfigValidationError('Ayarlar başka bir işlem tarafından kullanılıyor.')
    try:
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError()
        owned = getattr(_owned, 'directories', set())
        if identity in owned:
            yield
            return
        with _settings_write_lock(directory / 'configuration', cancel_event):
            _owned.directories = owned | {identity}
            try:
                _recover(directory)
                yield
            finally:
                _owned.directories = owned
    finally:
        _process_lock.release()


class SettingsTransaction:
    """Use only inside configuration_guard; calls may read config recursively."""
    def __init__(self, directory, files, *, participant=None):
        self.directory = Path(directory)
        if not files or not set(files) <= _FILES:
            raise ValueError('Unsupported settings target')
        self.files = tuple(files)
        self.participant = participant

    def __enter__(self):
        from . import config, rate_limiter
        if (self.directory / _JOURNAL).exists():
            raise ConfigValidationError('İç içe ayar kaydı başlatılamaz.')
        if self.participant is not None:
            self.memory = self.participant.snapshot()
        else:
            self.memory = (config._config, config._config_root, config._config_signature)
            self.environment = {key: os.environ.get(key) for key in _ENV}
            with rate_limiter._singleton_lock:
                self.limiter = rate_limiter._rate_limiter
                if self.limiter is not None:
                    with self.limiter._lock:
                        self.policy = (self.limiter.rpm, self.limiter.min_delay, self.limiter._base_delay)
        before = {}
        for name in self.files:
            path = self.directory / name
            before[name] = base64.b64encode(path.read_bytes()).decode('ascii') if path.exists() else None
        self.journal = {'version': 1, 'status': 'prepared', 'before': before}
        _write_journal(self.directory, self.journal)
        return self

    def _restore_memory(self):
        if self.participant is not None:
            self.participant.restore(self.memory)
            return
        from . import config, rate_limiter
        config._config, config._config_root, config._config_signature = self.memory
        for key, value in self.environment.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        with rate_limiter._singleton_lock:
            rate_limiter._rate_limiter = self.limiter
            if self.limiter is not None:
                with self.limiter._lock:
                    self.limiter.rpm, self.limiter.min_delay, self.limiter._base_delay = self.policy

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is None:
            try:
                # Publish every file before the durable commit marker.
                _sync_directory(self.directory)
                self.journal['status'] = 'committed'
                _write_journal(self.directory, self.journal)
            except BaseException:
                # A failed write may have renamed the marker before fsync.
                # Inspect the file so rollback never mistakes it for prepared.
                try:
                    on_disk = json.loads((self.directory / _JOURNAL).read_bytes())
                    committed = on_disk.get('status') == 'committed'
                except Exception:
                    committed = False
                if not committed:
                    self._restore_memory()
                    _recover(self.directory)
                    raise
                # fsync failure after rename is not a durable commit: restore
                # prepared marker before rolling back, or leave reads blocked.
                self.journal['status'] = 'prepared'
                try:
                    _write_journal(self.directory, self.journal)
                    _recover(self.directory)
                finally:
                    self._restore_memory()
                raise
            # Cleanup can be retried by the next guarded reader; commit stands.
            try:
                _recover(self.directory)
            except ConfigValidationError:
                pass
        else:
            try:
                _recover(self.directory)
            finally:
                self._restore_memory()

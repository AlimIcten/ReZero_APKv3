"""Per-session configuration, with no process environment or singleton mutation."""
from copy import deepcopy
import json
from pathlib import Path

from . import config
from .config_schema import integer_value, model_list, normalize_settings
from .exceptions import ConfigValidationError
from .rate_limiter import RateLimiter, configure_rate_limiter
from .settings_coordinator import SettingsTransaction, configuration_guard, _write_bytes


class ConfigStore:
    def __init__(self, paths, *, environment=None, platform_name=None, limiter=None):
        self.paths = tuple(Path(p).resolve() for p in paths)
        self.directory = self.paths[1]
        self.platform = config.platform if platform_name is None else platform_name
        self.limiter = RateLimiter() if limiter is None else limiter
        self._initial_environment = dict(environment or {})
        self.environment = dict(self._initial_environment)
        self._cached = None
        self._revision = None

    def _signature(self):
        result = []
        for name in ('config.json', 'user_settings.json', 'user_models.json', '.env', 'gemini_api_key.enc'):
            try:
                stat = (self.directory / name).stat()
                result.append((name, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino))
            except FileNotFoundError:
                result.append((name, None))
        return tuple(result)

    def snapshot(self):
        with self.limiter._lock:
            policy = self.limiter.rpm, self.limiter.min_delay, self.limiter._base_delay
        return self._cached, self._revision, dict(self.environment), policy

    def restore(self, snapshot):
        self._cached, self._revision, self.environment, policy = snapshot
        with self.limiter._lock:
            self.limiter.rpm, self.limiter.min_delay, self.limiter._base_delay = policy

    def load_user_settings(self):
        with configuration_guard(self.directory):
            path = self.directory / config.USER_SETTINGS_FILENAME
            try:
                return normalize_settings(json.loads(path.read_text(encoding='utf-8'))) if path.exists() else {}
            except (OSError, ValueError, UnicodeError):
                raise ConfigValidationError('user_settings: kayıt okunamadı veya geçersiz.') from None

    def get_config(self, *, reload=False):
        with configuration_guard(self.directory):
            revision = self._signature()
            if self._cached is None or reload or self._revision != revision:
                environment = dict(self._initial_environment)
                manager = config.ConfigManager(str(self.directory / 'config.json'), paths=self.paths,
                    environment=environment, settings_loader=self.load_user_settings, platform_name=self.platform)
                candidate = manager.load()
                rate = candidate.rate_limit
                if (self.limiter.rpm, self.limiter._base_delay) != (rate.rpm, rate.delay_between_requests):
                    self.limiter.configure(rate.rpm, rate.delay_between_requests)
                self._cached, self.environment, self._revision = candidate, environment, self._signature()
            return deepcopy(self._cached)

    def _save_settings(self, changes, *, synchronize_rate=False):
        target = self.directory / config.USER_SETTINGS_FILENAME
        files = [config.USER_SETTINGS_FILENAME] + (['.api-budget.json'] if synchronize_rate else [])
        with configuration_guard(self.directory), config._settings_write_lock(target):
            current = self.load_user_settings()
            current.update(changes)
            with SettingsTransaction(self.directory, files, participant=self):
                config._atomic_write_json(target, normalize_settings(current))
                if synchronize_rate:
                    cfg = self.get_config(reload=True)
                    configure_rate_limiter(cfg, limiter=self.limiter, directory=self.directory)

    def save_user_setting(self, key, value):
        try:
            if not isinstance(key, str) or not key:
                return False
            self._save_settings({key: value})
            return True
        except Exception:
            return False

    def save_user_settings(self, changes):
        """Atomically persist multiple user settings together."""
        try:
            if not isinstance(changes, dict) or not changes:
                return False
            if not all(isinstance(k, str) and k for k in changes):
                return False
            self._save_settings(dict(changes))
            return True
        except Exception:
            return False

    def save_user_rpm(self, rpm):
        try:
            rpm = max(1, min(120, integer_value(rpm, 'rpm', minimum=None)))
            delay = round(max(0.5, min(15.0, 60.0 / rpm * .4)), 2)
            self._save_settings({'rpm': rpm, 'delay_between_requests': delay}, synchronize_rate=True)
            return True
        except Exception:
            return False

    def save_user_models(self, models, *, expected_models=None):
        try:
            models = model_list(models, 'user_models')
            with configuration_guard(self.directory):
                config._load_saved_user_models(self.directory)
                if expected_models is not None and self.get_config().models != expected_models:
                    return False
                with SettingsTransaction(self.directory, [config.USER_MODELS_FILENAME], participant=self):
                    config._atomic_write_json(self.directory / config.USER_MODELS_FILENAME, models)
                    self.get_config(reload=True)
            return True
        except Exception:
            return False

    def save_user_api_key(self, key):
        try:
            if not isinstance(key, str) or any(c in key for c in ('\n', '\r', '\x00')):
                return False
            clean = ','.join(k.strip() for k in key.split(',') if k.strip())
            if not clean:
                return False
            name = 'gemini_api_key.enc' if self.platform == 'android' else '.env'
            with configuration_guard(self.directory), SettingsTransaction(self.directory, [name], participant=self):
                if self.platform == 'android':
                    if not config.save_android_secret(self.directory, clean):
                        raise ConfigValidationError('API anahtarı kaydedilemedi.')
                else:
                    path = self.directory / name
                    lines = path.read_text(encoding='utf-8').splitlines() if path.exists() else []
                    lines = [line for line in lines if line.partition('=')[0].strip() != 'GEMINI_API_KEYS']
                    lines.append('GEMINI_API_KEYS=' + clean)
                    _write_bytes(path, ('\n'.join(lines) + '\n').encode('utf-8'))
                if [entry.key for entry in self.get_config(reload=True).api_keys] != clean.split(','):
                    raise ConfigValidationError('Kaydedilen API anahtarı doğrulanamadı.')
            return True
        except Exception:
            return False

    def clear_user_api_keys(self):
        """Remove all stored user API keys safely inside a settings transaction."""
        try:
            name = 'gemini_api_key.enc' if self.platform == 'android' else '.env'
            with configuration_guard(self.directory), SettingsTransaction(self.directory, [name], participant=self):
                path = self.directory / name
                if self.platform == 'android':
                    from .secret_store import _secret_lock
                    with _secret_lock(self.directory):
                        if path.exists():
                            path.unlink()
                else:
                    if path.exists():
                        lines = path.read_text(encoding='utf-8').splitlines()
                        lines = [line for line in lines if line.partition('=')[0].strip() != 'GEMINI_API_KEYS']
                        _write_bytes(path, ('\n'.join(lines) + ('\n' if lines else '')).encode('utf-8'))
                    if isinstance(self._initial_environment, dict):
                        self._initial_environment.pop('GEMINI_API_KEYS', None)
                self.get_config(reload=True)
            return True
        except Exception:
            return False

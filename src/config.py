"""
EMT Translator - Konfigürasyon Yöneticisi
Masaüstü ve Android platformlarına uyumlu dinamik yol yönetimi.
Harici python-dotenv bağımlılığı olmadan saf Python ile .env okur ve yazar.
API anahtarlarının, model öncelik listesinin ve RPM hız ayarlarının kalıcı saklanmasını destekler.
"""

import errno
import json
import os
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import fcntl
except ImportError:
    fcntl = None

try:
    from kivy.utils import platform
except ImportError:
    platform = "android" if (
        "ANDROID_ARGUMENT" in os.environ
        or "ANDROID_ROOT" in os.environ
        or "ANDROID_DATA" in os.environ
    ) else "linux"

from .exceptions import ConfigNotFoundError, ConfigValidationError, TranslationCancelledError
from .config_schema import integer_value, model_list, normalize_config, normalize_settings
from .settings_coordinator import configuration_guard, SettingsTransaction
from .secret_store import load_android_secret, save_android_secret

DEFAULT_GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
]

USER_MODELS_FILENAME = "user_models.json"
USER_SETTINGS_FILENAME = "user_settings.json"
SETTINGS_LOCK_TIMEOUT = 5.0


def _load_env_file(env_path: Path, environment=None):
    """Saf Python .env okuyucu."""
    if not env_path or not env_path.exists():
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip("'\"")
                if key:
                    (os.environ if environment is None else environment)[key] = val
    except Exception:
        pass


def get_platform_paths() -> Tuple[Path, Path, Path, Path, Path]:
    """
    (app_dir, internal_dir, epub_dir, checkpoint_dir, log_dir) yollarını döner.
    """
    app_dir = Path(__file__).resolve().parent.parent

    if platform == "android":
        try:
            from jnius import autoclass
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            context = PythonActivity.mActivity
            if context is None:
                context = autoclass("org.kivy.android.PythonService").mService

            from .android_storage import prepare_android_storage
            private_dir = Path(context.getFilesDir().getAbsolutePath())
            ext_files = context.getExternalFilesDir(None)
            legacy_dir = Path(ext_files.getAbsolutePath()) if ext_files else None
            base_dir = prepare_android_storage(private_dir, legacy_dir)

            epub_dir = base_dir / "output"
            cp_dir = base_dir / "checkpoints"
            log_dir = base_dir / "logs"

            return app_dir, base_dir, epub_dir, cp_dir, log_dir
        except ConfigValidationError:
            raise
        except Exception:
            raise ConfigValidationError(
                "Android uygulama depolama yolu alınamadı."
            ) from None

    cwd = Path.cwd()
    return app_dir, cwd, cwd / "output", cwd / "checkpoints", cwd / "logs"


def _atomic_write_json(target: Path, data: Any):
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError as exc:
                if exc.errno not in (errno.EINVAL, errno.EROFS, errno.EBADF):
                    raise
        os.replace(temp_name, target)
        try:
            dir_fd = os.open(target.parent, os.O_RDONLY)
        except OSError:
            dir_fd = None
        if dir_fd is not None:
            try:
                os.fsync(dir_fd)
            except OSError as exc:
                if exc.errno not in (errno.EINVAL, errno.EROFS, errno.EBADF):
                    raise
            finally:
                os.close(dir_fd)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def load_user_settings() -> Dict[str, Any]:
    """Read preferences only after any interrupted publication is resolved."""
    _, internal_dir, _, _, _ = get_platform_paths()
    with configuration_guard(internal_dir):
        target = internal_dir / USER_SETTINGS_FILENAME
        if target.exists():
            try:
                data = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError, UnicodeError):
                pass
        return {}


@contextmanager
def _settings_write_lock(target: Path, cancel_event=None):
    """Ayar read-modify-write işlemini süreçler ve thread'ler arasında sırala."""
    if fcntl is None:
        raise ConfigValidationError('Güvenli ayar dosyası kilidi bu platformda desteklenmiyor')
    target.parent.mkdir(parents=True, exist_ok=True)
    # Bu dosya silinmez; bekleyen yazarlar aynı inode üzerinde kalmalıdır.
    with target.with_name(f'.{target.name}.lock').open('a+b') as lock:
        deadline = time.monotonic() + SETTINGS_LOCK_TIMEOUT
        while True:
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ConfigValidationError('Ayar dosyası başka bir işlem tarafından kullanılıyor') from None
                time.sleep(0.05)
        try:
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _update_user_settings(changes: Dict[str, Any], *, synchronize_rate=False):
    _, internal_dir, _, _, _ = get_platform_paths()
    target = internal_dir / USER_SETTINGS_FILENAME
    files = [USER_SETTINGS_FILENAME]
    if synchronize_rate:
        files.append('.api-budget.json')
    with configuration_guard(internal_dir), _settings_write_lock(target):
        current = json.loads(target.read_text(encoding='utf-8')) if target.exists() else {}
        current = normalize_settings(current)
        current.update(changes)
        current = normalize_settings(current)
        with SettingsTransaction(internal_dir, files):
            _atomic_write_json(target, current)
            if synchronize_rate:
                from .rate_limiter import configure_rate_limiter
                configure_rate_limiter(get_config(reload=True))


def save_user_setting(key: str, value: Any) -> bool:
    """Tek bir kullanıcı ayarını user_settings.json içine kaydeder."""
    try:
        if not isinstance(key, str) or not key:
            return False
        _update_user_settings({key: value})
        return True
    except Exception:
        return False


def save_user_rpm(rpm: int) -> bool:
    """Kullanıcının seçtiği RPM hız sınırını kaydeder ve aktif RateLimiter'ı günceller."""
    try:
        clean_rpm = max(1, min(120, integer_value(rpm, 'rpm', minimum=None)))
        delay = round(max(0.5, min(15.0, 60.0 / clean_rpm * 0.4)), 2)
        _update_user_settings({'rpm': clean_rpm, 'delay_between_requests': delay}, synchronize_rate=True)
        return True
    except Exception:
        return False


def _load_saved_user_models(internal_dir: Path) -> Optional[List[str]]:
    target = internal_dir / USER_MODELS_FILENAME
    if not target.exists():
        return None
    try:
        return model_list(json.loads(target.read_text(encoding="utf-8")), 'user_models')
    except Exception:
        raise ConfigValidationError('user_models: kayıtlı model listesi okunamadı veya geçersiz.') from None


def save_user_models(models: List[str], *, expected_models=None) -> bool:
    """Publish a full model order; UI callers may reject a stale edit."""
    try:
        cleaned = model_list(models, 'user_models')
        _, internal_dir, _, _, _ = get_platform_paths()
        with configuration_guard(internal_dir):
            _load_saved_user_models(internal_dir)
            if expected_models is not None and get_config(reload=True).models != expected_models:
                return False
            with SettingsTransaction(internal_dir, [USER_MODELS_FILENAME]):
                _atomic_write_json(internal_dir / USER_MODELS_FILENAME, cleaned)
                os.environ["GEMINI_API_MODELS"] = ",".join(cleaned)
                get_config(reload=True)
        return True
    except Exception:
        return False


def save_user_api_key(key: str) -> bool:
    """Publish disk, environment and cached config under one recoverable lock."""
    try:
        if not isinstance(key, str) or any(c in key for c in ('\r', '\n', '\x00')):
            return False
        clean_key = ",".join(k.strip() for k in key.split(",") if k.strip())
        if not clean_key:
            return False
        _, internal_dir, _, _, _ = get_platform_paths()
        target = 'gemini_api_key.enc' if platform == 'android' else '.env'
        with configuration_guard(internal_dir), SettingsTransaction(internal_dir, [target]):
            if platform == "android":
                if not save_android_secret(internal_dir, clean_key):
                    raise ConfigValidationError('API anahtarı kaydedilemedi.')
            else:
                env_path = internal_dir / '.env'
                lines = env_path.read_text(encoding='utf-8').splitlines() if env_path.exists() else []
                # Keep unrelated environment entries; replace every old key entry.
                lines = [line for line in lines if line.partition('=')[0].strip() != 'GEMINI_API_KEYS']
                lines.append(f'GEMINI_API_KEYS={clean_key}')
                from .settings_coordinator import _write_bytes
                _write_bytes(env_path, ('\n'.join(lines) + '\n').encode('utf-8'))
            os.environ["GEMINI_API_KEYS"] = clean_key
            candidate = get_config(reload=True)
            if [entry.key for entry in candidate.api_keys] != clean_key.split(','):
                raise ConfigValidationError('Kaydedilen API anahtarı doğrulanamadı.')
        return True
    except Exception:
        return False


@dataclass
class APIKeyEntry:
    key: str
    models: List[str] = field(default_factory=lambda: list(DEFAULT_GEMINI_MODELS))
    daily_limit: int = 2000
    model_daily_limits: Dict[str, int] = field(default_factory=dict)


@dataclass
class SourceConfig:
    default_source: str = "wct"
    auto_fallback: bool = True
    wct_base_url: str = "https://witchculttranslation.com"


@dataclass
class RateLimitConfig:
    rpm: int = 12
    delay_between_requests: float = 2.0


@dataclass
class ScrapingConfig:
    base_url: str = "https://ncode.syosetu.com/n2267be/"
    delay_between_pages: float = 2.0
    user_agent: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    max_retries: int = 3


@dataclass
class OutputConfig:
    epub_dir: str = "output"
    checkpoint_dir: str = "checkpoints"
    log_dir: str = "logs"


@dataclass
class GlossaryConfig:
    enabled: bool = True
    path: str = "glossary.json"
    preserve_honorifics: bool = True


@dataclass
class Config:
    api_keys: List[APIKeyEntry] = field(default_factory=list)
    models: List[str] = field(default_factory=lambda: list(DEFAULT_GEMINI_MODELS))
    source: SourceConfig = field(default_factory=SourceConfig)
    rate_limit: RateLimitConfig = field(default_factory=RateLimitConfig)
    scraping: ScrapingConfig = field(default_factory=ScrapingConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    glossary: GlossaryConfig = field(default_factory=GlossaryConfig)
    config_path: str = "config.json"


class ConfigManager:
    """Ayarları platforma göre yükleyen yönetici."""

    def __init__(self, config_path: Optional[str] = None, *, paths=None,
                 environment=None, settings_loader=None, platform_name=None):
        (
            self.app_dir,
            self.internal_dir,
            self.default_epub,
            self.default_cp,
            self.default_logs
        ) = paths if paths is not None else get_platform_paths()
        self.environment = os.environ if environment is None else environment
        self.isolated_environment = environment is not None
        self.settings_loader = settings_loader or load_user_settings
        self.platform = platform if platform_name is None else platform_name

        if config_path:
            self.config_path = Path(config_path)
        else:
            candidates = [
                self.internal_dir / "config.json",
                self.app_dir / "config.json",
                Path.cwd() / "config.json",
            ]
            self.config_path = next((p for p in candidates if p.exists()), candidates[0])

        self._load_env()

    def _load_env(self):
        saved_models = _load_saved_user_models(self.internal_dir)
        if saved_models:
            self.environment["GEMINI_API_MODELS"] = ",".join(saved_models)

        if self.platform == "android":
            secret = load_android_secret(self.internal_dir)
            if secret:
                self.environment["GEMINI_API_KEYS"] = secret
            return

        env_paths = [
            self.internal_dir / ".env",
            self.app_dir / ".env",
            self.config_path.parent / ".env",
            Path.cwd() / ".env",
        ]
        if self.isolated_environment:
            env_paths = [self.internal_dir / ".env"]
        for path in env_paths:
            if path.exists():
                if self.isolated_environment:
                    _load_env_file(path, self.environment)
                else:
                    _load_env_file(path)
                break

        if saved_models:
            self.environment["GEMINI_API_MODELS"] = ",".join(saved_models)

    def load(self) -> Config:
        data = {}

        if self.config_path.exists():
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:
                raise ConfigValidationError(f"Geçersiz JSON formatı ({self.config_path}): {e}")

        data = normalize_config(data)
        config = Config(config_path=str(self.config_path))

        # 1. Modeller ve API Anahtarları
        saved_user_models = _load_saved_user_models(self.internal_dir)
        env_keys = self.environment.get("GEMINI_API_KEYS", "")
        env_models = self.environment.get("GEMINI_API_MODELS", "")

        raw_models = (
            data.get("models")
            or data.get("api_models")
            or list(DEFAULT_GEMINI_MODELS)
        )

        if saved_user_models:
            default_models = list(saved_user_models)
        elif env_models:
            default_models = [m.strip() for m in env_models.split(",") if m.strip()]
        else:
            default_models = list(raw_models)

        config.models = list(default_models)
        budgets = data.get("api_budgets", {})
        daily_limit = budgets.get("daily_limit", 2000)
        model_limits = budgets.get("model_daily_limits", {})
        key_limits = budgets.get("key_daily_limits", {})

        if env_keys:
            keys = [k.strip() for k in env_keys.split(",") if k.strip()]
            config.api_keys = []
            for i, key in enumerate(keys):
                per_key_models = self.environment.get(f"GEMINI_API_MODELS_{i+1}")
                models = (
                    [m.strip() for m in per_key_models.split(",") if m.strip()]
                    if (per_key_models and not saved_user_models)
                    else default_models.copy()
                )
                config.api_keys.append(APIKeyEntry(key=key, models=models,
                    daily_limit=key_limits.get(str(i + 1), daily_limit),
                    model_daily_limits=dict(model_limits)))
        elif "api_keys" in data:
            config.api_keys = [
                APIKeyEntry(
                    key=ak.get("key", ""),
                    models=(default_models.copy() if saved_user_models else ak.get("models", default_models)),
                    daily_limit=ak.get("daily_limit", key_limits.get(str(index + 1), daily_limit)),
                    model_daily_limits={**model_limits, **ak.get("model_daily_limits", {})},
                )
                for index, ak in enumerate(data["api_keys"])
            ]

        # 2. Kaynak Yapılandırması
        src_data = data.get("source_settings", {})
        config.source = SourceConfig(
            default_source=src_data.get("default_source", "wct"),
            auto_fallback=src_data.get("auto_fallback", True),
            wct_base_url=src_data.get("wct_base_url", "https://witchculttranslation.com"),
        )

        # 3. Rate Limit (Önce kullanıcının arayüzden kaydettiği RPM ayarına bak)
        user_settings = normalize_settings(self.settings_loader())
        rl = data.get("rate_limit", {})
        rpm_val = int(user_settings.get("rpm", rl.get("rpm", 12)))
        delay_val = float(user_settings.get("delay_between_requests", rl.get("delay_between_requests", 2.0)))
        config.rate_limit = RateLimitConfig(
            rpm=rpm_val,
            delay_between_requests=delay_val,
        )

        # 4. Kazıma
        sc = data.get("scraping", {})
        config.scraping = ScrapingConfig(
            base_url=sc.get("base_url", "https://ncode.syosetu.com/n2267be/"),
            delay_between_pages=sc.get("delay_between_pages", 2.0),
            user_agent=sc.get("user_agent", "Mozilla/5.0"),
            max_retries=sc.get("max_retries", 3),
        )

        # 5. Çıktı Yolları
        out = data.get("output", {})
        if self.platform == "android":
            epub_path = str(self.default_epub.resolve())
            cp_path = str(self.default_cp.resolve())
            log_path = str(self.default_logs.resolve())
        else:
            epub_path = out.get("epub_dir", str(self.default_epub))
            cp_path = out.get("checkpoint_dir", str(self.default_cp))
            log_path = out.get("log_dir", str(self.default_logs))

        config.output = OutputConfig(
            epub_dir=epub_path,
            checkpoint_dir=cp_path,
            log_dir=log_path,
        )

        if self.isolated_environment:
            for name in ('epub_dir', 'checkpoint_dir', 'log_dir'):
                value = Path(getattr(config.output, name))
                if not value.is_absolute():
                    setattr(config.output, name, str((self.internal_dir / value).resolve()))

        # 6. Terim Sözlüğü
        gl = data.get("glossary", {})
        raw_gl_path = gl.get("path", "glossary.json")
        full_gl_path = self.app_dir / raw_gl_path if not Path(raw_gl_path).is_absolute() else Path(raw_gl_path)

        config.glossary = GlossaryConfig(
            enabled=gl.get("enabled", True),
            path=str(full_gl_path),
            preserve_honorifics=gl.get("preserve_honorifics", True),
        )

        self._ensure_directories(config)
        return config

    def _ensure_directories(self, config: Config):
        for dir_path in [config.output.epub_dir, config.output.checkpoint_dir, config.output.log_dir]:
            try:
                Path(dir_path).mkdir(parents=True, exist_ok=True)
            except Exception:
                pass


_config: Optional[Config] = None
_config_root = None
_config_signature = None


def _configuration_signature(directory, config_path=None):
    paths = [directory / name for name in (USER_SETTINGS_FILENAME, USER_MODELS_FILENAME,
                                           '.env', 'gemini_api_key.enc')]
    if config_path:
        paths.append(Path(config_path))
    else:
        paths.extend((directory / 'config.json', get_platform_paths()[0] / 'config.json'))
    result = []
    for path in paths:
        try:
            stat = path.stat()
            result.append((str(path), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino))
        except FileNotFoundError:
            result.append((str(path), None))
    return tuple(result)


def get_config(config_path: Optional[str] = None, reload: bool = False) -> Config:
    global _config, _config_root, _config_signature
    directory = get_platform_paths()[1].resolve()
    with configuration_guard(directory):
        selected_path = config_path or (_config.config_path if _config is not None else None)
        signature = _configuration_signature(directory, selected_path)
        if (_config is None or config_path is not None or reload
                or _config_root != directory or _config_signature != signature):
            previous_environment = {key: os.environ.get(key) for key in ('GEMINI_API_KEYS', 'GEMINI_API_MODELS')}
            try:
                manager = ConfigManager(config_path)
                candidate = manager.load()
            except BaseException:
                for key, value in previous_environment.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
                raise
            _config = candidate
            _config_root = directory
            _config_signature = _configuration_signature(directory, candidate.config_path)
        return _config

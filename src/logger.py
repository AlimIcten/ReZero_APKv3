"""
EMT Translator - Loglama Sistemi
Mobil ve GUI uyumlu standart Python loglayıcı, thread-safe UI log geri çağırma
(callback) desteği ve hassas veri (API anahtarı) maskeleme filtreleri.
"""

import logging
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional
from urllib.parse import urlsplit, urlunsplit

# GUI log dinleyicileri havuzu
_UI_CALLBACKS: List[Callable[[str], None]] = []
_UI_CALLBACK_LOCK = threading.RLock()
_UI_ERROR_LOGGER = logging.getLogger("emt.ui_callback")
if not _UI_ERROR_LOGGER.handlers:
    _UI_ERROR_LOGGER.addHandler(logging.StreamHandler(sys.stderr))
_UI_ERROR_LOGGER.setLevel(logging.ERROR)
_UI_ERROR_LOGGER.propagate = False

MAX_LOG_MESSAGE_LENGTH = 2000
MAX_UI_MESSAGE_LENGTH = 1000


def redact_sensitive_text(message: str) -> str:
    """Metindeki API anahtarlarını, x-goog-api-key başlıklarını ve URL sırlarını maskeler."""
    message = re.sub(
        r"([?&](?:key|token|api_key|access_token)=)[^&\s]+",
        r"\1<redacted>",
        message,
        flags=re.I,
    )
    message = re.sub(
        r"(x-goog-api-key\s*[:=]\s*)[^\s,;'\"]+",
        r"\1<redacted>",
        message,
        flags=re.I,
    )
    message = re.sub(r"(AIza[0-9A-Za-z_-]{20,})", "<redacted-api-key>", message)
    return message


class SensitiveLogFilter(logging.Filter):
    """Log kayıtlarında API anahtarı ve URL sorgularının sızmasını engeller."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = redact_sensitive_text(record.getMessage())
        record.msg = message[:MAX_LOG_MESSAGE_LENGTH]
        record.args = ()
        if record.exc_text:
            record.exc_text = redact_sensitive_text(record.exc_text)
        return True


class RedactingFormatter(logging.Formatter):
    """Biçimlendirilmiş çıktı ve traceback içindeki sırları da maskeler."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_sensitive_text(super().format(record))


def mask_secret(value: str) -> str:
    """Hassas anahtarları loglarda geri döndürülemez biçimde kısaltır."""
    if not value:
        return "<empty>"
    return f"...{value[-4:]}" if len(value) > 4 else "***"


def mask_url(url: str) -> str:
    """URL sorgu ve fragment değerlerini loglardan çıkarır."""
    try:
        parts = urlsplit(url)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except ValueError:
        return "<invalid-url>"


def register_ui_callback(callback: Callable[[str], None]):
    """GUI log penceresine metin basmak için geri çağırma fonksiyonu kaydeder."""
    with _UI_CALLBACK_LOCK:
        if callback not in _UI_CALLBACKS:
            _UI_CALLBACKS.append(callback)


def unregister_ui_callback(callback: Callable[[str], None]):
    """Kayıtlı geri çağırma fonksiyonunu havuzdan çıkarır."""
    with _UI_CALLBACK_LOCK:
        if callback in _UI_CALLBACKS:
            _UI_CALLBACKS.remove(callback)


def dispatch_to_ui(message: str):
    """Mesajı temizleyip kayıtlı UI dinleyicilerine thread-safe olarak iletir."""
    clean_msg = message[:MAX_UI_MESSAGE_LENGTH]
    with _UI_CALLBACK_LOCK:
        callbacks = list(_UI_CALLBACKS)
    for cb in callbacks:
        try:
            cb(clean_msg)
        except Exception as exc:
            unregister_ui_callback(cb)
            _UI_ERROR_LOGGER.error(
                "UI log callback kaldırıldı: %s", exc, exc_info=True
            )


class UILogHandler(logging.Handler):
    """Python logging kayıtlarını doğrudan UI callback sistemine besleyen handler."""

    def __init__(self, dispatch=dispatch_to_ui):
        super().__init__()
        self.dispatch = dispatch

    def emit(self, record):
        try:
            msg = self.format(record)
            self.dispatch(msg)
        except Exception:
            self.handleError(record)


class ConsoleShim:
    """Geriye dönük test/CLI uyumluluğu sağlayan hafif konsol arayüzü."""

    def print(self, *args, **kwargs):
        sep = kwargs.get("sep", " ")
        text = sep.join(str(a) for a in args)
        clean_text = redact_sensitive_text(re.sub(r"\[/?[a-zA-Z0-9_ =#]+\]", "", text))
        print(clean_text)
        dispatch_to_ui(clean_text)


console = ConsoleShim()


class UICallbackRegistry:
    """Listeners owned by one session, never the legacy process-wide pool."""
    def __init__(self):
        self._callbacks = []
        self._lock = threading.RLock()
        self._closed = False

    def register(self, callback):
        with self._lock:
            if not self._closed and callback not in self._callbacks:
                self._callbacks.append(callback)

    def unregister(self, callback):
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    def dispatch(self, message):
        with self._lock:
            callbacks = tuple(self._callbacks) if not self._closed else ()
        for callback in callbacks:
            with self._lock:
                if self._closed or callback not in self._callbacks:
                    continue
            try:
                callback(message[:MAX_UI_MESSAGE_LENGTH])
            except Exception:
                self.unregister(callback)

    def close(self):
        with self._lock:
            self._closed = True
            self._callbacks.clear()


class EMTLogger:
    """Proje geneli merkezi loglayıcı sınıfı."""

    def __init__(
        self,
        name: str = "emt",
        log_dir: str = "logs",
        console_level: int = logging.INFO,
        file_level: int = logging.DEBUG,
        *, callbacks=None, isolated=False,
    ):
        self.name = name
        self.log_dir = Path(log_dir)
        self.console_level = console_level
        self.file_level = file_level
        self.callbacks = callbacks

        self.logger = logging.Logger(name) if isolated else logging.getLogger(name)
        self.logger.propagate = False
        self.logger.setLevel(logging.DEBUG)
        for handler in self.logger.handlers[:]:
            self.logger.removeHandler(handler)
            handler.close()
        self.logger.addFilter(SensitiveLogFilter())

        self._setup_handlers()

    def _setup_handlers(self):
        """Konsol, dosya ve UI handler'larını yapılandırır."""
        # 1. Standart Konsol Handler (Stdout)
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(self.console_level)
        console_handler.setFormatter(RedactingFormatter("[%(levelname)s] %(message)s"))
        self.logger.addHandler(console_handler)

        # 2. UI Log Handler
        ui_handler = UILogHandler(self.callbacks.dispatch if self.callbacks is not None else dispatch_to_ui)
        ui_handler.setLevel(self.console_level)
        ui_handler.setFormatter(RedactingFormatter("%(message)s"))
        self.logger.addHandler(ui_handler)

        # 3. Genel Dosya ve Hata Dosyası Handler (dönüşümlü ve eski log temizlikli)
        try:
            from logging.handlers import RotatingFileHandler
            self.log_dir.mkdir(parents=True, exist_ok=True)
            # 14 günden eski günlük log dosyalarını temizle
            cutoff = time.time() - 14 * 86400
            for old_log in self.log_dir.glob("emt_*.log*"):
                try:
                    if old_log.is_file() and old_log.stat().st_mtime < cutoff:
                        old_log.unlink(missing_ok=True)
                except OSError:
                    pass

            today_str = datetime.now().strftime("%Y-%m-%d")
            log_file = self.log_dir / f"emt_{today_str}.log"

            file_handler = RotatingFileHandler(
                log_file, maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8"
            )
            try:
                os.chmod(log_file, 0o600)
            except OSError:
                pass
            file_handler.setLevel(self.file_level)
            file_handler.setFormatter(RedactingFormatter(
                "%(asctime)s | %(levelname)-8s | %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S"
            ))
            self.logger.addHandler(file_handler)

            error_file = self.log_dir / "errors.log"
            error_handler = RotatingFileHandler(
                error_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
            )
            try:
                os.chmod(error_file, 0o600)
            except OSError:
                pass
            error_handler.setLevel(logging.ERROR)
            error_handler.setFormatter(RedactingFormatter(
                "%(asctime)s | %(levelname)-8s | %(pathname)s:%(lineno)d | %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S"
            ))
            self.logger.addHandler(error_handler)
        except Exception:
            pass

    def reconfigure(self, log_dir):
        if self.log_dir.resolve() == Path(log_dir).resolve():
            return
        for handler in self.logger.handlers[:]:
            self.logger.removeHandler(handler)
            handler.close()
        self.log_dir = Path(log_dir)
        self._setup_handlers()

    def close(self):
        if self.callbacks is not None:
            self.callbacks.close()
        self.logger.disabled = True
        for handler in self.logger.handlers[:]:
            self.logger.removeHandler(handler)
            handler.close()

    def debug(self, msg: str, *args, **kwargs):
        self.logger.debug(msg, *args, **kwargs)

    def info(self, msg: str, *args, **kwargs):
        self.logger.info(msg, *args, **kwargs)

    def warning(self, msg: str, *args, **kwargs):
        self.logger.warning(msg, *args, **kwargs)

    def error(self, msg: str, *args, **kwargs):
        self.logger.error(msg, *args, **kwargs)

    def exception(self, msg: str, *args, **kwargs):
        self.logger.exception(msg, *args, **kwargs)

    def success(self, msg: str):
        self.logger.info(f"[Tamam] {msg}")

    def checkpoint(self, action: str, chapter_id: str):
        self.logger.debug(f"Checkpoint [{action}]: {chapter_id}")

    def api_call(self, model: str, char_count: int, duration: float):
        self.logger.debug(f"API Çağrısı: {model} | {char_count} karakter | {duration:.2f}s")

    def scrape(self, url: str, status: str = "fetching"):
        self.logger.debug(f"Kazıma [{status}]: {mask_url(url)}")

    def key_exhausted(self, api_key: str):
        key_preview = mask_secret(api_key)
        self.logger.warning(f"Kota Doldu: {key_preview} devre dışı bırakıldı.")


_logger: Optional[EMTLogger] = None


def get_logger(log_dir: str = "logs") -> EMTLogger:
    """Mevcut logger örneğini döndürür veya yenisini oluşturur."""
    global _logger
    if _logger is None:
        _logger = EMTLogger(log_dir=log_dir)
    return _logger


def setup_logger(log_dir: str = "logs", console_level: int = logging.INFO) -> EMTLogger:
    """Logger'ı yapılandırır."""
    global _logger
    _logger = EMTLogger(log_dir=log_dir, console_level=console_level)
    return _logger

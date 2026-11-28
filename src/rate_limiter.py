"""
EMT Translator - Hız Sınırlayıcı (Rate Limiter)
Gemini API için dakikalık istek limitlerini (RPM), istekler arası gecikmeyi
ve 429 hatalarında adaptif geri çekilmeyi (adaptive backoff) yönetir.
Monotonik saat kullanır ve iptal sinyaline (cancel_event) anında yanıt verir.
"""

import asyncio
import time
from collections import deque
from threading import Event, Lock
from typing import Deque, Optional

from .exceptions import TranslationCancelledError
from .logger import get_logger

logger = get_logger()


async def interruptible_sleep(duration: float, cancel_event: Optional[Event] = None, step: float = 0.25):
    """Uzun bekleme sürelerini küçük parçalara bölerek cancel_event kontrolü yapar."""
    if duration <= 0:
        return
    end_time = time.monotonic() + duration
    while True:
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError(message="İşlem bekleme sırasında kullanıcı tarafından iptal edildi")
        remaining = end_time - time.monotonic()
        if remaining <= 0:
            break
        await asyncio.sleep(min(step, remaining))


class RateLimiter:
    """Dakika başına istek (RPM) ve minimum gecikme yöneticisi."""

    def __init__(self, rpm: int = 12, min_delay: float = 2.0):
        self.rpm = max(1, rpm)
        self.min_delay = max(0.0, min_delay)
        self._base_delay = self.min_delay
        self._consecutive_429 = 0
        self._request_timestamps: Deque[float] = deque()
        self._last_request_time: Optional[float] = None
        # Kivy işçileri farklı thread/event loop'larda çalışabilir. Kilit yalnız
        # kısa bellek işlemlerini kapsar; beklerken tutulmaz.
        self._lock = Lock()

    def configure(self, rpm: int, min_delay: float):
        """Etkin politikayı değiştir; yapılmış isteklerin geçmişini koru."""
        with self._lock:
            self.rpm = max(1, rpm)
            self.min_delay = max(0.0, min_delay)
            self._base_delay = self.min_delay

    def _clean_window(self, now: float):
        """Son 60 saniyenin dışında kalan eski istek zamanlarını temizler."""
        while self._request_timestamps and (now - self._request_timestamps[0]) >= 60.0:
            self._request_timestamps.popleft()

    def report_success(self):
        """Başarılı API çağrısı sonrasında adaptif gecikmeyi нормаle döndürür."""
        with self._lock:
            if self._consecutive_429 > 0:
                self._consecutive_429 = 0
                self.min_delay = self._base_delay

    def report_rate_limit_error(self) -> float:
        """429 hatası alındığında bekleme süresini kademeli artırır ve önerilen bekleme süresini döner."""
        with self._lock:
            self._consecutive_429 += 1
            delay = min(15.0, max(1.5, self._base_delay * (1.5 ** min(self._consecutive_429, 32))))
            self.min_delay = max(self.min_delay, delay)
            return delay

    async def acquire(self, cancel_event: Optional[Event] = None) -> float:
        """
        API isteği yapmadan önce hız sınırına göre gerekirse bekler.
        cancel_event tetiklenirse anında TranslationCancelledError fırlatır.
        """
        started = time.monotonic()
        while True:
            with self._lock:
                if cancel_event and cancel_event.is_set():
                    raise TranslationCancelledError(message="Çeviri kullanıcı tarafından iptal edildi")
                now = time.monotonic()
                self._clean_window(now)
                rpm_wait = 0.0
                if len(self._request_timestamps) >= self.rpm:
                    # RPM düşürülünce yalnız en eski isteğin çıkması yetmez.
                    boundary = self._request_timestamps[-self.rpm]
                    rpm_wait = max(0.0, 60.0 - (now - boundary))
                delay_wait = 0.0
                if self.min_delay > 0 and self._last_request_time is not None:
                    elapsed = now - self._last_request_time
                    if elapsed >= 0:
                        delay_wait = max(0.0, self.min_delay - elapsed)
                wait_time = max(rpm_wait, delay_wait)
                if wait_time <= 0:
                    self._request_timestamps.append(now)
                    self._last_request_time = now
                    return max(0.0, now - started)

            # Her uyanışta kota ve etkin ayarları yeniden kontrol et. Başka bir
            # işçi arada izin alabilir; iptal edilen bekleyici kota tüketmez.
            await interruptible_sleep(min(0.25, wait_time), cancel_event)

    def get_remaining_rpm(self) -> int:
        """Bu dakika içinde kalan izin verilen istek sayısını döndürür."""
        with self._lock:
            self._clean_window(time.monotonic())
            return max(0, self.rpm - len(self._request_timestamps))

    def record_dispatch(self):
        """Mirror a permit already granted by the persistent shared budget."""
        with self._lock:
            now = time.monotonic()
            self._clean_window(now)
            self._request_timestamps.append(now)
            self._last_request_time = now


_rate_limiter: Optional[RateLimiter] = None
_singleton_lock = Lock()


def get_rate_limiter(rpm: int = 12, min_delay: float = 2.0) -> RateLimiter:
    """Süreçteki ortak limiter; parametreler yalnız ilk oluşturmada kullanılır."""
    global _rate_limiter
    from .settings_coordinator import _process_lock
    with _process_lock, _singleton_lock:
        if _rate_limiter is None:
            _rate_limiter = RateLimiter(rpm=rpm, min_delay=min_delay)
        return _rate_limiter


def configure_rate_limiter(config, *, limiter=None, directory=None) -> RateLimiter:
    """Mevcut işlerin de kullandığı limiter'ı kota geçmişini silmeden güncelle."""
    from .api_budget import APIBudget
    from .config import get_platform_paths
    from .settings_coordinator import configuration_guard
    if directory is None:
        _, directory, _, _, _ = get_platform_paths()
    with configuration_guard(directory):
        limiter = get_rate_limiter() if limiter is None else limiter
        with limiter._lock:
            previous = limiter.rpm, limiter.min_delay, limiter._base_delay
        try:
            with APIBudget(directory)._transaction() as data:
                data['policy'] = {'rpm': config.rate_limit.rpm,
                                  'delay': config.rate_limit.delay_between_requests}
                limiter.configure(config.rate_limit.rpm, config.rate_limit.delay_between_requests)
        except BaseException:
            with limiter._lock:
                limiter.rpm, limiter.min_delay, limiter._base_delay = previous
            raise
        return limiter

"""
EMT Translator - API Anahtarı ve Model Yöneticisi
Çoklu API anahtarı ve model kombinasyonlarını kullanıcının belirlediği
katı öncelik (strict priority) sırasıyla yönetir.
Listenin 1. sırasındaki modelde hata veya kota aşımı yaşanmadıkça
diğer modellere geçmez; sorun yaşandığında sırasıyla alt sıradaki modellere düşer.
"""

import time
from dataclasses import dataclass, field
from datetime import datetime
from threading import Event, RLock
from typing import Dict, List, Optional, Set

from .exceptions import (AllKeysExhaustedError, ModelCooldownError,
                         APIPairUnavailableError, TranslationCancelledError)
from .logger import get_logger
from .rate_limiter import interruptible_sleep

logger = get_logger()


@dataclass
class APIKeySlot:
    """Tek bir API anahtarının çalışma durumu ve genel kotaları."""
    key: str
    models: List[str] = field(default_factory=lambda: [
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.8-flash",
        "gemini-3.7-flash",
    ])
    is_active: bool = True
    daily_requests: int = 0
    daily_limit: int = 2000
    total_requests: int = 0
    failed_requests: int = 0
    total_tokens: int = 0
    unknown_usage_requests: int = 0
    _cooldown_until: float = field(default=0.0, repr=False)
    _day_start: Optional[datetime] = field(default=None, repr=False)
    log: object = field(default=None, repr=False, compare=False)

    @property
    def key_preview(self) -> str:
        return f"...{self.key[-4:]}" if len(self.key) > 4 else "***"

    def _check_day_reset(self):
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        if self._day_start is None or self._day_start < today:
            self.daily_requests = 0
            self._day_start = today
            (self.log or logger).debug(f"Günlük sayaç sıfırlandı: {self.key_preview}")

    def has_quota(self) -> bool:
        self._check_day_reset()
        return (
            self.is_active
            and self.daily_requests < self.daily_limit
            and time.monotonic() >= self._cooldown_until
        )

    def increment(self):
        self._check_day_reset()
        self.daily_requests += 1
        self.total_requests += 1
        if self.daily_requests >= self.daily_limit:
            (self.log or logger).warning(f"Anahtar günlük kotası tükendi: {self.key_preview} ({self.daily_requests}/{self.daily_limit})")

    def mark_exhausted(self):
        self.is_active = False
        (self.log or logger).key_exhausted(self.key)


@dataclass
class ModelConfig:
    """API Anahtarı + Model kombinasyonu (Model bazlı bağımsız kota ve öncelik sırası içerir)."""
    slot: APIKeySlot
    model_name: str
    priority_index: int = 0
    is_active: bool = True
    requests_count: int = 0
    daily_limit: int = 2000
    _cooldown_until: float = field(default=0.0, repr=False)

    @property
    def key(self) -> str:
        return self.slot.key

    @property
    def key_preview(self) -> str:
        return self.slot.key_preview

    @property
    def is_lite(self) -> bool:
        return "lite" in self.model_name.lower()

    def is_available(self, now: float) -> bool:
        return (
            self.is_active
            and self.slot.has_quota()
            and now >= self._cooldown_until
        )

    def __str__(self) -> str:
        return f"{self.model_name} ({self.key_preview})"


# translator.py ve test modülleriyle tam tip uyumluluğu için takma adlar
APIKeyConfig = ModelConfig
KeyModelPair = ModelConfig


class APIKeyManager:
    """Katı öncelik (Strict Priority) tabanlı API Key ve Model yöneticisi."""

    OVERLOAD_BASE_COOLDOWN = 15.0
    OVERLOAD_MAX_COOLDOWN = 300.0

    def __init__(self, key_entries: Optional[List[APIKeySlot]] = None, *, budget=None, log=None):
        self.logger = logger if log is None else log
        self.slots: List[APIKeySlot] = key_entries or []
        for slot in self.slots:
            slot.log = self.logger
        self.model_configs: List[ModelConfig] = []
        self._active_configs: List[ModelConfig] = []
        self._disabled_models: Set[str] = set()
        self._cooldown_models: Dict[str, float] = {}
        self._current: Optional[ModelConfig] = None
        self._usage_lock = RLock()
        self.budget = budget
        self._shared_waits = []
        self._overload_strikes: Dict[str, int] = {}

        self._build_configs()

    @property
    def keys(self) -> List[APIKeySlot]:
        """translator.py içindeki len(self.api_manager.keys) çağrıları için uyumluluk özelliği."""
        return self.slots

    def _build_configs(self):
        """
        Kullanıcının belirlediği model sırasını (0, 1, 2, ...) korur:
        Önce tüm anahtarların 1. sıradaki modeli,
        sonra tüm anahtarların 2. sıradaki modeli, vb. dizilir.
        """
        self.model_configs = []
        max_models = max((len(slot.models) for slot in self.slots), default=0)
        for model_idx in range(max_models):
            for slot in self.slots:
                if model_idx < len(slot.models):
                    model_name = slot.models[model_idx]
                    self.model_configs.append(
                        ModelConfig(
                            slot=slot,
                            model_name=model_name,
                            priority_index=model_idx,
                        )
                    )

        self._update_active_configs()
        self.logger.info(f"APIKeyManager hazır: {len(self.model_configs)} Key/Model kombinasyonu öncelik sırasına dizildi.")

    def _refresh_cooldowns(self):
        """Süresi dolan modelleri tekrar aktif havuza katar."""
        now = time.monotonic()
        with self._usage_lock:
            expired = [m for m, expire in self._cooldown_models.items() if now >= expire]
            for m in expired:
                del self._cooldown_models[m]
                self.logger.info(f"[Bekleme] Cooldown bitti: '{m}' tekrar kullanılabilir.")
        if expired:
            self._update_active_configs()

    def _update_active_configs(self):
        with self._usage_lock:
            configs_snapshot = list(self.model_configs)
        available = [True] * len(configs_snapshot)
        shared = None
        if self.budget is not None:
            shared = self.budget.availability([
                (c.key, c.model_name, c.slot.daily_limit, c.daily_limit) for c in configs_snapshot])
            available = [ready for ready, _ in shared]
        now = time.monotonic()
        with self._usage_lock:
            if shared is not None:
                self._shared_waits = [
                    wait for c, (_, wait) in zip(configs_snapshot, shared)
                    if wait > 0 and c.is_active and c.slot.is_active and c.model_name not in self._disabled_models
                ]
            else:
                self._shared_waits = []
            self._active_configs = [
                c for c, shared_ready in zip(configs_snapshot, available)
                if shared_ready and (
                    c.is_available(now) if self.budget is None else
                    c.is_active and c.slot.is_active and now >= c._cooldown_until)
                and c.model_name not in self._disabled_models
                and (c.model_name not in self._cooldown_models or now >= self._cooldown_models[c.model_name])
            ]

    def _cooldown_remaining(self) -> float:
        now = time.monotonic()
        deadlines = [
            exp for m, exp in self._cooldown_models.items()
            if m not in self._disabled_models and exp > now
        ]
        for c in self.model_configs:
            if (
                c.is_active
                and c.slot.is_active
                and c.model_name not in self._disabled_models
                and c._cooldown_until > now
            ):
                deadlines.append(c._cooldown_until)
        for slot in self.slots:
            if slot.is_active and slot._cooldown_until > now:
                deadlines.append(slot._cooldown_until)
        waits = [max(0.0, deadline - now) for deadline in deadlines] + self._shared_waits
        return min(waits, default=0.0)

    @classmethod
    def from_config(cls, config, *, directory=None, log=None) -> "APIKeyManager":
        from .api_budget import APIBudget
        from .config import get_platform_paths
        if directory is None:
            _, directory, _, _, _ = get_platform_paths()
        slots = [
            APIKeySlot(key=entry.key, models=list(entry.models), daily_limit=entry.daily_limit)
            for entry in config.api_keys
        ]
        manager = cls(slots, budget=APIBudget(directory, config.rate_limit.rpm,
                                            config.rate_limit.delay_between_requests), log=log)
        limits = {entry.key: entry.model_daily_limits for entry in config.api_keys}
        for pair in manager.model_configs:
            pair.daily_limit = limits[pair.key].get(pair.model_name, pair.slot.daily_limit)
        manager._update_active_configs()
        return manager

    @property
    def active_models(self) -> List[str]:
        with self._usage_lock:
            return list(dict.fromkeys(c.model_name for c in self._active_configs))

    def mark_model_unavailable(self, model_name: str, reason: str = "503 High Demand", cooldown: float = 45.0):
        with self._usage_lock:
            matching_pairs = [pair for pair in self.model_configs if pair.model_name == model_name]
        if self.budget is not None:
            for pair in matching_pairs:
                self.budget.block(pair.key, model_name, seconds=max(0, cooldown), disabled=cooldown <= 0)
        with self._usage_lock:
            if cooldown > 0:
                self._cooldown_models[model_name] = time.monotonic() + cooldown
                self.logger.warning(
                    f"[Uyari] Geçici Hata: '{model_name}' {cooldown:.0f}s beklemeye alındı ({reason}). "
                    "Sıradaki alternatif model deneniyor..."
                )
            else:
                self._disabled_models.add(model_name)
                self.logger.warning(
                    f"[Uyari] Devre Kesici: '{model_name}' kalıcı olarak devre dışı bırakıldı ({reason})."
                )

        self._update_active_configs()

    def get_next(self, is_fallback: bool = False, exclude_models: Optional[Set[str]] = None) -> ModelConfig:
        """Kullanılabilir ilk anahtar/modeli kullanıcının katı öncelik sırasıyla seçer.

        ``is_fallback`` uyumluluk için korunur; sıralamayı değiştirmez. Eski
        "önce lite olmayanlar" kuralı, 503 sırasında aynı ağır modeli tekrar
        tekrar seçip listedeki diğer modelleri atlıyordu. Hata alan çift/model
        cooldown'a girdiği için sıradaki uygun model zaten kendiliğinden seçilir.
        ``exclude_models`` ise boş/çevrilmemiş yanıt veya taşıma hatası veren
        modelleri aynı deneme turunda atlayıp diğer modellere geçmek için kullanılır.
        """
        self._refresh_cooldowns()
        self._update_active_configs()

        with self._usage_lock:
            if not self._active_configs:
                remaining = self._cooldown_remaining()
                if remaining > 0:
                    raise ModelCooldownError(remaining)
                raise AllKeysExhaustedError("Tüm API anahtarları ve modeller tükendi.")

            candidates = self._active_configs
            if exclude_models:
                preferred = [c for c in candidates if c.model_name not in exclude_models]
                if preferred:
                    candidates = preferred

            self._current = candidates[0]
            return self._current

    async def get_next_async(
        self,
        is_fallback: bool = False,
        cancel_event: Optional[Event] = None,
        exclude_models: Optional[Set[str]] = None,
    ) -> ModelConfig:
        """Model seçimini event loop'u bloklamadan ve iptal sinyaline duyarlı gerçekleştirir."""
        while True:
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            try:
                return self.get_next(is_fallback=is_fallback, exclude_models=exclude_models)
            except ModelCooldownError as exc:
                wait_secs = min(exc.retry_after + 0.1, 65.0)
                self.logger.info("Tüm modeller cooldown'da, %.1fs bekleniyor...", wait_secs)
                await interruptible_sleep(wait_secs, cancel_event)
                self._refresh_cooldowns()

    def mark_rate_limited(self, config: Optional[ModelConfig] = None, cooldown: float = 60.0,
                          reason: str = "429 Kota/Limit"):
        with self._usage_lock:
            target = config or self._current
        if not target:
            return
        if self.budget is not None:
            self.budget.block(target.key, target.model_name, seconds=cooldown)
        with self._usage_lock:
            target._cooldown_until = max(
                target._cooldown_until,
                time.monotonic() + max(0.0, cooldown),
            )
        self._update_active_configs()
        self.logger.warning(
            "%s: '%s' (%s) %.0fs beklemeye alındı; sıradaki modele geçiliyor.",
            reason,
            target.model_name,
            target.key_preview,
            cooldown,
        )

    async def acquire_usage(self, config, cancel_event=None):
        """Reserve the persistent budget without holding a lock while waiting."""
        if self.budget is None:
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            return self.confirm_usage(config)
        while True:
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            attempt, wait, unavailable = self.budget.reserve(
                config.key, config.model_name, config.slot.daily_limit, config.daily_limit, cancel_event)
            if unavailable:
                raise APIPairUnavailableError()
            if attempt is not None:
                self.confirm_usage(config, reserved=True)
                return attempt
            # Bekleme RPM/gecikmeden değil de bu çiftin başka bir iş tarafından
            # cooldown'a alınmasından kaynaklanıyorsa hemen yeni model seçtir.
            ready, _ = self.budget.availability([
                (config.key, config.model_name, config.slot.daily_limit, config.daily_limit)
            ])[0]
            if not ready:
                self._update_active_configs()
                raise APIPairUnavailableError()
            await interruptible_sleep(min(wait, 0.5), cancel_event)

    def confirm_usage(self, config: Optional[ModelConfig] = None, *, reserved=False):
        """Her fiziksel POST öncesinde sayılır; başarısızlıkta geri alınmaz."""
        target = config or self._current
        if target:
            with self._usage_lock:
                attempt = None
                if self.budget is not None and not reserved:
                    attempt, wait, unavailable = self.budget.reserve(
                        target.key, target.model_name, target.slot.daily_limit, target.daily_limit)
                    if unavailable:
                        raise APIPairUnavailableError()
                    if wait > 0:
                        raise ModelCooldownError(wait)
                target.slot._check_day_reset()
                if self.budget is None and (not target.slot.is_active or target.slot.daily_requests >= target.slot.daily_limit):
                    raise AllKeysExhaustedError("Seçili anahtarın günlük deneme sınırı doldu")
                target.slot.increment()
                target.slot.unknown_usage_requests += 1
                target.requests_count += 1
                return attempt

    def record_tokens(self, config: ModelConfig, tokens: Optional[int], attempt_id=None):
        if self.budget is not None:
            self.budget.finish(attempt_id, tokens)
        self._overload_strikes.pop(config.model_name, None)
        with self._usage_lock:
            if tokens is not None:
                config.slot.total_tokens += tokens
                config.slot.unknown_usage_requests -= 1

    def record_failure(self, config: ModelConfig, attempt_id=None):
        if self.budget is not None:
            self.budget.finish(attempt_id, failed=True)
        with self._usage_lock:
            config.slot.failed_requests += 1

    def mark_model_overloaded(self, model_name: str, retry_after: float = 0.0,
                              status_code: int = 503) -> float:
        """5xx sunucu yoğunluğu modele aittir; modeli tüm anahtarlarda beklemeye al.

        Ardışık yoğunlukta süre büyür (15, 30, 60, ... en çok 300 s); başarılı
        yanıt sayacı sıfırlar. Böylece sıradaki modeller denenir, hepsi
        yoğunsa ``get_next_async`` en yakın cooldown bitimini bekler.
        """
        with self._usage_lock:
            strikes = self._overload_strikes.get(model_name, 0) + 1
            self._overload_strikes[model_name] = strikes
            cooldown = max(float(retry_after or 0.0),
                           min(self.OVERLOAD_MAX_COOLDOWN,
                               self.OVERLOAD_BASE_COOLDOWN * (2 ** min(strikes - 1, 8))))
            until = time.monotonic() + cooldown
            matching_pairs = [pair for pair in self.model_configs if pair.model_name == model_name]
            for pair in matching_pairs:
                pair._cooldown_until = max(pair._cooldown_until, until)
        if self.budget is not None:
            for pair in matching_pairs:
                self.budget.block(pair.key, model_name, seconds=cooldown)
        self._update_active_configs()
        self.logger.warning(
            "HTTP %s (sunucu yoğun): '%s' tüm anahtarlarda %.0fs beklemeye alındı "
            "(ardışık %d); sıradaki modele geçiliyor.",
            status_code, model_name, cooldown, strikes)
        return cooldown

    def apply_http_error(self, config: ModelConfig, error):
        """Kalıcı hatalı çift yeniden seçilmez; diğer anahtarlar korunur."""
        if error.transient and 500 <= error.status_code < 600:
            self.mark_model_overloaded(config.model_name, error.retry_after, error.status_code)
            return
        if error.transient:
            self.mark_rate_limited(config, cooldown=max(
                error.retry_after, 60.0 if error.status_code == 429 else 5.0),
                reason=f"HTTP {error.status_code}")
        elif error.status_code == 401 or error.invalid_key:
            if self.budget is not None:
                self.budget.block(config.key, config.model_name, disabled=True, whole_key=True)
            with self._usage_lock:
                config.slot.is_active = False
        else:
            if self.budget is not None:
                self.budget.block(config.key, config.model_name, disabled=True)
            with self._usage_lock:
                config.is_active = False
        self._update_active_configs()

    def mark_exhausted(self, config: Optional[ModelConfig] = None):
        with self._usage_lock:
            target = config or self._current
        if not target:
            return

        if self.budget is not None:
            self.budget.block(target.key, target.model_name, disabled=True)
        with self._usage_lock:
            target.is_active = False
        self._update_active_configs()
        with self._usage_lock:
            remaining = len(self._active_configs)
            cooldown_left = self._cooldown_remaining()
        self.logger.warning(
            f"Kota Tükendi: '{target.model_name}' ({target.key_preview}) devre dışı bırakıldı. "
            f"Kalan aktif model kombinasyonu: {remaining}"
        )

        if remaining == 0 and cooldown_left <= 0:
            raise AllKeysExhaustedError("Kullanılabilir hiçbir API anahtarı/model kombinasyonu kalmadı.")

    def get_stats(self) -> Dict:
        self._update_active_configs()
        with self._usage_lock:
            stats = {
                "total_slots": len(self.slots),
                "total_combinations": len(self.model_configs),
                "active_combinations": len(self._active_configs),
                "disabled_models": list(self._disabled_models),
                "cooldown_models": list(self._cooldown_models.keys()),
                "total_requests": sum(s.total_requests for s in self.slots),
                "failed_requests": sum(s.failed_requests for s in self.slots),
                "total_tokens": sum(s.total_tokens for s in self.slots),
                "unknown_usage_requests": sum(s.unknown_usage_requests for s in self.slots),
            }
            keys_snapshot = [slot.key for slot in self.slots]
        if self.budget is not None:
            shared = self.budget.stats(keys_snapshot)
            stats.update(total_requests=shared["requests"], total_tokens=shared["tokens"],
                         failed_requests=shared["failed"], unknown_usage_requests=shared["unknown"])
        return stats

"""Two-tier local disk cache (thumbs + full) for Re:Zero Light Novel illustrations."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Callable, List, Optional, Tuple

from .http_pool import pooled_request_bytes
from .wiki_illustrations import validate_gallery_url

DEFAULT_MAX_CACHE_BYTES = 150 * 1024 * 1024  # 150 MiB
_MAX_IMAGE_BYTES = 20 * 1024 * 1024  # 20 MiB per file safety cap
_USER_AGENT = "EMT-Translator/1.0 (+https://rezero.fandom.com)"
_FANDOM_SCALE_RE = re.compile(r"(/revision/latest)/scale-to-width-down/\d+", re.IGNORECASE)
_TRANSIENT_HTTP_STATUSES = {408, 429, 500, 502, 503, 504}


def build_download_candidates(url: str, *, tier: str = "thumb") -> List[str]:
    """Build ordered Fandom CDN candidate URLs to bypass Thumblr 503 resize failures.

    For full-resolution images, trying the unscaled '/revision/latest?format=original'
    origin first avoids Fandom's frequently-503 on-demand 1400px resizer while falling
    back gracefully to scaled variants if the original fails or exceeds size limits.
    """
    clean = str(url or "").strip()
    if not clean:
        return []
    parsed = urllib.parse.urlsplit(clean)
    host = (parsed.hostname or "").lower()
    if not ("wikia.nocookie.net" in host or "fandom.com" in host):
        return [clean]
    if not _FANDOM_SCALE_RE.search(parsed.path):
        return [clean]

    raw_path = _FANDOM_SCALE_RE.sub(r"\1", parsed.path, count=1)
    raw_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, raw_path, parsed.query, ""))
    if tier == "full":
        mid_path = _FANDOM_SCALE_RE.sub(r"\1/scale-to-width-down/1000", parsed.path, count=1)
        mid_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, mid_path, parsed.query, ""))
        ordered = (raw_url, clean, mid_url)
    else:
        alt_path = _FANDOM_SCALE_RE.sub(r"\1/scale-to-width-down/320", parsed.path, count=1)
        alt_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, alt_path, parsed.query, ""))
        ordered = (clean, alt_url, raw_url)

    deduped: List[str] = []
    for cand in ordered:
        if cand and cand not in deduped:
            deduped.append(cand)
    return deduped


@dataclass(frozen=True)
class CacheStats:
    file_count: int
    total_bytes: int


def detect_image_extension(data: bytes) -> Optional[str]:
    """Validate JPEG/PNG magic bytes so HTML error pages or unsupported payloads are rejected."""
    if not data or len(data) < 8:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    return None


def _default_http_get_bytes(url: str, timeout: float = 25.0, *, max_attempts: int = 2) -> bytes:
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "image/jpeg,image/png,*/*;q=0.5",
    }
    last_error: Optional[Exception] = None
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        current = validate_gallery_url(url)
        try:
            for _ in range(4):
                status, resp_headers, data = pooled_request_bytes(
                    "GET",
                    current,
                    headers,
                    timeout=timeout,
                    max_bytes=_MAX_IMAGE_BYTES,
                )
                if status in (301, 302, 303, 307, 308) and resp_headers.get("location"):
                    current = validate_gallery_url(urllib.parse.urljoin(current, resp_headers["location"]))
                    continue
                if status >= 400:
                    err = RuntimeError(f"HTTP {status}")
                    if status in _TRANSIENT_HTTP_STATUSES and attempt + 1 < attempts:
                        last_error = err
                        break
                    raise err
                return data
            else:
                raise RuntimeError("Çok fazla yönlendirme.")
        except Exception as exc:
            last_error = exc
            if attempt + 1 >= attempts:
                raise
            time.sleep(0.35 * (attempt + 1))
    raise last_error or RuntimeError("Görsel indirilemedi.")


class IllustrationCache:
    """Thread-safe atomic disk cache with separate thumbnail and full-resolution tiers."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        max_bytes: int = DEFAULT_MAX_CACHE_BYTES,
        http_get_bytes: Optional[Callable[[str], bytes]] = None,
    ):
        self.cache_dir = Path(cache_dir).resolve()
        self.thumbs_dir = self.cache_dir / "thumbs"
        self.full_dir = self.cache_dir / "full"
        self.max_bytes = max(1024 * 1024, int(max_bytes))
        self._http_get_bytes = http_get_bytes or _default_http_get_bytes
        self._lock = threading.RLock()
        self._inflight: dict = {}
        self._approx_bytes: Optional[int] = None
        self._writes_since_enforce = 0

    def _tier_dir(self, tier: str) -> Path:
        if tier == "full":
            return self.full_dir
        return self.thumbs_dir

    def _key_hash(self, url: str) -> str:
        return hashlib.sha256(str(url).encode("utf-8")).hexdigest()[:32]

    def get_cached_path(self, url: str, *, tier: str = "thumb", touch: bool = False) -> Optional[Path]:
        if not url:
            return None
        folder = self._tier_dir(tier)
        digest = self._key_hash(url)
        for ext in (".jpg", ".png"):
            candidate = folder / f"{digest}{ext}"
            if candidate.is_file():
                if touch:
                    try:
                        os.utime(candidate, None)
                    except OSError:
                        pass
                return candidate
        return None

    def fetch_to_cache(self, url: str, *, tier: str = "thumb") -> Optional[Path]:
        """Return cached file path, deduplicating concurrent fetches and avoiding O(N^2) stat scans."""
        if not url:
            return None
        existing = self.get_cached_path(url, tier=tier, touch=True)
        if existing is not None:
            return existing

        inflight_key = (tier, url)
        wait_event = None
        with self._lock:
            existing = self.get_cached_path(url, tier=tier, touch=True)
            if existing is not None:
                return existing
            wait_event = self._inflight.get(inflight_key)
            if wait_event is None:
                self._inflight[inflight_key] = threading.Event()
        if wait_event is not None:
            wait_event.wait(timeout=30.0)
            existing = self.get_cached_path(url, tier=tier, touch=True)
            if existing is not None:
                return existing

        try:
            candidates = build_download_candidates(url, tier=tier)
            raw = None
            ext = None
            last_exc: Optional[Exception] = None
            for cand_url in candidates:
                try:
                    if self._http_get_bytes is _default_http_get_bytes:
                        timeout_s = 30.0 if tier == "full" else 15.0
                        data = _default_http_get_bytes(cand_url, timeout=timeout_s)
                    else:
                        data = self._http_get_bytes(cand_url)
                    detected = detect_image_extension(data)
                    if detected is None:
                        raise ValueError("Desteklenmeyen veya geçersiz görsel biçimi.")
                    raw = data
                    ext = detected
                    break
                except Exception as exc:
                    last_exc = exc
            if raw is None or ext is None:
                raise last_exc or ValueError("Desteklenmeyen veya geçersiz görsel biçimi.")

            folder = self._tier_dir(tier)
            digest = self._key_hash(url)
            target = folder / f"{digest}{ext}"
            with self._lock:
                folder.mkdir(parents=True, exist_ok=True)
                tmp = folder / f".{digest}.{os.getpid()}.{threading.get_ident()}.tmp"
                try:
                    tmp.write_bytes(raw)
                    os.replace(tmp, target)
                finally:
                    if tmp.exists():
                        try:
                            tmp.unlink()
                        except OSError:
                            pass
                if self._approx_bytes is None:
                    self._approx_bytes = self.stats().total_bytes
                else:
                    self._approx_bytes += len(raw)
                self._writes_since_enforce += 1
                if self._approx_bytes > self.max_bytes or self._writes_since_enforce >= 20:
                    self._enforce_limit_unlocked()
                    self._writes_since_enforce = 0
            return target
        finally:
            if wait_event is None:
                with self._lock:
                    ev = self._inflight.pop(inflight_key, None)
                    if ev is not None:
                        ev.set()

    def stats(self) -> CacheStats:
        count = 0
        total = 0
        for folder in (self.thumbs_dir, self.full_dir):
            if not folder.is_dir():
                continue
            for entry in folder.iterdir():
                if entry.is_file() and not entry.name.startswith("."):
                    try:
                        total += entry.stat().st_size
                        count += 1
                    except OSError:
                        pass
        return CacheStats(file_count=count, total_bytes=total)

    def clear(self) -> int:
        removed = 0
        with self._lock:
            for folder in (self.thumbs_dir, self.full_dir):
                if not folder.is_dir():
                    continue
                for entry in folder.iterdir():
                    if entry.is_file():
                        try:
                            entry.unlink()
                            removed += 1
                        except OSError:
                            pass
        return removed

    def _enforce_limit_unlocked(self):
        entries = []
        total = 0
        for folder in (self.thumbs_dir, self.full_dir):
            if not folder.is_dir():
                continue
            for entry in folder.iterdir():
                if not entry.is_file() or entry.name.startswith("."):
                    continue
                try:
                    st = entry.stat()
                    total += st.st_size
                    entries.append((st.st_mtime, st.st_size, entry))
                except OSError:
                    pass
        if total <= self.max_bytes:
            self._approx_bytes = total
            return
        # Evict oldest-accessed files first until under 85% of budget.
        entries.sort(key=lambda item: item[0])
        goal = int(self.max_bytes * 0.85)
        for _mtime, size, path in entries:
            if total <= goal:
                break
            try:
                path.unlink()
                total -= size
            except OSError:
                pass
        self._approx_bytes = max(0, total)

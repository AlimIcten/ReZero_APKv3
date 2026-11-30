"""GitHub Releases app-update checker and verified APK downloader.

Checks ``releases/latest`` at most once per configured interval (default 24h)
unless explicitly forced, caches ETag + release metadata in an atomic StateFile,
verifies downloaded APKs against ``SHA256SUMS.txt`` when published, and cleans
up stale APK downloads so app cache never grows unbounded.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import urlparse

from .state_file import StateFile
from .tls import create_verified_context

DEFAULT_GITHUB_REPO = "AlimIcten/ReZero_APKv3"
DEFAULT_CHECK_INTERVAL_SECONDS = 24 * 3600
APP_UPDATE_STATE_SCHEMA = 1
_DOWNLOAD_CHUNK_BYTES = 64 * 1024
_MAX_APK_BYTES = 250 * 1024 * 1024  # 250 MiB safety ceiling
_MAX_SUMS_BYTES = 256 * 1024

_ALLOWED_GITHUB_HOSTS = frozenset({
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
})

_VERSION_PART_RE = re.compile(r"\d+")
_SHA256_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")


@dataclass(frozen=True)
class ReleaseInfo:
    """Normalized metadata for a published GitHub Release."""

    tag_name: str
    version: str
    name: str
    body: str
    html_url: str
    published_at: str = ""
    apk_url: str = ""
    apk_name: str = ""
    apk_size: int = 0
    sha256_url: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "tag_name": self.tag_name,
            "version": self.version,
            "name": self.name,
            "body": self.body,
            "html_url": self.html_url,
            "published_at": self.published_at,
            "apk_url": self.apk_url,
            "apk_name": self.apk_name,
            "apk_size": int(self.apk_size or 0),
            "sha256_url": self.sha256_url,
        }

    @classmethod
    def from_dict(cls, data: object) -> Optional["ReleaseInfo"]:
        if not isinstance(data, dict):
            return None
        version = str(data.get("version") or "").strip()
        tag_name = str(data.get("tag_name") or version).strip()
        html_url = str(data.get("html_url") or "").strip()
        if not version or not html_url:
            return None
        try:
            apk_size = max(0, int(data.get("apk_size") or 0))
        except (TypeError, ValueError):
            apk_size = 0
        return cls(
            tag_name=tag_name,
            version=version,
            name=str(data.get("name") or tag_name).strip(),
            body=str(data.get("body") or "").strip(),
            html_url=html_url,
            published_at=str(data.get("published_at") or "").strip(),
            apk_url=str(data.get("apk_url") or "").strip(),
            apk_name=str(data.get("apk_name") or "").strip(),
            apk_size=apk_size,
            sha256_url=str(data.get("sha256_url") or "").strip(),
        )


@dataclass(frozen=True)
class UpdateCheckResult:
    """Outcome of a scheduled or manual app-update check."""

    update_available: bool
    current_version: str
    release: Optional[ReleaseInfo] = None
    checked_network: bool = False
    dismissed: bool = False
    error: str = ""


def normalize_version_string(raw: str) -> str:
    text = str(raw or "").strip()
    if text.lower().startswith("v"):
        text = text[1:].strip()
    return text


def parse_version(raw: str) -> Tuple[int, ...]:
    """Parse a semantic version or tag like ``v1.2.0`` into an integer tuple."""
    clean = normalize_version_string(raw)
    if not clean:
        return ()
    core = clean.split("-", 1)[0].split("+", 1)[0]
    parts = [int(m.group(0)) for m in _VERSION_PART_RE.finditer(core)]
    return tuple(parts)


def is_newer_version(latest: str, current: str) -> bool:
    """Return True when ``latest`` is strictly newer than ``current``."""
    latest_parts = parse_version(latest)
    current_parts = parse_version(current)
    if not latest_parts or not current_parts:
        return False
    width = max(len(latest_parts), len(current_parts))
    a = latest_parts + (0,) * (width - len(latest_parts))
    b = current_parts + (0,) * (width - len(current_parts))
    return a > b


def validate_github_url(url: str) -> str:
    """Ensure update URLs are strictly HTTPS on trusted GitHub hosts."""
    text = str(url or "").strip()
    if not text:
        raise ValueError("Boş güncelleme bağlantısı.")
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise ValueError("Yalnızca HTTPS GitHub bağlantıları desteklenir.")
    if host not in _ALLOWED_GITHUB_HOSTS and not host.endswith(".githubusercontent.com"):
        raise ValueError(f"Güvenilmeyen güncelleme sunucusu: {host}")
    return text


def parse_sha256_sums(content: str, target_filename: str = "") -> Optional[str]:
    """Extract lowercase SHA-256 hex digest from a ``SHA256SUMS.txt`` payload."""
    target_base = Path(target_filename).name.lower() if target_filename else ""
    fallback_hash: Optional[str] = None
    for line in str(content or "").splitlines():
        m = _SHA256_LINE_RE.match(line.strip())
        if not m:
            continue
        digest = m.group(1).lower()
        name = Path(m.group(2).strip()).name.lower()
        if target_base and name == target_base:
            return digest
        if fallback_hash is None and name.endswith(".apk"):
            fallback_hash = digest
    return fallback_hash


def parse_release_payload(payload: dict) -> Optional[ReleaseInfo]:
    """Convert GitHub Releases API JSON into a validated ``ReleaseInfo``."""
    if not isinstance(payload, dict):
        return None
    if payload.get("draft") or payload.get("prerelease"):
        return None
    tag_name = str(payload.get("tag_name") or "").strip()
    version = normalize_version_string(tag_name)
    html_url = str(payload.get("html_url") or "").strip()
    if not version or not parse_version(version) or not html_url:
        return None
    validate_github_url(html_url)

    apk_url = ""
    apk_name = ""
    apk_size = 0
    sha256_url = ""

    assets = payload.get("assets")
    if isinstance(assets, list):
        apk_candidates = []
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "").strip()
            dl_url = str(asset.get("browser_download_url") or "").strip()
            if not name or not dl_url:
                continue
            try:
                validate_github_url(dl_url)
            except ValueError:
                continue
            lower = name.lower()
            if lower.endswith(".apk"):
                size_val = int(asset.get("size") or 0) if str(asset.get("size") or "0").isdigit() else 0
                score = 0
                if "arm64" in lower:
                    score += 2
                if "emt" in lower:
                    score += 1
                apk_candidates.append((score, dl_url, name, size_val))
            elif lower in ("sha256sums.txt", "sha256sums", "checksums.txt"):
                sha256_url = dl_url

        if apk_candidates:
            apk_candidates.sort(key=lambda item: item[0], reverse=True)
            _, apk_url, apk_name, apk_size = apk_candidates[0]

    return ReleaseInfo(
        tag_name=tag_name,
        version=version,
        name=str(payload.get("name") or tag_name).strip(),
        body=str(payload.get("body") or "").strip(),
        html_url=html_url,
        published_at=str(payload.get("published_at") or "").strip(),
        apk_url=apk_url,
        apk_name=apk_name,
        apk_size=apk_size,
        sha256_url=sha256_url,
    )


def _default_state() -> dict:
    return {
        "schema_version": APP_UPDATE_STATE_SCHEMA,
        "last_check_ts": 0,
        "etag": "",
        "dismissed_version": "",
        "latest_release": None,
    }


def _validate_state(data: dict) -> None:
    if not isinstance(data, dict):
        raise ValueError("Güncelleme durumu sözlük olmalıdır.")
    if data.get("schema_version") != APP_UPDATE_STATE_SCHEMA:
        raise ValueError("Desteklenmeyen güncelleme durumu şeması.")
    ts = data.get("last_check_ts")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or ts < 0:
        raise ValueError("Geçersiz son kontrol zamanı.")
    if not isinstance(data.get("etag", ""), str):
        raise ValueError("Geçersiz ETag değeri.")
    if not isinstance(data.get("dismissed_version", ""), str):
        raise ValueError("Geçersiz atlanan sürüm değeri.")
    rel = data.get("latest_release")
    if rel is not None and not isinstance(rel, dict):
        raise ValueError("Geçersiz sürüm kaydı.")


def _sanitize_apk_filename(name: str, version: str = "") -> str:
    raw = Path(str(name or "")).name.strip()
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", raw)
    clean = re.sub(r"\.{2,}", ".", clean).strip("._")
    if not clean or not clean.lower().endswith(".apk"):
        ver_slug = re.sub(r"[^A-Za-z0-9._-]+", "_", normalize_version_string(version) or "latest")
        clean = f"EMT_Translator-{ver_slug}.apk"
    return clean


class _SafeGitHubRedirectHandler(urllib_request.HTTPRedirectHandler):
    """Validate every redirect hop stays on HTTPS trusted GitHub hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_github_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class AppUpdateManager:
    """Manages periodic GitHub Releases update checks and verified APK downloads."""

    def __init__(
        self,
        directory: Path,
        *,
        repo: str = DEFAULT_GITHUB_REPO,
        check_interval_seconds: int = DEFAULT_CHECK_INTERVAL_SECONDS,
    ):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "app_update_state.json"
        self.repo = str(repo or DEFAULT_GITHUB_REPO).strip().strip("/")
        self.check_interval_seconds = max(60, int(check_interval_seconds))
        self._state = StateFile(self.path, _default_state, _validate_state)

    @property
    def latest_api_url(self) -> str:
        return f"https://api.github.com/repos/{self.repo}/releases/latest"

    @property
    def releases_web_url(self) -> str:
        return f"https://github.com/{self.repo}/releases/latest"

    def _read_state(self) -> dict:
        try:
            return self._state.read()
        except Exception:
            return _default_state()

    def should_check(self, now: Optional[float] = None) -> bool:
        now_ts = time.time() if now is None else float(now)
        data = self._read_state()
        last_ts = float(data.get("last_check_ts") or 0)
        if last_ts <= 0:
            return True
        if now_ts < last_ts:
            # System clock jumped backward; allow a fresh check.
            return True
        return (now_ts - last_ts) >= self.check_interval_seconds

    def get_last_check_ts(self) -> float:
        return float(self._read_state().get("last_check_ts") or 0)

    def dismiss_version(self, version: str) -> None:
        clean = normalize_version_string(version)
        if not clean:
            return

        def mutate(data: dict):
            data["dismissed_version"] = clean
            return clean

        self._state.update(mutate)

    def clear_dismissed(self) -> None:
        def mutate(data: dict):
            data["dismissed_version"] = ""
            return ""

        self._state.update(mutate)

    def get_cached_result(self, current_version: str) -> UpdateCheckResult:
        data = self._read_state()
        rel = ReleaseInfo.from_dict(data.get("latest_release"))
        dismissed_ver = normalize_version_string(str(data.get("dismissed_version") or ""))
        if rel is None:
            return UpdateCheckResult(
                update_available=False,
                current_version=normalize_version_string(current_version),
                release=None,
                checked_network=False,
            )
        newer = is_newer_version(rel.version, current_version)
        is_dismissed = bool(newer and dismissed_ver and parse_version(dismissed_ver) == parse_version(rel.version))
        return UpdateCheckResult(
            update_available=newer,
            current_version=normalize_version_string(current_version),
            release=rel,
            checked_network=False,
            dismissed=is_dismissed,
        )

    def _build_opener(self, opener=None):
        if opener is not None:
            return opener
        ctx = create_verified_context()
        return urllib_request.build_opener(
            urllib_request.HTTPSHandler(context=ctx),
            _SafeGitHubRedirectHandler(),
        )

    def check_for_update(
        self,
        current_version: str,
        *,
        force: bool = False,
        timeout: float = 12.0,
        now: Optional[float] = None,
        opener=None,
    ) -> UpdateCheckResult:
        """Check GitHub Releases for a newer version, respecting the 24h interval."""
        cur_clean = normalize_version_string(current_version)
        now_ts = time.time() if now is None else float(now)

        if not force and not self.should_check(now=now_ts):
            return self.get_cached_result(cur_clean)

        state_before = self._read_state()
        etag = str(state_before.get("etag") or "").strip()
        dismissed_ver = normalize_version_string(str(state_before.get("dismissed_version") or ""))

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"EMT-Translator/{cur_clean or '1.0'}",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if etag and not force:
            headers["If-None-Match"] = etag

        req = urllib_request.Request(self.latest_api_url, headers=headers, method="GET")
        http_opener = self._build_opener(opener)

        try:
            with http_opener.open(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                resp_etag = str(resp.headers.get("ETag") or "").strip()
                raw = resp.read(512 * 1024)
            if status == 304:
                self._record_check(now_ts=now_ts, etag=etag, release=None, keep_existing_release=True)
                cached = self.get_cached_result(cur_clean)
                return UpdateCheckResult(
                    update_available=cached.update_available,
                    current_version=cur_clean,
                    release=cached.release,
                    checked_network=True,
                    dismissed=cached.dismissed,
                )
            payload = json.loads(raw.decode("utf-8", errors="replace"))
            rel = parse_release_payload(payload)
            if rel is None:
                self._record_check(now_ts=now_ts, etag=resp_etag or etag, release=None, keep_existing_release=False)
                return UpdateCheckResult(
                    update_available=False,
                    current_version=cur_clean,
                    release=None,
                    checked_network=True,
                )
            self._record_check(now_ts=now_ts, etag=resp_etag, release=rel, keep_existing_release=False)
            newer = is_newer_version(rel.version, cur_clean)
            is_dismissed = bool(
                (not force)
                and newer
                and dismissed_ver
                and parse_version(dismissed_ver) == parse_version(rel.version)
            )
            return UpdateCheckResult(
                update_available=newer,
                current_version=cur_clean,
                release=rel,
                checked_network=True,
                dismissed=is_dismissed,
            )
        except urllib_error.HTTPError as exc:
            code = int(getattr(exc, "code", 0) or 0)
            try:
                exc.close()
            except Exception:
                pass
            if code == 304:
                self._record_check(now_ts=now_ts, etag=etag, release=None, keep_existing_release=True)
                cached = self.get_cached_result(cur_clean)
                return UpdateCheckResult(
                    update_available=cached.update_available,
                    current_version=cur_clean,
                    release=cached.release,
                    checked_network=True,
                    dismissed=cached.dismissed,
                )
            if code == 404:
                msg = "Yayınlanmış sürüm bulunamadı veya depo henüz herkese açık değil (HTTP 404)."
            elif code == 403:
                msg = "GitHub API istek limiti aşıldı; daha sonra tekrar deneyin (HTTP 403)."
            else:
                msg = f"GitHub güncelleme kontrolü başarısız (HTTP {code})."
            return UpdateCheckResult(
                update_available=False,
                current_version=cur_clean,
                release=ReleaseInfo.from_dict(state_before.get("latest_release")),
                checked_network=True,
                error=msg,
            )
        except Exception as exc:
            return UpdateCheckResult(
                update_available=False,
                current_version=cur_clean,
                release=ReleaseInfo.from_dict(state_before.get("latest_release")),
                checked_network=True,
                error=f"Güncelleme kontrolü başarısız: {exc}",
            )

    def _record_check(
        self,
        *,
        now_ts: float,
        etag: str,
        release: Optional[ReleaseInfo],
        keep_existing_release: bool,
    ) -> None:
        def mutate(data: dict):
            data["last_check_ts"] = int(now_ts)
            if etag:
                data["etag"] = etag
            if not keep_existing_release:
                data["latest_release"] = release.to_dict() if release is not None else None
            return True

        self._state.update(mutate)

    def download_apk(
        self,
        release: ReleaseInfo,
        dest_dir: Path,
        *,
        progress_callback: Optional[Callable[[int, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        timeout: float = 30.0,
        opener=None,
    ) -> Tuple[Path, bool]:
        """Download and verify a release APK into ``dest_dir``.

        Returns ``(apk_path, sha256_verified)``.
        """
        if not release.apk_url:
            raise ValueError("Bu sürümde doğrudan indirilebilir APK dosyası bulunamadı.")
        apk_url = validate_github_url(release.apk_url)
        http_opener = self._build_opener(opener)

        expected_sha256: Optional[str] = None
        if release.sha256_url:
            try:
                sums_url = validate_github_url(release.sha256_url)
                sums_req = urllib_request.Request(
                    sums_url,
                    headers={"User-Agent": f"EMT-Translator/{release.version}"},
                    method="GET",
                )
                with http_opener.open(sums_req, timeout=min(timeout, 15.0)) as sums_resp:
                    sums_raw = sums_resp.read(_MAX_SUMS_BYTES)
                expected_sha256 = parse_sha256_sums(
                    sums_raw.decode("utf-8", errors="replace"),
                    target_filename=release.apk_name,
                )
            except Exception:
                expected_sha256 = None

        dest_root = Path(dest_dir)
        dest_root.mkdir(parents=True, exist_ok=True)
        clean_name = _sanitize_apk_filename(release.apk_name, release.version)
        final_path = dest_root / clean_name
        tmp_path = dest_root / f".{os.getpid()}.{threading.get_ident()}.{clean_name}.part"

        apk_req = urllib_request.Request(
            apk_url,
            headers={
                "Accept": "application/octet-stream",
                "User-Agent": f"EMT-Translator/{release.version}",
            },
            method="GET",
        )

        hasher = hashlib.sha256()
        downloaded = 0
        total_bytes = max(0, int(release.apk_size or 0))
        first_magic = b""

        try:
            with http_opener.open(apk_req, timeout=timeout) as resp:
                hdr_len = resp.headers.get("Content-Length")
                if hdr_len and str(hdr_len).isdigit():
                    total_bytes = max(total_bytes, int(hdr_len))
                with open(tmp_path, "wb") as handle:
                    while True:
                        if callable(cancel_check) and cancel_check():
                            raise InterruptedError("İndirme iptal edildi.")
                        chunk = resp.read(_DOWNLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        if len(first_magic) < 4:
                            first_magic += chunk[: 4 - len(first_magic)]
                        downloaded += len(chunk)
                        if downloaded > _MAX_APK_BYTES:
                            raise ValueError("İndirilen APK dosyası beklenenden büyük.")
                        hasher.update(chunk)
                        handle.write(chunk)
                        if callable(progress_callback):
                            progress_callback(downloaded, total_bytes)
                    handle.flush()
                    try:
                        os.fsync(handle.fileno())
                    except OSError:
                        pass

            if downloaded <= 0 or first_magic[:4] != b"PK\x03\x04":
                raise ValueError("İndirilen dosya geçerli bir APK paketi değil.")

            sha_verified = False
            if expected_sha256:
                actual = hasher.hexdigest().lower()
                if actual != expected_sha256.lower():
                    raise ValueError(
                        "APK SHA-256 doğrulaması başarısız! Dosya bozuk veya eksik inmiş olabilir."
                    )
                sha_verified = True

            os.replace(tmp_path, final_path)
            self._cleanup_old_apks(dest_root, keep_name=final_path.name)
            return final_path, sha_verified
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    @staticmethod
    def _cleanup_old_apks(dest_root: Path, *, keep_name: str) -> None:
        try:
            for entry in dest_root.iterdir():
                if (
                    entry.is_file()
                    and entry.name != keep_name
                    and (entry.suffix.lower() == ".apk" or entry.name.endswith(".part"))
                ):
                    try:
                        entry.unlink()
                    except OSError:
                        pass
        except OSError:
            pass

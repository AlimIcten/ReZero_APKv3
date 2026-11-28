"""Stage and publish legacy Android data into app-private storage.

The live directory appears with one rename; old bulk files remain a rollback
copy. Only the legacy secret is removed, after a verified encrypted save.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
from contextlib import contextmanager

from .exceptions import ConfigValidationError, SecretStorageError
from .secret_store import _decode_secret, load_android_secret

try:
    import fcntl
except ImportError:
    fcntl = None

STORAGE_DIRECTORY = "emt-data"
MARKER = ".storage-v1.json"
LOCK_TIMEOUT = 5.0
SECRET_FILENAME = "gemini_api_key.enc"


@contextmanager
def _migration_lock(parent):
    if fcntl is None:
        raise ConfigValidationError("Depolama geçişi için dosya kilidi kullanılamıyor.")
    parent.mkdir(parents=True, exist_ok=True)
    with (parent / ".emt-storage.lock").open("a+b") as lock:
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ConfigValidationError("Depolama geçişi başka bir işlemde sürüyor.") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.digest()


def _copy_verified(source, target):
    if source.is_symlink():
        raise ConfigValidationError("Depolama geçişinde sembolik bağlantı bulundu; eski veri korundu.")
    if source.is_dir():
        if target.exists() and not target.is_dir():
            raise ConfigValidationError("Eski depolama köklerinde çakışan dosyalar var; veriler korundu.")
        target.mkdir(mode=0o700, exist_ok=True)
        for child in sorted(source.iterdir()):
            # Runtime lock files are recreated in the new root.
            if child.name.endswith(".lock"):
                continue
            _copy_verified(child, target / child.name)
        return
    if not source.is_file():
        raise ConfigValidationError("Depolama geçişinde desteklenmeyen dosya bulundu.")
    before = _digest(source)
    if target.exists():
        if not target.is_file() or _digest(target) != before:
            raise ConfigValidationError("Eski depolama köklerinde çakışan dosyalar var; veriler korundu.")
        return
    with source.open("rb") as src, target.open("xb") as dst:
        os.fchmod(dst.fileno(), 0o600)
        shutil.copyfileobj(src, dst)
        dst.flush()
        os.fsync(dst.fileno())
    if before != _digest(target) or before != _digest(source):
        raise ConfigValidationError("Depolama geçişinde dosya değişti veya kopya doğrulanamadı.")


def _legacy_items(root):
    if root is None or not root.exists():
        return []
    return sorted(
        child for child in root.iterdir()
        if child.name in {"checkpoints", "output", "logs", SECRET_FILENAME, ".api-budget.json",
                          "chapter_titles_cache.json.identity-v1.backup"}
        or (not child.name.startswith(".") and child.suffix == ".json")
    )


def _sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _cleanup_legacy_secret(legacy, live):
    if legacy is None:
        return
    source = legacy / SECRET_FILENAME
    if not source.exists() or source.is_symlink():
        return
    try:
        original = source.read_bytes()
        # Never erase an unknown, unreadable or newer legacy key.
        if _decode_secret(original.decode("utf-8")) != load_android_secret(live):
            return
        _sync_directory(live)
        if source.read_bytes() == original:
            source.unlink()
            _sync_directory(legacy)
    except (OSError, UnicodeError, SecretStorageError):
        # A published private copy remains authoritative; cleanup is retried.
        return


def prepare_android_storage(private_parent: Path, legacy_root: Path = None) -> Path:
    """Migrate once under an interprocess lock; failures never use a partial tree."""
    private_parent = Path(private_parent)
    legacy_root = Path(legacy_root) if legacy_root is not None else None
    live = private_parent / STORAGE_DIRECTORY
    staging = private_parent / ".emt-data.pending"
    with _migration_lock(private_parent):
        try:
            roots = {"internal": private_parent}
            if legacy_root is not None and legacy_root != private_parent:
                roots["external"] = legacy_root
            if live.is_symlink():
                raise ValueError("invalid private storage")
            if live.exists():
                if not live.is_dir():
                    raise ValueError("invalid private storage")
                marker = json.loads((live / MARKER).read_text(encoding="utf-8"))
                origins = marker.get("origins", [])
                if marker.get("version") != 1 or not isinstance(origins, list) or any(
                    origin not in ("internal", "external") for origin in origins
                ):
                    raise ValueError("invalid storage version")
                for origin in origins:
                    _cleanup_legacy_secret(roots.get(origin), live)
                return live

            sources = {origin: root for origin, root in roots.items() if _legacy_items(root)}
            if legacy_root is None and not sources:
                # Old versions sometimes fell back to getFilesDir(). If there
                # is no evidence of that, do not mistake an unmounted external
                # volume for an empty history and publish a fresh data tree.
                raise ConfigValidationError(
                    "İlk depolama geçişi için eski depolamaya erişilemiyor. "
                    "Depolama bağlandıktan sonra yeniden deneyin."
                )

            if staging.is_symlink():
                raise ValueError("invalid staging directory")
            if staging.exists():
                shutil.rmtree(staging)
            staging.mkdir(mode=0o700)
            for root in sources.values():
                for source in _legacy_items(root):
                    # Preserve locked/restored secrets too. Config loading reports
                    # the error; the UI can still save a replacement key. B64 is
                    # upgraded by load_android_secret before it is returned.
                    _copy_verified(source, staging / source.name)
            marker_path = staging / MARKER
            with marker_path.open("x", encoding="utf-8") as stream:
                json.dump({"version": 1, "origins": list(sources)}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            # Persist child directory entries before publishing their parent.
            for directory, _, _ in os.walk(staging, topdown=False):
                _sync_directory(Path(directory))
            os.replace(staging, live)
            _sync_directory(private_parent)
            for root in sources.values():
                _cleanup_legacy_secret(root, live)
            return live
        except (ConfigValidationError, SecretStorageError):
            raise
        except Exception:
            raise ConfigValidationError(
                "Özel depolama geçişi tamamlanamadı; eski dosyalar korundu. "
                "Boş alanı ve depolama erişimini kontrol edip yeniden deneyin."
            ) from None

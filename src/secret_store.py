"""Platforma göre API anahtarı saklama yardımcıları."""

import base64
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from .exceptions import SecretStorageError

try:
    import fcntl
except ImportError:
    fcntl = None

ANDROID_ALIAS = "EMTTranslatorGeminiKey"
LOCK_TIMEOUT = 5.0


@contextmanager
def _secret_lock(directory):
    if fcntl is None:
        raise SecretStorageError("Güvenli anahtar dosyası kilidi kullanılamıyor.")
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".gemini_api_key.enc.lock").open("a+b") as lock:
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise SecretStorageError("API anahtarı başka bir işlem tarafından kullanılıyor.") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _use_chaquopy() -> bool:
    try:
        import jnius  # noqa: F401
        return False
    except ImportError:
        return True


def _to_java_bytes(data: bytes):
    return bytes(data) if _use_chaquopy() else list(data)


def _android_cipher(mode: int, nonce: Optional[bytes] = None):
    try:
        from jnius import autoclass, cast
        use_chaquopy = False
    except ImportError:
        from java import jclass as autoclass
        cast = lambda _iface, obj: obj
        use_chaquopy = True

    KeyStore = autoclass("java.security.KeyStore")
    Cipher = autoclass("javax.crypto.Cipher")
    GCMParameterSpec = autoclass("javax.crypto.spec.GCMParameterSpec")
    key_store = KeyStore.getInstance("AndroidKeyStore")
    key_store.load(None)
    key = key_store.getKey(ANDROID_ALIAS, None)
    if key is None:
        if mode == 2:
            raise SecretStorageError("Keystore anahtarı bulunamadı; API anahtarını yeniden girin.")
        KeyGenerator = autoclass("javax.crypto.KeyGenerator")
        KeyGenBuilder = autoclass("android.security.keystore.KeyGenParameterSpec$Builder")
        KeyProperties = autoclass("android.security.keystore.KeyProperties")
        spec = (
            KeyGenBuilder(
                ANDROID_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT,
            )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .build()
        )
        generator = KeyGenerator.getInstance(
            KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore"
        )
        generator.init(spec)
        key = generator.generateKey()

    key = cast("java.security.Key", key)
    cipher = Cipher.getInstance("AES/GCM/NoPadding")
    if mode == 2:  # DECRYPT_MODE
        iv_arg = bytes(nonce) if use_chaquopy else list(nonce)
        cipher.init(mode, key, GCMParameterSpec(128, iv_arg))
    else:          # ENCRYPT_MODE
        cipher.init(mode, key)
    return cipher


def _atomic_write_text(target: Path, content: str, validate=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if validate is not None:
            validate(Path(temp_name).read_text(encoding="utf-8"))
        os.replace(temp_name, target)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def save_android_secret(internal_dir: Path, value: str) -> bool:
    """Yalnız Keystore şifrelemesiyle kaydet; eski dosyayı hata halinde koru."""
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        with _secret_lock(internal_dir):
            _save_android_secret_unlocked(internal_dir, value.strip())
        return True
    except Exception:
        return False


def _save_android_secret_unlocked(internal_dir, clean_val):
    cipher = _android_cipher(1)
    raw_bytes = _to_java_bytes(clean_val.encode("utf-8"))
    encrypted = bytes([(b + 256) % 256 for b in cipher.doFinal(raw_bytes)])
    nonce = bytes([(b + 256) % 256 for b in cipher.getIV()])
    payload = "ENC:" + base64.b64encode(nonce + encrypted).decode("ascii")

    def verify(content):
        if _decode_secret(content, allow_legacy=False) != clean_val:
            raise SecretStorageError("Şifreli API anahtarı doğrulanamadı.")

    _atomic_write_text(internal_dir / "gemini_api_key.enc", payload, verify)


def _decode_secret(content: str, *, allow_legacy: bool = True) -> str:
    """Eski B64 yalnız geçiş için okunur; yeni kayıt daima ENC'dir."""
    try:
        content = content.strip()
        if allow_legacy and content.startswith("B64:"):
            plain = base64.b64decode(content[4:], validate=True).decode("utf-8")
        else:
            raw_b64 = content[4:] if content.startswith("ENC:") else content
            raw = base64.b64decode(raw_b64, validate=True)
            if len(raw) < 28:  # 12-byte nonce + 16-byte GCM tag
                raise ValueError("invalid encrypted payload")
            plain_signed = _android_cipher(2, raw[:12]).doFinal(_to_java_bytes(raw[12:]))
            plain = bytes((b + 256) % 256 for b in plain_signed).decode("utf-8")
        if not plain.strip():
            raise ValueError("empty secret")
        return plain.strip()
    except Exception:
        raise SecretStorageError(
            "API anahtarı açılamadı. Keystore kilitli, anahtar eksik veya kayıt bozuk olabilir; "
            "kaydedilmiş dosya korundu. Gerekirse API anahtarını yeniden girin."
        ) from None


def load_android_secret(internal_dir: Path) -> Optional[str]:
    try:
        with _secret_lock(internal_dir):
            target = internal_dir / "gemini_api_key.enc"
            if not target.exists():
                return None
            content = target.read_text(encoding="utf-8")
            value = _decode_secret(content)
            if content.strip().startswith("B64:"):
                try:
                    _save_android_secret_unlocked(internal_dir, value)
                except Exception:
                    raise SecretStorageError("Eski API anahtarı Keystore'a taşınamadı; eski kayıt korundu.") from None
            return value
    except (OSError, UnicodeError):
        raise SecretStorageError("Kayıtlı API anahtarı okunamadı; dosya korundu.") from None

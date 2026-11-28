"""
EMT Translator - Checkpoint (İlerleme Kaydı) Yöneticisi
Çevirilerin durumunu diske JSON olarak kaydeder ve kesinti durumunda devam edilmesini sağlar.
"""

import errno
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import fcntl
except ImportError:
    fcntl = None

from .exceptions import CheckpointConflictError, CheckpointCorruptedError, CheckpointError
from .chapter_identity import normalize_chapter_key, resolve_legacy_key, split_chapter_id, legacy_chapter_key
from .logger import get_logger

logger = get_logger()



@dataclass
class CheckpointSummary:
    """Paragraf metinlerini belleğe yüklemeden hızlı listeleme sağlayan hafif özet sınıfı."""
    chapter_id: str
    chapter_title: str = ""
    translated_chapter_title: str = ""
    arc_title: str = ""
    arc_number: int = 0
    total_paragraphs: int = 0
    current_index: int = 0
    status: str = "pending"
    source_type: str = "syosetu"
    updated_at: str = ""
    created_at: str = ""
    total_tokens: int = 0
    title_status: str = "pending"
    arc_title_status: str = "not_required"
    text_status: str = "pending"
    epub_status: str = "pending"
    export_status: str = "pending"
    chapter_key: str = ''

    @property
    def progress_percent(self) -> float:
        if self.total_paragraphs == 0:
            return 0.0
        return (self.current_index / self.total_paragraphs) * 100.0

    @property
    def is_complete(self) -> bool:
        return self.status == "completed"


@dataclass
class TranslationState:
    """Tek bir bölümün çeviri ve içerik durumu."""
    chapter_id: str                              # Örn: 'arc7_chapter1' veya '1'
    schema_version: int = 4
    chapter_title: str = ""                      # Orijinal başlık
    translated_chapter_title: str = ""           # Türkçe başlık
    arc_title: str = ""                          # Orijinal Arc başlığı
    arc_number: int = 0                          # Arc numarası

    total_paragraphs: int = 0                    # Toplam paragraf sayısı
    original_paragraphs: List[str] = field(default_factory=list)
    translated_paragraphs: List[str] = field(default_factory=list)

    current_index: int = 0                       # İşlenen son paragraf indeksi
    status: str = "pending"                      # pending, in_progress, completed, failed, interrupted

    source_url: str = ""
    source_type: str = "syosetu"                 # "syosetu" veya "wct"
    credits: List[str] = field(default_factory=list)
    translator_notes: List[str] = field(default_factory=list)

    created_at: str = ""
    updated_at: str = ""
    completed_at: str = ""

    total_duration: float = 0.0
    api_calls: int = 0
    total_tokens: int = 0
    models_used: List[str] = field(default_factory=list)
    title_status: str = "pending"
    arc_title_status: str = "not_required"
    text_status: str = "pending"
    epub_status: str = "pending"
    export_status: str = "pending"
    chapter_key: str = ''

    @property
    def progress_percent(self) -> float:
        if self.total_paragraphs == 0:
            return 0.0
        return (self.current_index / self.total_paragraphs) * 100.0

    @property
    def is_complete(self) -> bool:
        return self.status == "completed"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TranslationState":
        if not isinstance(data, dict):
            raise CheckpointCorruptedError("Checkpoint kökü JSON nesnesi olmalı")

        raw_version = data.get("schema_version", 1)
        if type(raw_version) is not int or raw_version < 1 or raw_version > cls.schema_version:
            raise CheckpointCorruptedError(
                f"Desteklenmeyen checkpoint schema sürümü: {raw_version}"
            )

        field_names = {field.name for field in cls.__dataclass_fields__.values()}
        migrated = {key: value for key, value in data.items() if key in field_names}
        migrated["schema_version"] = cls.schema_version
        migrated.setdefault("original_paragraphs", [])
        if not isinstance(migrated["original_paragraphs"], list):
            raise CheckpointCorruptedError("Kaynak paragraflar liste olmalı")
        migrated.setdefault("total_paragraphs", len(migrated["original_paragraphs"]))
        total = migrated["total_paragraphs"]
        if type(total) is not int or total < 0 or total != len(migrated["original_paragraphs"]):
            raise CheckpointCorruptedError("Checkpoint paragraf sayısı geçersiz")
        migrated.setdefault("translated_paragraphs", [""] * total)
        migrated.setdefault("status", "pending")
        migrated.setdefault("source_type", "syosetu")
        migrated.setdefault("credits", [])
        migrated.setdefault("translator_notes", [])
        migrated.setdefault("models_used", [])
        migrated.setdefault("created_at", "")
        migrated.setdefault("updated_at", "")
        migrated.setdefault("completed_at", "")
        migrated.setdefault("chapter_title", "")
        migrated.setdefault("translated_chapter_title", "")
        migrated.setdefault("arc_title", "")
        migrated.setdefault("arc_number", 0)
        migrated.setdefault("current_index", 0)
        migrated.setdefault("source_url", "")
        migrated.setdefault("total_duration", 0.0)
        migrated.setdefault("api_calls", 0)
        migrated.setdefault("total_tokens", 0)
        if raw_version < 3:
            # Eski dosya okurken değiştirilmez; ilk yazımda eski şema yedeklenir.
            title = migrated['translated_chapter_title']
            valid_title = isinstance(title, str) and bool(title.strip()) and not re.search(r'[぀-ゟ゠-ヿ㐀-䶿一-鿿]', title)
            migrated['title_status'] = ('completed' if valid_title else
                                        'pending' if migrated['chapter_title'] else 'not_required')
            arc_title = migrated['arc_title']
            arc_required = migrated['source_type'] == 'syosetu' and bool(arc_title)
            migrated['arc_title_status'] = ('not_required' if not arc_required else
                                            'pending' if re.search(r'[぀-ゟ゠-ヿ㐀-䶿一-鿿]', str(arc_title)) else 'completed')
            translated = migrated['translated_paragraphs']
            original = migrated['original_paragraphs']
            text_done = (isinstance(translated, list) and len(translated) == total
                         and all(isinstance(o, str) and isinstance(t, str)
                                 and (not o.strip() or bool(t.strip()))
                                 for o, t in zip(original, translated)))
            migrated['text_status'] = 'completed' if text_done else 'pending'
            migrated['epub_status'] = 'completed' if migrated['status'] == 'completed' or migrated['completed_at'] else 'pending'
            # Eski kayıtta Android aktarımının ayrı kanıtı yoktur.
            migrated['export_status'] = 'pending'
            if migrated['status'] == 'completed' and (
                    migrated['title_status'] == 'pending' or migrated['arc_title_status'] == 'pending'):
                migrated['status'] = 'failed'
        if raw_version < 4:
            identity = split_chapter_id(migrated.get('chapter_id', ''))
            if identity:
                if not migrated['arc_number']:
                    migrated['arc_number'] = identity[0]
                migrated['chapter_key'] = resolve_legacy_key(
                    identity[1], migrated['chapter_title'], migrated['source_url'])
        state = cls(**migrated)
        state._loaded_schema_version = raw_version
        return state


class CheckpointManager:
    """Bölüm bazlı JSON kayıt ve geri yükleme yöneticisi."""

    INDEX_FILENAME = "_metadata_index.json"
    LOCK_FILENAME = ".checkpoint.lock"
    LOCK_TIMEOUT = 5.0

    def __init__(self, checkpoint_dir: str = "checkpoints", *, log=None):
        self.logger = logger if log is None else log
        self.checkpoint_dir = Path(checkpoint_dir)
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        self._index_path = self.checkpoint_dir / self.INDEX_FILENAME
        self._index_lock = threading.RLock()
        self._summary_cache = {}
        self._file_signatures = {}
        self._index_dirty = False

    @contextmanager
    def _mutation_lock(self):
        """Yazma, silme ve kurtarmayı aynı dizindeki süreçler arasında sırala.

        Kilit dosyası silinmez: silmek bekleyen yazarların farklı inode'larda
        kilit almasına neden olabilir. Süreç kapanınca işletim sistemi bırakır.
        """
        if fcntl is None:
            raise CheckpointError("Bu platform güvenli checkpoint dosya kilidini desteklemiyor")
        try:
            lock_file = (self.checkpoint_dir / self.LOCK_FILENAME).open("a+b")
        except OSError as exc:
            raise CheckpointError(f"Checkpoint kilidi açılamadı: {exc}") from exc
        with lock_file:
            deadline = time.monotonic() + self.LOCK_TIMEOUT
            while True:
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as exc:
                    if time.monotonic() >= deadline:
                        raise CheckpointError("Checkpoint başka bir işlem tarafından kullanılıyor; yeniden deneyin") from exc
                    time.sleep(0.05)
                except OSError as exc:
                    raise CheckpointError(f"Checkpoint kilidi alınamadı: {exc}") from exc
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _revision(path: Path):
        """İçerik özeti şema dışında, yalnız yüklenen nesnede tutulur."""
        return (str(path.resolve()), hashlib.sha256(path.read_bytes()).hexdigest())

    def _check_revision(self, state: TranslationState, target_path: Path):
        expected = getattr(state, "_checkpoint_revision", None)
        current = self._revision(target_path) if target_path.exists() else None
        if expected != current:
            raise CheckpointConflictError(
                f"Checkpoint başka bir işlemde değiştirildi veya silindi ({state.chapter_id}); "
                "güncel kaydı yükleyip yeniden deneyin"
            )

    def _get_path(self, chapter_id: str) -> Path:
        safe_id = chapter_id.replace("/", "_").replace("\\", "_")
        return self.checkpoint_dir / f"{safe_id}.json"

    def _get_backup_path(self, chapter_id: str) -> Path:
        safe_id = chapter_id.replace("/", "_").replace("\\", "_")
        return self.checkpoint_dir / f"{safe_id}.backup.json"

    def _get_schema_backup_path(self, chapter_id: str, version: int) -> Path:
        safe_id = chapter_id.replace('/', '_').replace('\\', '_')
        return self.checkpoint_dir / f'{safe_id}.schema{version}.backup.json'

    def _extract_summary_dict(self, state: TranslationState) -> Dict[str, Any]:
        return {
            "chapter_id": state.chapter_id,
            "chapter_title": state.chapter_title,
            "translated_chapter_title": state.translated_chapter_title,
            "arc_title": state.arc_title,
            "arc_number": state.arc_number,
            "total_paragraphs": state.total_paragraphs,
            "current_index": state.current_index,
            "status": state.status,
            "source_type": state.source_type,
            "updated_at": state.updated_at,
            "created_at": state.created_at,
            "total_tokens": state.total_tokens,
            **{name: getattr(state, name) for name in (
                'title_status', 'arc_title_status', 'text_status', 'epub_status', 'export_status', 'chapter_key')},
        }

    def _checkpoint_entries(self):
        try:
            with os.scandir(self.checkpoint_dir) as entries:
                for entry in entries:
                    if (entry.name.endswith('.json') and not entry.name.endswith('.backup.json')
                            and entry.name != self.INDEX_FILENAME):
                        yield entry
        except FileNotFoundError:
            return

    def _get_or_build_index(self) -> Dict[str, Dict[str, Any]]:
        # Persisted summaries are disposable: a fresh manager validates source
        # files instead of trusting an old or externally modified index.
        with self._index_lock:
            signatures = {}
            summaries = {}
            for entry in self._checkpoint_entries():
                try:
                    stat = entry.stat()
                    signature = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
                    if self._file_signatures.get(entry.name) == signature:
                        summary = self._summary_cache[entry.name]
                    else:
                        state = self._read_state(Path(entry.path), track_revision=False)
                        summary = self._extract_summary_dict(state)
                    signatures[entry.name] = signature
                    summaries[entry.name] = summary
                except (CheckpointError, OSError, TypeError, ValueError):
                    # Do not cache failures: a repaired file is retried next time.
                    continue
            changed = signatures != self._file_signatures
            self._file_signatures = signatures
            self._summary_cache = summaries
            index = {value["chapter_id"]: value for value in summaries.values()}
            if changed or self._index_dirty or not self._index_path.exists():
                self._index_dirty = not self._persist_index(index)
            return index

    def _persist_index(self, index_data: Dict[str, Dict[str, Any]]):
        tmp = None
        try:
            tmp = self._write_json_temp(self._index_path, index_data)
            os.replace(tmp, self._index_path)
            return True
        except OSError as exc:
            self.logger.debug("Checkpoint özeti kaydedilemedi: %s", exc)
            return False
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def _update_index_entry(self, state: TranslationState):
        # A chunk save must not scan/serialize every chapter. The disposable
        # disk snapshot is refreshed by the next query, which still checks all
        # source signatures and never trusts the snapshot for correctness.
        with self._index_lock:
            path = self._get_path(state.chapter_id)
            self._index_dirty = True
            try:
                stat = path.stat()
                signature = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
                self._summary_cache[path.name] = self._extract_summary_dict(state)
                self._file_signatures[path.name] = signature
            except OSError:
                self._file_signatures.pop(path.name, None)
                self._summary_cache.pop(path.name, None)

    def _remove_index_entry(self, chapter_id: str):
        with self._index_lock:
            name = self._get_path(chapter_id).name
            self._file_signatures.pop(name, None)
            self._summary_cache.pop(name, None)
            self._index_dirty = True

    def list_summaries(self) -> List[CheckpointSummary]:
        """Yalnız değişen kayıtları okuyarak güncel bölüm özetlerini döner."""
        idx = self._get_or_build_index()
        items = [CheckpointSummary(**v) for v in idx.values()]
        items.sort(key=lambda s: s.updated_at or s.created_at or "", reverse=True)
        return items

    def create_state(
        self,
        chapter_id: str,
        paragraphs: List[str],
        chapter_title: str = "",
        arc_title: str = "",
        arc_number: int = 0,
        source_url: str = "",
        source_type: str = "syosetu",
        credits: Optional[List[str]] = None,
        translator_notes: Optional[List[str]] = None,
    ) -> TranslationState:
        """Yeni bir bölüm için başlangıç durumunu oluşturur."""
        identity = split_chapter_id(chapter_id)
        chapter_key = identity[1] if identity else ''
        if identity and not arc_number:
            arc_number = identity[0]
        if identity and self._get_path(chapter_id).exists():
            with self._mutation_lock():
                chapter_id = self._allocate_storage_id(chapter_id, chapter_key, source_type)
        now = datetime.now().isoformat()
        return TranslationState(
            chapter_id=chapter_id,
            chapter_title=chapter_title,
            arc_title=arc_title,
            arc_number=arc_number,
            total_paragraphs=len(paragraphs),
            original_paragraphs=paragraphs,
            translated_paragraphs=[""] * len(paragraphs),
            current_index=0,
            status="pending",
            source_url=source_url,
            source_type=source_type,
            credits=credits or [],
            translator_notes=translator_notes or [],
            created_at=now,
            updated_at=now,
            title_status='pending' if chapter_title else 'not_required',
            arc_title_status='pending' if source_type == 'syosetu' and arc_title else 'not_required',
            chapter_key=chapter_key,
        )

    def save(self, state: TranslationState, backup: bool = True):
        """Güncel kopyayı kilit altında atomik yazar; eski kopyayı reddeder."""
        with self._mutation_lock():
            self._save_locked(state, backup)

    def _save_locked(self, state: TranslationState, backup: bool):
        self._validate_state(state)
        if not hasattr(state, '_checkpoint_revision') and split_chapter_id(state.chapter_id):
            state.chapter_id = self._allocate_storage_id(state.chapter_id, state.chapter_key, state.source_type)
        target_path = self._get_path(state.chapter_id)
        temp_path: Optional[Path] = None
        try:
            self._check_revision(state, target_path)
            state.updated_at = datetime.now().isoformat()
            temp_path = self._write_json_temp(target_path, state.to_dict())
            revision = (str(target_path.resolve()), self._revision(temp_path)[1])
            migrating = getattr(state, '_loaded_schema_version', TranslationState.schema_version) < TranslationState.schema_version
            if migrating and target_path.exists():
                migration_backup = self._get_schema_backup_path(state.chapter_id, state._loaded_schema_version)
                if not migration_backup.exists():
                    self._atomic_copy(target_path, migration_backup)
            if (backup or migrating) and target_path.exists():
                self._atomic_copy(target_path, self._get_backup_path(state.chapter_id))
            os.replace(temp_path, target_path)
            temp_path = None
            state._checkpoint_revision = revision
            state._loaded_schema_version = TranslationState.schema_version
            self._fsync_directory(target_path.parent)
            self._update_index_entry(state)
            self.logger.checkpoint("kaydedildi", state.chapter_id)
        except CheckpointError:
            raise
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as e:
            raise CheckpointError(f"Checkpoint kaydedilemedi ({state.chapter_id}): {e}") from e
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def _write_json_temp(self, target_path: Path, data: Dict[str, Any]) -> Path:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            dir=target_path.parent,
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError as exc:
                    if exc.errno not in (errno.EINVAL, errno.EROFS, errno.EBADF):
                        raise
            return temp_path
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise

    def _atomic_copy(self, source: Path, target: Path):
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as destination, source.open("rb") as origin:
                shutil.copyfileobj(origin, destination)
                destination.flush()
                try:
                    os.fsync(destination.fileno())
                except OSError as exc:
                    if exc.errno not in (errno.EINVAL, errno.EROFS, errno.EBADF):
                        raise
            os.replace(temp_path, target)
            self._fsync_directory(target.parent)
        finally:
            temp_path.unlink(missing_ok=True)

    @staticmethod
    def _fsync_directory(directory: Path):
        try:
            fd = os.open(directory, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    @staticmethod
    def _validate_state(state: TranslationState):
        if not isinstance(state.chapter_id, str):
            raise CheckpointCorruptedError("Checkpoint chapter_id metin olmalı")
        for paragraphs in (state.original_paragraphs, state.translated_paragraphs):
            if not isinstance(paragraphs, list) or any(not isinstance(p, str) for p in paragraphs):
                raise CheckpointCorruptedError("Paragraflar metin listesi olmalı")
        if type(state.total_paragraphs) is not int or type(state.current_index) is not int:
            raise CheckpointCorruptedError("Paragraf sayısı ve indeks tamsayı olmalı")
        if state.schema_version != TranslationState.schema_version:
            raise CheckpointCorruptedError(
                f"Checkpoint schema sürümü geçersiz: {state.schema_version}"
            )
        if not state.chapter_id:
            raise CheckpointCorruptedError("Checkpoint chapter_id boş olamaz")
        if not isinstance(state.source_type, str) or state.source_type not in {'wct', 'syosetu'}:
            raise CheckpointCorruptedError('Checkpoint kaynağı wct veya syosetu olmalı')
        if not isinstance(state.chapter_key, str):
            raise CheckpointCorruptedError('Checkpoint chapter_key metin olmalı')
        if split_chapter_id(state.chapter_id) and not state.chapter_key:
            raise CheckpointCorruptedError('Arc checkpoint kaydında açık bölüm kimliği gerekli')
        try:
            if state.chapter_key and normalize_chapter_key(state.chapter_key) != state.chapter_key:
                raise ValueError()
        except ValueError:
            raise CheckpointCorruptedError('Checkpoint chapter_key standart biçimde olmalı') from None
        if state.total_paragraphs != len(state.original_paragraphs):
            raise CheckpointCorruptedError("Checkpoint paragraf sayısı geçersiz")
        if len(state.translated_paragraphs) != state.total_paragraphs:
            raise CheckpointCorruptedError("Çeviri paragraf dizisi kaynakla eşleşmiyor")
        if not 0 <= state.current_index <= state.total_paragraphs:
            raise CheckpointCorruptedError("Checkpoint current_index geçersiz")
        if state.status not in {"pending", "in_progress", "completed", "failed", "interrupted"}:
            raise CheckpointCorruptedError(f"Checkpoint status geçersiz: {state.status}")
        for name, allowed in {
            'title_status': {'pending', 'completed', 'failed', 'not_required'},
            'arc_title_status': {'pending', 'completed', 'failed', 'not_required'},
            'text_status': {'pending', 'completed'},
            'epub_status': {'pending', 'completed', 'failed'},
            'export_status': {'pending', 'completed', 'failed', 'not_required'},
        }.items():
            if not isinstance(getattr(state, name), str) or getattr(state, name) not in allowed:
                raise CheckpointCorruptedError(f'Checkpoint {name} geçersiz')

    @classmethod
    def _read_state(cls, path: Path, *, track_revision: bool = True) -> TranslationState:
        raw = path.read_bytes()
        state = TranslationState.from_dict(json.loads(raw.decode("utf-8")))
        cls._validate_state(state)
        if track_revision:
            state._checkpoint_revision = (str(path.resolve()), hashlib.sha256(raw).hexdigest())
        return state

    def load(self, chapter_id: str) -> Optional[TranslationState]:
        """Kayıtlı durumu yükler; bozuksa doğrulanmış yedekten kurtarır."""
        with self._mutation_lock():
            return self._load_locked(chapter_id)

    def _allocate_storage_id(self, chapter_id, chapter_key, source):
        for _ in range(3):
            existing = self._load_locked(chapter_id)
            if existing is None:
                return chapter_id
            if existing.chapter_key != chapter_key:
                if 'exact' in chapter_id.split('~')[1:]:
                    raise CheckpointConflictError('Açık kimlik için depolama adı çakışıyor')
                chapter_id += '~exact'
            elif existing.source_type != source:
                if source in chapter_id.split('~')[1:]:
                    raise CheckpointConflictError('Kaynak için depolama adı çakışıyor')
                chapter_id += f'~{source}'
            else:
                return chapter_id
        raise CheckpointConflictError('Bölüm için güvenli depolama adı ayrılamadı')

    def load_chapter(self, arc_number: int, chapter_key: str, source: Optional[str] = None) -> Optional[TranslationState]:
        """Açık bölüm kimliğini bul; eski dosya adına güvenerek başka metni yükleme."""
        key = normalize_chapter_key(chapter_key)
        if source is not None and source not in {'wct', 'syosetu'}:
            raise CheckpointError('Kaynak wct veya syosetu olmalı')
        with self._mutation_lock():
            matches = [summary for summary in self._get_or_build_index().values()
                       if summary['chapter_key'] == key and (
                           split_chapter_id(summary['chapter_id']) or (summary['arc_number'], ''))[0] == arc_number
                       and (source is None or summary['source_type'] == source)]
            if len(matches) > 1:
                raise CheckpointConflictError('Aynı açık bölüm kimliğinde birden fazla kayıt var; kayıtlar korunarak inceleme gerekiyor')
            if matches:
                return self._load_locked(matches[0]['chapter_id'])
            # Corrupt files can be missing from summaries; validate recoverable
            # aliases and source lanes before deciding that this is a new job.
            bases = [f'arc{arc_number}_chapter{k}' for k in dict.fromkeys((key, legacy_chapter_key(key)))]
            lanes = ('', '~exact')
            sources = ('', f'~{source}') if source else ('', '~wct', '~syosetu')
            recovered = []
            for base in bases:
                for lane in lanes:
                    for suffix in sources:
                        state = self._load_locked(base + lane + suffix)
                        if state is not None and state.chapter_key == key and (source is None or state.source_type == source):
                            recovered.append(state)
            if len(recovered) > 1:
                raise CheckpointConflictError('Aynı kaynak/bölüm için birden fazla kurtarılabilir kayıt var')
            if recovered:
                return recovered[0]
            return None

    def _load_locked(self, chapter_id: str) -> Optional[TranslationState]:
        target_path = self._get_path(chapter_id)
        backup_path = self._get_backup_path(chapter_id)
        if not target_path.exists() and not backup_path.exists():
            return None

        errors = []
        if target_path.exists():
            try:
                return self._read_state(target_path)
            except (json.JSONDecodeError, OSError, TypeError, ValueError, CheckpointError) as e:
                errors.append(e)

        if backup_path.exists():
            self.logger.warning(f"Checkpoint bozuk veya kayıp ({chapter_id}), yedek dosya deneniyor...")
            try:
                recovered = self._read_state(backup_path)
                self._atomic_copy(backup_path, target_path)
                recovered._checkpoint_revision = self._revision(target_path)
                self._update_index_entry(recovered)
                return recovered
            except (json.JSONDecodeError, OSError, TypeError, ValueError, CheckpointError) as e:
                errors.append(e)

        raise CheckpointCorruptedError(
            f"Bozuk checkpoint dosyası: {target_path}; "
            f"yedek kurtarma başarısız: {errors[-1]}"
        )

    def mark_completed(self, state: TranslationState):
        """Durumu tamamlandı olarak işaretler ve son kez kaydeder."""
        if state.title_status == 'failed' or state.arc_title_status == 'failed':
            raise CheckpointError('Başlık çevirisi başarısızken bölüm tamamlanamaz')
        if state.chapter_title and not state.translated_chapter_title:
            raise CheckpointError('Bölüm başlığı çevrilmeden tamamlanamaz')
        if state.arc_title_status == 'pending':
            raise CheckpointError('Arc başlığı çevrilmeden tamamlanamaz')
        if any(original.strip() and not translated.strip() for original, translated in
               zip(state.original_paragraphs, state.translated_paragraphs)):
            raise CheckpointError('Eksik metin varken bölüm tamamlanamaz')
        state.title_status = 'completed' if state.translated_chapter_title else 'not_required'
        state.text_status = 'completed'
        state.epub_status = 'completed'
        if state.export_status == 'pending':
            state.export_status = 'not_required'
        state.status = "completed"
        state.completed_at = datetime.now().isoformat()
        self.save(state, backup=False)

    def delete(self, chapter_id: str) -> bool:
        """İlgili bölümün kayıt ve yedek dosyalarını siler."""
        with self._mutation_lock():
            return self._delete_locked(chapter_id)

    def _delete_locked(self, chapter_id: str) -> bool:
        path = self._get_path(chapter_id)
        backup_path = self._get_backup_path(chapter_id)
        existed = path.exists() or backup_path.exists()
        if path.exists():
            path.unlink(missing_ok=True)
        if backup_path.exists():
            backup_path.unlink(missing_ok=True)
        for version in range(1, TranslationState.schema_version):
            self._get_schema_backup_path(chapter_id, version).unlink(missing_ok=True)
        self._remove_index_entry(chapter_id)
        return existed

    def delete_all(self) -> int:
        """Tüm bölümlerin checkpoint ve yedek dosyalarını siler, silinen bölüm sayısını döner."""
        with self._mutation_lock():
            return self._delete_all_locked()

    def _delete_all_locked(self) -> int:
        deleted_chapters = 0
        for p in list(self.checkpoint_dir.glob("*.json")):
            is_backup = p.name.endswith(".backup.json")
            is_index = (p.name == self.INDEX_FILENAME)
            try:
                p.unlink(missing_ok=True)
                if not is_backup and not is_index:
                    deleted_chapters += 1
            except OSError as e:
                self.logger.warning(f"Checkpoint dosyası silinemedi ({p.name}): {e}")
        with self._index_lock:
            self._file_signatures.clear()
            self._summary_cache.clear()
            self._index_dirty = True
        return deleted_chapters

    def get_stats(self) -> Dict[str, int]:
        """Tüm kayıtların durum istatistiklerini hafif indeks üzerinden anında hesaplar."""
        idx = self._get_or_build_index()
        total = len(idx)
        completed = 0
        in_progress = 0
        interrupted = 0
        failed = 0

        for data in idx.values():
            status = data.get("status", "")
            if status == "completed":
                completed += 1
            elif status in ("in_progress", "pending"):
                in_progress += 1
            elif status == "interrupted":
                interrupted += 1
            elif status == "failed":
                failed += 1

        return {
            "total": total,
            "completed": completed,
            "in_progress": in_progress,
            "interrupted": interrupted,
            "failed": failed,
        }

    def list_interrupted(self) -> List[TranslationState]:
        """Uygulama yeniden açıldığında devam edilebilecek kayıtları döndürür."""
        index = self._get_or_build_index()
        indexed_files = set()
        candidate_ids = set()
        for cid, summary in index.items():
            indexed_files.add(self._get_path(cid).name)
            if summary.get("status") in {"interrupted", "in_progress", "pending"}:
                candidate_ids.add(cid)

        # İndeks dışı kalan bozuk ana dosyalar veya yalnız .backup.json kalan kayıtlar için kurtarma dene
        for path in sorted(self.checkpoint_dir.glob("*.json")):
            name = path.name
            if name == self.INDEX_FILENAME:
                continue
            if name.endswith(".backup.json"):
                if re.search(r"\.schema\d+\.backup\.json$", name):
                    continue
                stem = name[: -len(".backup.json")]
                if f"{stem}.json" not in indexed_files:
                    candidate_ids.add(stem)
            elif name not in indexed_files:
                candidate_ids.add(path.stem)

        states: List[TranslationState] = []
        for chapter_id in sorted(candidate_ids):
            try:
                state = self.load(chapter_id)
            except (CheckpointError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
                self.logger.error("Checkpoint recovery kaydı okunamadı (%s): %s", chapter_id, exc)
                continue
            if state is not None and state.status in {"interrupted", "in_progress", "pending"}:
                states.append(state)
        return states

    def list_all(self) -> List[TranslationState]:
        """Kayıtlı tüm bölüm durumlarını güncellenme tarihine göre (yeniden eskiye) döndürür."""
        states: List[TranslationState] = []
        for path in self.checkpoint_dir.glob("*.json"):
            if path.name.endswith(".backup.json") or path.name == self.INDEX_FILENAME:
                continue
            try:
                state = self.load(path.stem)
                if state is not None:
                    states.append(state)
            except Exception:
                continue
        states.sort(key=lambda s: s.updated_at or s.created_at or "", reverse=True)
        return states

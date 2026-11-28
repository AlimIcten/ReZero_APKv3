"""
EMT Translator - Çekirdek İş Akışı (Pipeline)
Syosetu ve Witch Cult Translations (WCT) kaynaklarını, otomatik fallback mekanizmasını,
çeviri motorunu, canlı ETA (Tahmini Kalan Süre) hesaplayıcısını, Android arka plan
kilitlerini (WakeLock), canlı bildirim çubuğunu ve EPUB üretimini koordine eder.
"""

import json
import os
import shutil
import tempfile
import time
from copy import deepcopy
from pathlib import Path
from threading import Event
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from kivy.utils import platform
except ImportError:
    platform = "android" if "ANDROID_ARGUMENT" in os.environ else "linux"

from .android_notify import get_background_manager
from .checkpoint import CheckpointManager, TranslationState
from .chapter_identity import ChapterKey, chapter_sort_key, chapter_in_range, fallback_range
from .config import Config, get_config, get_platform_paths, save_user_setting, _settings_write_lock
from .epub_builder import build_epub_from_state, get_epub_path
from .exceptions import (
    AllKeysExhaustedError,
    APIBudgetError,
    AndroidExportError,
    CheckpointError,
    ContentParseError,
    PageNotFoundError,
    ScrapingError,
    SourceNotAvailableError,
    TranslationCancelledError,
    TranslationError,
)
from .logger import get_logger
from .job_coordinator import owned_job
from .scraper import Chapter, ChapterInfo, SyosetuScraper, WCTScraper, format_fixed_turkish_title, normalize_chapter_key, strip_raw_title_prefix
from .translator import (
    GeminiTranslator,
    create_translator,
    has_untranslated_cjk,
    is_separator_paragraph,
    is_untranslated_output,
)

logger = get_logger()


def _format_eta(seconds: float) -> str:
    """Saniye cinsinden kalan süreyi okunaklı 'X dk Y sn' formatına çevirir."""
    if seconds <= 0 or seconds > 86400:
        return "Hesaplanıyor..."
    secs = int(round(seconds))
    if secs < 60:
        return f"~{secs} sn"
    mins, rem_s = divmod(secs, 60)
    if mins < 60:
        return f"~{mins} dk {rem_s:02d} sn"
    hrs, rem_m = divmod(mins, 60)
    return f"~{hrs} sa {rem_m} dk"


def _sanitize_untranslated_in_state(state: TranslationState) -> int:
    """Checkpoint içinde Japonca/çevrilmemiş kalmış paragrafları temizler ki yeniden çevrilsin."""
    cleaned_count = 0
    for idx in range(state.total_paragraphs):
        orig = state.original_paragraphs[idx].strip() if idx < len(state.original_paragraphs) else ""
        trans = state.translated_paragraphs[idx].strip() if idx < len(state.translated_paragraphs) else ""
        if orig and trans and not is_separator_paragraph(orig):
            if is_untranslated_output(orig, trans, state.source_type):
                state.translated_paragraphs[idx] = ""
                cleaned_count += 1
    return cleaned_count


def _compute_contiguous_index(state: TranslationState) -> int:
    """Baştan itibaren kesintisiz ve geçerli (Japonca içermeyen) çevrilmiş paragraf indeksini döner."""
    total = state.total_paragraphs
    for idx in range(total):
        orig = state.original_paragraphs[idx].strip() if idx < len(state.original_paragraphs) else ""
        trans = state.translated_paragraphs[idx].strip() if idx < len(state.translated_paragraphs) else ""
        if orig and (not trans or (not is_separator_paragraph(orig) and is_untranslated_output(orig, trans, state.source_type))):
            return idx
    return total


def _valid_title(original: str, translated: str, source_type: str) -> bool:
    if not isinstance(translated, str) or not translated.strip() or has_untranslated_cjk(translated):
        return False
    core = strip_raw_title_prefix(translated)
    original_core = strip_raw_title_prefix(original)
    return not original_core or not is_untranslated_output(original_core, core, source_type)


def _export_epub_to_android(epub_path: str, *, log=None) -> str:
    """EPUB'ü Android 10+ MediaStore veya genel Downloads klasörü üzerinden kullanıcıya görünür yapar."""
    try:
        from jnius import autoclass

        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Build = autoclass("android.os.Build$VERSION")
        MediaColumns = autoclass("android.provider.MediaStore$MediaColumns")
        ContentValues = autoclass("android.content.ContentValues")
        JavaBoolean = autoclass("java.lang.Boolean")
        Environment = autoclass("android.os.Environment")

        file_name = Path(epub_path).name
        context = PythonActivity.mActivity
        resolver = context.getContentResolver()

        if Build.SDK_INT >= 29:
            MediaStoreDownloads = autoclass("android.provider.MediaStore$Downloads")
            collection = MediaStoreDownloads.EXTERNAL_CONTENT_URI
            rel_path = Environment.DIRECTORY_DOWNLOADS + "/EMT_Translator"

            try:
                selection = f"{MediaColumns.DISPLAY_NAME}=? AND {MediaColumns.RELATIVE_PATH}=?"
                resolver.delete(collection, selection, [file_name, rel_path + "/"])
            except Exception:
                pass

            values = ContentValues()
            values.put(MediaColumns.DISPLAY_NAME, file_name)
            values.put(MediaColumns.MIME_TYPE, "application/epub+zip")
            values.put(MediaColumns.RELATIVE_PATH, rel_path)
            values.put(MediaColumns.IS_PENDING, JavaBoolean(True))

            uri = resolver.insert(collection, values)
            if uri is None:
                raise AndroidExportError("MEDIASTORE_INSERT_FAILED", "MediaStore EPUB URI oluşturamadı")
            try:
                with open(epub_path, "rb") as source:
                    output = resolver.openOutputStream(uri)
                    if output is None:
                        raise AndroidExportError("MEDIASTORE_STREAM_FAILED", "MediaStore çıktı akışı açılamadı")
                    try:
                        while True:
                            block = source.read(64 * 1024)
                            if not block:
                                break
                            output.write(block)
                        output.flush()
                    finally:
                        output.close()
                values.clear()
                values.put(MediaColumns.IS_PENDING, JavaBoolean(False))
                resolver.update(uri, values, None, None)
            except Exception:
                resolver.delete(uri, None, None)
                raise
            return f"Downloads/EMT_Translator/{file_name}"

        public_download = Path(
            Environment.getExternalStoragePublicDirectory(
                Environment.DIRECTORY_DOWNLOADS
            ).getAbsolutePath()
        )
        dest_dir = public_download / "EMT_Translator"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_file = dest_dir / file_name
        shutil.copyfile(epub_path, dest_file)
        return str(dest_file)
    except AndroidExportError:
        raise
    except Exception as exc:
        (logger if log is None else log).warning("EPUB Android export başarısız: %s", exc)
        raise AndroidExportError("ANDROID_EXPORT_FAILED", str(exc)) from exc


class ArcManager:
    """Arc ve bölüm listelerini yöneten, Arc başlıklarını önbelleğe alan sınıf."""

    CACHE_FILE = "arc_translations.json"

    def __init__(self, cache_dir: Optional[Path] = None, *, log=None):
        self.logger = logger if log is None else log
        self.chapter_list: List[ChapterInfo] = []
        self.arcs: Dict[int, Dict] = {}
        self._arc_translations: Dict[int, str] = {}
        self._loaded = False

        if cache_dir is None:
            _, internal_dir, _, _, _ = get_platform_paths()
            cache_dir = internal_dir
        base = Path(cache_dir)
        self.cache_path = base / self.CACHE_FILE
        self._cache_revision = None
        self._load_cache()

    def _cache_signature(self):
        try:
            stat = self.cache_path.stat()
            return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino
        except FileNotFoundError:
            return None

    def _read_cache(self):
        if not self.cache_path.exists():
            return {}, None
        with self.cache_path.open('r', encoding='utf-8') as stream:
            data = json.load(stream)
            stat = os.fstat(stream.fileno())
        if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
            raise ValueError('Arc başlık önbelleği geçersiz.')
        titles = {int(k): value for k, value in data.items()}
        return titles, (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)

    def _load_cache(self):
        try:
            titles, revision = self._read_cache()
            self._arc_translations, self._cache_revision = titles, revision
            for number, arc in self.arcs.items():
                arc['translated_title'] = titles.get(number, '')
        except Exception:
            self.logger.debug('Arc önbelleği okunamadı; son geçerli bellek kopyası korundu.')

    def _save_cache(self, titles=None):
        temp_path = None
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=f'.{self.cache_path.name}.', suffix='.tmp', dir=self.cache_path.parent)
            temp_path = Path(temp_name)
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(self._arc_translations if titles is None else titles, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.cache_path)
            return True
        except Exception:
            self.logger.error('Arc önbelleği kaydedilemedi; eski dosya korundu.')
            return False
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def get_translated_title(self, arc_number: int) -> Optional[str]:
        self._refresh_cache()
        return self._arc_translations.get(arc_number)

    def _refresh_cache(self):
        try:
            if self._cache_signature() != self._cache_revision:
                self._load_cache()
        except OSError:
            self.logger.debug('Arc önbelleği kontrol edilemedi; bellek kopyası korundu.')

    def set_translated_title(self, arc_number: int, title: str):
        try:
            if not isinstance(title, str):
                return False
            with _settings_write_lock(self.cache_path):
                titles, _ = self._read_cache()
                titles[int(arc_number)] = title
                if not self._save_cache(titles):
                    return False
                self._arc_translations = titles
                self._cache_revision = self._cache_signature()
                for number, arc in self.arcs.items():
                    arc['translated_title'] = titles.get(number, '')
                return True
        except Exception:
            self.logger.error('Arc önbelleği güncellenemedi; bozuk/erişilemeyen kayıt ezilmedi.')
            return False

    async def load_chapters(self, config: Config, cancel_event=None):
        """Syosetu'dan bölüm fihristini çeker ve Arc'lara göre gruplar."""
        if self._loaded:
            return

        async with SyosetuScraper(
            delay_between_requests=config.scraping.delay_between_pages,
            max_retries=config.scraping.max_retries,
            cancel_event=cancel_event,
            log=self.logger,
        ) as scraper:
            self.chapter_list = await scraper.get_chapter_list()

        self.arcs = {}
        for ch in self.chapter_list:
            arc_num = ch.arc_number
            if arc_num not in self.arcs:
                self.arcs[arc_num] = {
                    "title": ch.arc_title,
                    "translated_title": self._arc_translations.get(arc_num, ""),
                    "chapters": [],
                }
            self.arcs[arc_num]["chapters"].append(ch)

        self._loaded = True

    def get_arc_list(self) -> List[Tuple[int, str, str, int]]:
        self._refresh_cache()
        result = []
        for num in sorted(self.arcs.keys()):
            arc = self.arcs[num]
            result.append((num, arc["title"], arc["translated_title"], len(arc["chapters"])))
        return result

    def get_chapters_in_arc(self, arc_number: int) -> List[ChapterInfo]:
        return self.arcs.get(arc_number, {}).get("chapters", [])

    def get_global_index(self, arc_number: int, chapter_in_arc) -> Optional[int]:
        chapters = self.get_chapters_in_arc(arc_number)
        target_key = normalize_chapter_key(chapter_in_arc)
        for ch in chapters:
            if ch.chapter_key == target_key:
                return ch.index
        if target_key.isdigit():
            idx_val = int(target_key)
            if 1 <= idx_val <= len(chapters) and not any(c.chapter_key for c in chapters):
                return chapters[idx_val - 1].index
        return None

    def get_chapter_keys_in_range(self, arc_number: int, start_key: str, end_key: str) -> List[str]:
        """Verilen aralıktaki (Örn: 11-12) tüm normal bölümleri ve ara bölümleri (11.5) sırayla döner."""
        chapters = self.get_chapters_in_arc(arc_number)
        if chapters:
            matched = []
            for ch in chapters:
                k = ch.chapter_key or str(ch.index)
                if chapter_in_range(k, start_key, end_key, include_trailing=True):
                    matched.append(k)
            if matched:
                return sorted(matched, key=chapter_sort_key)
        return fallback_range(start_key, end_key)

    def get_relative_info_by_global(self, global_index: int) -> Tuple[int, str]:
        for arc_num, data in self.arcs.items():
            for rel_idx, ch in enumerate(data["chapters"], start=1):
                if ch.index == global_index:
                    return arc_num, (ch.chapter_key or str(rel_idx))
        return 0, ""

    def get_arc_status(self, arc_number: int, checkpoint: CheckpointManager, source: str = 'syosetu') -> Tuple[int, int]:
        chapters = self.get_chapters_in_arc(arc_number)
        if not chapters:
            return (0, 0)

        summaries = {s.chapter_key: s for s in checkpoint.list_summaries()
                     if s.arc_number == arc_number and s.source_type == source}
        completed = 0
        for idx, ch in enumerate(chapters, start=1):
            k = ch.chapter_key or str(idx)
            summary = summaries.get(k)
            if summary and summary.is_complete:
                completed += 1
        return (completed, len(chapters))


class TranslationPipeline:
    """Tüm çeviri, ETA hesaplama, arka plan bildirimi ve derleme sürecini yürüten ana boru hattı."""

    def __init__(
        self,
        config: Optional[Config] = None,
        status_callback: Optional[Callable[[str], None]] = None,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        cancel_event: Optional[Event] = None,
        *, services=None,
    ):
        self.services = services
        self.logger = services.logger if services is not None else logger
        self.config = deepcopy(config or (services.get_config() if services is not None else get_config()))
        self.arc_manager = services.arc_manager() if services is not None else ArcManager()
        self.checkpoint = (services.checkpoint_manager(self.config.output.checkpoint_dir) if services is not None
                           else CheckpointManager(self.config.output.checkpoint_dir))
        self.translator: Optional[GeminiTranslator] = None
        self.status_callback = status_callback
        self.progress_callback = progress_callback
        self.cancel_event = services.cancellation(cancel_event) if services is not None else cancel_event
        self.session_tokens: int = 0
        self.bg_manager = services.get_background_manager() if services is not None else get_background_manager()
        self._range_prefix: str = ""
        self._remaining_chapters_after_current: int = 0

    def _check_cancelled(self):
        if self.cancel_event and self.cancel_event.is_set():
            raise TranslationCancelledError(message="Çeviri uygulama yaşam döngüsü nedeniyle kesildi")

    def _mark_failed(self, state: TranslationState, message: str) -> None:
        """Hata durumunu geçerli çeviri ilerlemesini silmeden diske yazar."""
        state.status = "failed"
        self.checkpoint.save(state)
        self.logger.error("%s (chapter_id=%s)", message, state.chapter_id)

    @staticmethod
    def _invalidate_outputs(state: TranslationState):
        state.epub_status = 'pending'
        state.export_status = 'pending'

    def _finish_outputs(self, state: TranslationState, relative_index) -> bool:
        """Kayıtlı metinden yalnız gereken EPUB/aktarım adımlarını çalıştır."""
        self._check_cancelled()
        output_path = get_epub_path(state, self.config.output.epub_dir, relative_index)
        previous = (state.status, state.epub_status, state.export_status)
        stage = 'epub'
        try:
            rebuilt = state.epub_status != 'completed' or not output_path.is_file()
            if rebuilt:
                state.status = 'in_progress'
                self._invalidate_outputs(state)
                builder = self.services.build_epub_from_state if self.services is not None else build_epub_from_state
                builder(state, self.config.output.epub_dir, relative_index)
                state.epub_status = 'completed'
                self.checkpoint.save(state)
                self.notify_status(f"[Tamam] EPUB Kaydedildi: {output_path.name}")
            stage = 'export'
            self._check_cancelled()
            if platform == 'android':
                if rebuilt or state.export_status != 'completed':
                    state.export_status = 'pending'
                    exporter = self.services.export_epub if self.services is not None else _export_epub_to_android
                    exported = exporter(str(output_path))
                    state.export_status = 'completed'
                    self.notify_status(f"[Tamam] Cihaza aktarıldı: {exported}")
            else:
                state.export_status = 'not_required'
            self._check_cancelled()
            if not state.is_complete or rebuilt or getattr(state, '_loaded_schema_version', TranslationState.schema_version) < TranslationState.schema_version:
                self.checkpoint.mark_completed(state)
            elif previous != (state.status, state.epub_status, state.export_status):
                # Aktarım durumunun eski/pending kayıtta da kalıcı olması gerekir.
                self.checkpoint.save(state)
            if state.arc_number > 0:
                try:
                    save_setting = self.services.save_user_setting if self.services is not None else save_user_setting
                    save_setting('last_active_arc', state.arc_number)
                except Exception as exc:
                    self.logger.warning('Son aktif Arc tercihi kaydedilemedi (bölüm tamamlandı): %s', exc)
            display_ch = state.chapter_id if relative_index is None or not str(relative_index).strip() else relative_index
            self.notify_status(
                f"[Tamam] Bölüm {display_ch} tamamlandı "
                f"({state.total_tokens:,} token, {state.total_duration:.1f}s)."
            )
            return True
        except CheckpointError:
            raise
        except TranslationCancelledError:
            state.status = 'interrupted'
            self.checkpoint.save(state)
            raise
        except Exception as exc:
            setattr(state, f'{stage}_status', 'failed')
            self._mark_failed(state, f'{stage} adımı başarısız: {exc}')
            self.notify_status(f"Hata: {'EPUB oluşturulamadı' if stage == 'epub' else 'Yerel EPUB korundu; dışa aktarma başarısız'}: {exc}")
            return False

    def notify_status(self, message: str, log: bool = True):
        if log:
            self.logger.info(message)
        if self.status_callback:
            try:
                self.status_callback(message)
            except Exception:
                self.logger.exception("Status callback başarısız oldu")

    def notify_progress(self, current: int, total: int, info: str = ""):
        if self.progress_callback:
            try:
                self.progress_callback(current, total, info)
            except Exception:
                self.logger.exception("Progress callback başarısız oldu")

    def _ensure_translator(self):
        if self.translator is None:
            self.translator = (self.services.create_translator(self.config) if self.services is not None
                               else create_translator(self.config))
            self.translator.status_callback = self.notify_status

    async def _fetch_from_source(
        self,
        arc_number: int,
        relative_index: int,
        chapter_index: int,
        requested_source: str,
        allow_fallback: bool = True,
    ) -> Chapter:
        active_source = requested_source.lower()

        rel_key = normalize_chapter_key(relative_index) if str(relative_index) != "" else ""
        if active_source == "wct" and arc_number > 0 and rel_key:
            try:
                async with WCTScraper(
                    base_url=self.config.source.wct_base_url,
                    delay_between_requests=self.config.scraping.delay_between_pages,
                    max_retries=self.config.scraping.max_retries,
                    cancel_event=self.cancel_event,
                    **({"log": self.logger} if self.services is not None else {}),
                ) as wct_scraper:
                    chapter = await wct_scraper.get_chapter(arc_number, rel_key)
                    chapter.source_type = "wct"
                    return chapter
            except (PageNotFoundError, SourceNotAvailableError, ContentParseError, ScrapingError) as exc:
                if not allow_fallback:
                    raise

                msg = (
                    f"WCT Uyarısı ({exc}): Arc {arc_number} Bölüm {relative_index} okunamadı. "
                    "Syosetu (Japonca) kaynağına dönülüyor..."
                )
                self.notify_status(msg)
                active_source = "syosetu"

        target_global = chapter_index
        if target_global <= 0 and arc_number > 0 and rel_key:
            if not self.arc_manager._loaded:
                self.notify_status("Syosetu bölüm fihristi yükleniyor...")
                await self.arc_manager.load_chapters(self.config, cancel_event=self.cancel_event)
            target_global = self.arc_manager.get_global_index(arc_number, rel_key) or 0

        if target_global <= 0:
            chapters_in_arc = self.arc_manager.get_chapters_in_arc(arc_number)
            numeric_keys = [ChapterKey.parse(c.chapter_key).number for c in chapters_in_arc
                            if c.chapter_key and not ChapterKey.parse(c.chapter_key).suffix]
            max_ch = max(numeric_keys) if numeric_keys else len(chapters_in_arc)
            if max_ch > 0 and ChapterKey.parse(rel_key).number > max_ch:
                raise SourceNotAvailableError(
                    "syosetu",
                    f"Arc {arc_number} için henüz {relative_index}. bölüm yayınlanmamış! (Son çıkan: Bölüm {max_ch})"
                )
            raise SourceNotAvailableError(
                "syosetu",
                f"Arc {arc_number} Bölüm {relative_index} henüz yayınlanmamış veya fihristte bulunamadı."
            )

        async with SyosetuScraper(
            delay_between_requests=self.config.scraping.delay_between_pages,
            max_retries=self.config.scraping.max_retries,
            cancel_event=self.cancel_event,
            **({"log": self.logger} if self.services is not None else {}),
        ) as syo_scraper:
            chapter = await syo_scraper.get_chapter_content(target_global)
            chapter.source_type = "syosetu"
            return chapter

    @owned_job("chapter-translation", lambda self: self.checkpoint.checkpoint_dir)
    async def translate_chapter(
        self,
        chapter_index: int = 0,
        relative_index: Optional[Any] = None,
        arc_number: int = 0,
        source: Optional[str] = None,
        allow_fallback: Optional[bool] = None,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> bool:
        self._check_cancelled()
        active_source = (source or self.config.source.default_source).lower()
        use_fallback = self.config.source.auto_fallback if allow_fallback is None else allow_fallback

        rel_missing = relative_index is None or not str(relative_index).strip()
        needs_syosetu_toc = (arc_number <= 0 or rel_missing) and chapter_index > 0
        if needs_syosetu_toc and not self.arc_manager._loaded:
            self.notify_status("Syosetu bölüm fihristi yükleniyor...")
            self.bg_manager.update_progress_notification(
                title="EMT Translator - Fihrist Yükleniyor",
                body="Syosetu bölüm indeksleri taranıyor...",
                indeterminate=True,
            )
            await self.arc_manager.load_chapters(self.config, cancel_event=self.cancel_event)

        if (arc_number <= 0 or rel_missing) and chapter_index > 0:
            arc_num, rel_idx = self.arc_manager.get_relative_info_by_global(chapter_index)
            if arc_num > 0:
                arc_number, relative_index = arc_num, rel_idx

        rel_key_str = (
            normalize_chapter_key(relative_index)
            if relative_index is not None and str(relative_index).strip()
            else ""
        )
        if arc_number > 0 and rel_key_str:
            chapter_id = f"arc{arc_number}_chapter{rel_key_str}"
        else:
            chapter_id = str(chapter_index)

        notif_head = (
            f"{self._range_prefix} Arc {arc_number} Bölüm {rel_key_str or chapter_index}".strip()
            if arc_number > 0
            else f"Bölüm {chapter_id}"
        )

        # 1. Checkpoint Kontrolü (Varsa çevrilmemiş/Japonca kalmış satırları otomatik onar)
        state = (self.checkpoint.load_chapter(arc_number, rel_key_str, source=active_source)
                 if arc_number > 0 and rel_key_str else self.checkpoint.load(chapter_id))
        text_was_completed = bool(state and state.text_status == 'completed')
        if state:
            changed = False
            if state.title_status == 'failed' and state.translated_chapter_title:
                state.translated_chapter_title = ''
                changed = True
            if state.translated_chapter_title:
                if not _valid_title(state.chapter_title, state.translated_chapter_title, state.source_type):
                    state.translated_chapter_title = ""
                    changed = True
                elif rel_key_str:
                    fixed_t = format_fixed_turkish_title(rel_key_str, state.translated_chapter_title)
                    if fixed_t != state.translated_chapter_title:
                        state.translated_chapter_title = fixed_t
                        changed = True
            state.title_status = ('completed' if state.translated_chapter_title else
                                  'pending' if state.chapter_title else 'not_required')
            if state.source_type == 'syosetu' and state.arc_number > 0 and state.arc_title:
                cached_arc = self.arc_manager.get_translated_title(state.arc_number)
                if cached_arc and _valid_title(state.arc_title, cached_arc, 'syosetu'):
                    if state.arc_title != cached_arc:
                        state.arc_title = cached_arc
                        changed = True
                    state.arc_title_status = 'completed'
                elif state.arc_title_status != 'completed' or has_untranslated_cjk(state.arc_title):
                    state.arc_title_status = 'pending'
            else:
                state.arc_title_status = 'not_required'
            repaired = _sanitize_untranslated_in_state(state)
            contiguous = _compute_contiguous_index(state)
            state.text_status = 'completed' if contiguous == state.total_paragraphs else 'pending'
            if changed or repaired > 0 or (state.is_complete and (
                    contiguous < state.total_paragraphs or state.title_status == 'pending'
                    or state.arc_title_status == 'pending')):
                state.status = "in_progress"
                state.current_index = contiguous
                self._invalidate_outputs(state)
                self.checkpoint.save(state)
                self.notify_status(
                    f"Kontrol: {repaired} adet çevrilmemiş/Japonca satır tespit edildi, yeniden çevrilecek..."
                )

        if (state and (text_was_completed or state.is_complete or state.completed_at)
                and state.title_status in {'completed', 'not_required'}
                and state.arc_title_status in {'completed', 'not_required'}
                and state.text_status == 'completed'):
            return self._finish_outputs(state, relative_index)

        # 2. Kazıma
        if not state or not state.original_paragraphs:
            try:
                self.notify_status(f"Bölüm indiriliyor: {chapter_id} (Kaynak: {active_source.upper()})")
                self.bg_manager.update_progress_notification(
                    title=notif_head,
                    body=f"Bölüm metni indiriliyor ({active_source.upper()})...",
                    indeterminate=True,
                )
                chapter = await self._fetch_from_source(
                    arc_number=arc_number,
                    relative_index=relative_index,
                    chapter_index=chapter_index,
                    requested_source=active_source,
                    allow_fallback=use_fallback,
                )
                self._check_cancelled()

                if chapter.source_type != active_source:
                    fallback_state = self.checkpoint.load_chapter(arc_number, rel_key_str, source=chapter.source_type)
                    if fallback_state is not None and fallback_state.original_paragraphs:
                        return await self.translate_chapter(
                            chapter_index=chapter_index, relative_index=relative_index,
                            arc_number=arc_number, source=chapter.source_type,
                            allow_fallback=False, progress_cb=progress_cb)
                state = self.checkpoint.create_state(
                    chapter_id=chapter_id,
                    paragraphs=chapter.paragraphs,
                    chapter_title=chapter.title,
                    arc_title=chapter.arc_title,
                    arc_number=chapter.arc_number,
                    source_url=chapter.url,
                    source_type=chapter.source_type,
                    credits=chapter.credits,
                    translator_notes=chapter.translator_notes,
                )
                self.checkpoint.save(state)
            except (TranslationCancelledError, CheckpointError, APIBudgetError):
                raise
            except Exception as e:
                self.notify_status(f"Bölüm çekilemedi ({chapter_id}): {e}")
                return False

        if _compute_contiguous_index(state) < state.total_paragraphs:
            from .resume import record_translation_work
            root = self.services.paths[1] if self.services is not None else get_platform_paths()[1]
            record_translation_work(state, root)
        self._ensure_translator()

        # 3. Arc Başlığı Çevirisi
        if state.source_type == "syosetu" and state.arc_number > 0 and state.arc_title and state.arc_title_status != 'completed':
            cached_arc_title = self.arc_manager.get_translated_title(state.arc_number)
            if cached_arc_title and _valid_title(state.arc_title, cached_arc_title, 'syosetu'):
                state.arc_title = cached_arc_title
                state.arc_title_status = 'completed'
                self._invalidate_outputs(state)
                self.checkpoint.save(state)
            else:
                try:
                    self._check_cancelled()
                    arc_res = await self.translator.translate_title(
                        state.arc_title,
                        source_type="syosetu",
                        cancel_event=self.cancel_event,
                        is_arc_title=True,
                    )
                    if not _valid_title(state.arc_title, arc_res, 'syosetu'):
                        raise TranslationError('TITLE_TRANSLATION_FAILED', 'Arc başlığı geçerli çevrilmedi')
                    self.arc_manager.set_translated_title(state.arc_number, arc_res)
                    state.arc_title = arc_res
                    state.arc_title_status = 'completed'
                    self._invalidate_outputs(state)
                    self.checkpoint.save(state)
                except (CheckpointError, APIBudgetError):
                    raise
                except (TranslationCancelledError, AllKeysExhaustedError):
                    state.status = 'interrupted'
                    self.checkpoint.save(state)
                    raise
                except Exception as e:
                    state.arc_title_status = 'failed'
                    self._mark_failed(state, f'Arc başlığı çevrilemedi: {e}')

        # 4. Bölüm Başlığı Çevirisi
        if not state.translated_chapter_title and state.chapter_title:
            try:
                self._check_cancelled()
                title_res = await self.translator.translate_title(
                    state.chapter_title,
                    source_type=state.source_type,
                    cancel_event=self.cancel_event,
                    chapter_key=rel_key_str,
                )
                if not _valid_title(state.chapter_title, title_res, state.source_type):
                    raise TranslationError('TITLE_TRANSLATION_FAILED', 'Bölüm başlığı geçerli çevrilmedi')
                state.translated_chapter_title = title_res
                state.title_status = 'completed'
                self._invalidate_outputs(state)
                self.checkpoint.save(state)
            except (CheckpointError, APIBudgetError):
                raise
            except (TranslationCancelledError, AllKeysExhaustedError):
                state.status = 'interrupted'
                self.checkpoint.save(state)
                raise
            except Exception as e:
                state.title_status = 'failed'
                self._mark_failed(state, f'Bölüm başlığı çevrilemedi: {e}')

        # 5. Paragraf Çevirileri (Yalnızca Çevrilmemiş/Eksik Satırları Seçen Akıllı Mod)
        _sanitize_untranslated_in_state(state)
        state.current_index = _compute_contiguous_index(state)
        total = state.total_paragraphs

        missing_indices = [
            idx for idx in range(total)
            if state.original_paragraphs[idx].strip()
            and not state.translated_paragraphs[idx].strip()
        ]
        paragraphs_to_translate = [state.original_paragraphs[i] for i in missing_indices]

        if paragraphs_to_translate:
            already_done = total - len(missing_indices)
            active_status_msg = f"Çevriliyor: Arc {arc_number} Bölüm {rel_key_str or chapter_index}"
            self.notify_status(
                f"{active_status_msg} ({len(paragraphs_to_translate)} eksik / {total} toplam paragraf)"
            )
            self.bg_manager.update_progress_notification(
                title=notif_head,
                body=f"Çeviri başladı: {already_done}/{total} prg",
                current=already_done,
                total=total,
            )

            batch_start_t = time.monotonic()
            real_translated_in_session = 0

            def on_chunk_done(chunk_items):
                """Her chunk bittiğinde ilgili indeksleri doldurur ve diske atomik kayıt yapar."""
                nonlocal real_translated_in_session
                chunk_tokens = 0
                for rel_i, res in chunk_items:
                    abs_idx = missing_indices[rel_i]
                    state.translated_paragraphs[abs_idx] = res.translated
                    state.total_duration += res.duration
                    chunk_tokens += res.tokens_used
                    if res.model_used and res.model_used != "none":
                        real_translated_in_session += 1
                        if res.model_used not in state.models_used:
                            state.models_used.append(res.model_used)
                if chunk_tokens > 0:
                    state.api_calls += 1
                    state.total_tokens += chunk_tokens
                    self.session_tokens += chunk_tokens
                # Kesintisiz tamamlanan indeksi güncelle (aradaki paragrafların atlanmasını önler)
                state.current_index = _compute_contiguous_index(state)
                state.text_status = 'completed' if state.current_index == total else 'pending'
                state.status = "in_progress"
                self._invalidate_outputs(state)
                self.checkpoint.save(state)
                self._check_cancelled()

            def on_progress(idx, batch_total, res):
                completed = state.current_index
                pct = int((completed / total) * 100) if total > 0 else 0
                model_label = res.model_used if res.model_used != "none" else "hazırlık"

                # Yalnızca gerçek API çevirisi başladıktan sonra ETA hesapla
                if real_translated_in_session >= 2:
                    elapsed = max(0.1, time.monotonic() - batch_start_t)
                    sec_per_para = elapsed / real_translated_in_session
                    rem_paras_this_ch = max(0, total - completed)
                    est_extra_paras = self._remaining_chapters_after_current * total
                    eta_seconds = (rem_paras_this_ch + est_extra_paras) * sec_per_para
                    eta_str = _format_eta(eta_seconds)
                else:
                    eta_str = "Hesaplanıyor..."

                info = (
                    f"{completed}/{total} prg | Kalan: {eta_str} | "
                    f"{model_label} | {state.total_tokens:,} tok"
                )
                self.notify_status(active_status_msg, log=False)
                if progress_cb:
                    progress_cb(completed, total, info)
                else:
                    self.notify_progress(completed, total, info)

                self.bg_manager.update_progress_notification(
                    title=f"{notif_head} (%{pct})",
                    body=f"Kalan: {eta_str} | {completed}/{total} prg | {state.total_tokens:,} tok",
                    current=completed,
                    total=total,
                )

            # Bölüm içi terminoloji tutarlılığı için sık geçen bilinmeyen özel isim ön taraması
            # (Yalnız yeni veya yarısından fazlası bekleyen bölümlerde çalıştırarak gereksiz kota yakmayı önle)
            remaining_ratio = (len(missing_indices) / total) if total > 0 else 0.0
            if hasattr(self.translator, "pre_scan_chapter_terms") and (already_done == 0 or remaining_ratio >= 0.5):
                try:
                    await self.translator.pre_scan_chapter_terms(
                        original_paragraphs=state.original_paragraphs,
                        source_type=state.source_type,
                        cancel_event=self.cancel_event,
                    )
                except (TranslationCancelledError, APIBudgetError):
                    raise
                except Exception as exc:
                    self.logger.debug(f"Ön terim taraması atlandı: {exc}")

            try:
                await self.translator.translate_batch(
                    paragraphs_to_translate,
                    on_progress=on_progress,
                    source_type=state.source_type,
                    on_chunk_done=on_chunk_done,
                    cancel_event=self.cancel_event,
                )
            except (CheckpointError, APIBudgetError):
                raise
            except (TranslationCancelledError, AllKeysExhaustedError):
                state.current_index = _compute_contiguous_index(state)
                state.status = "interrupted"
                self.checkpoint.save(state)
                raise
            except Exception as e:
                state.current_index = _compute_contiguous_index(state)
                self._mark_failed(state, f"Paragraf çevirisi başarısız: {e}")
                self.notify_status(f"Hata: Bölüm çevirisi tamamlanamadı: {e}")
                return False

            incomplete = [
                idx for idx, paragraph in enumerate(state.original_paragraphs)
                if paragraph.strip()
                and (
                    not state.translated_paragraphs[idx].strip()
                    or (
                        not is_separator_paragraph(paragraph)
                        and is_untranslated_output(
                            paragraph, state.translated_paragraphs[idx], state.source_type
                        )
                    )
                )
            ]
            if incomplete:
                message = f"Eksik çeviri paragrafları: {incomplete[:5]}"
                self._mark_failed(state, message)
                self.notify_status(f"Hata: {message}")
                return False
            self._check_cancelled()

        state.current_index = _compute_contiguous_index(state)
        state.text_status = 'completed' if state.current_index == total else 'pending'
        self.checkpoint.save(state)
        if state.title_status == 'failed' or state.arc_title_status == 'failed':
            self._mark_failed(state, 'Metin korundu; başlık çevirisini yeniden denemek gerekiyor')
            self.notify_status('Hata: Metin kaydedildi; başlık çevirisi tamamlanamadı. Yeniden başlatınca yalnız eksik adımlar denenecek.')
            return False

        # 5.5 Kendi Kendine Öğrenen Sözlük (Bölüm Sonu Yeni Terim Çıkarımı)
        try:
            if paragraphs_to_translate or not text_was_completed:
                await self.translator.extract_new_glossary_terms(
                    original_paragraphs=state.original_paragraphs,
                    translated_paragraphs=state.translated_paragraphs,
                    source_type=state.source_type,
                    cancel_event=self.cancel_event,
                )
        except TranslationCancelledError:
            state.status = "interrupted"
            self.checkpoint.save(state)
            raise
        except APIBudgetError:
            raise
        except Exception as e:
            self.logger.debug(f"Oto-sözlük adımı atlandı: {e}")
        self._check_cancelled()

        return self._finish_outputs(state, relative_index)

    async def translate_arc_range(
        self,
        arc_number: int,
        start,
        end,
        source: Optional[str] = None,
        allow_fallback: Optional[bool] = None,
        range_progress_cb: Optional[Callable[[int, int, str], None]] = None,
        chapter_progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ):
        self._check_cancelled()
        active_source = (source or self.config.source.default_source).lower()
        start_k = normalize_chapter_key(start)
        end_k = normalize_chapter_key(end)
        s_key = chapter_sort_key(start_k)
        e_key = chapter_sort_key(end_k)
        if s_key > e_key:
            raise ValueError('Bölüm aralığının sonu başlangıçtan önce olamaz')
        completed = 0

        self.bg_manager.acquire_locks()
        self.bg_manager.update_progress_notification(
            title=f"EMT Translator - Arc {arc_number} ({start_k}-{end_k})",
            body="Çeviri hazırlığı yapılıyor...",
            indeterminate=True,
        )

        try:
            target_keys: List[str] = []
            if active_source == "wct" and s_key < e_key:
                try:
                    async with WCTScraper(
                        base_url=self.config.source.wct_base_url,
                        delay_between_requests=self.config.scraping.delay_between_pages,
                        max_retries=self.config.scraping.max_retries,
                        cancel_event=self.cancel_event,
                        **({"log": self.logger} if self.services is not None else {}),
                    ) as wct_s:
                        toc_map = await wct_s.fetch_arc_toc(arc_number)
                        target_keys = [
                            k for k in sorted(toc_map.keys(), key=chapter_sort_key)
                            if chapter_in_range(k, start_k, end_k, include_trailing=True)
                        ]
                except TranslationCancelledError:
                    raise
                except Exception:
                    target_keys = []

            if not target_keys and active_source == "syosetu":
                if not self.arc_manager._loaded:
                    self.notify_status("Syosetu bölüm fihristi yükleniyor...")
                    await self.arc_manager.load_chapters(self.config, cancel_event=self.cancel_event)
                if self.arc_manager._loaded:
                    target_keys = self.arc_manager.get_chapter_keys_in_range(arc_number, start_k, end_k)

            if not target_keys:
                target_keys = fallback_range(start_k, end_k)

            total = max(1, len(target_keys))
            chapters = self.arc_manager.get_chapters_in_arc(arc_number) if self.arc_manager._loaded else []
            title_display = chapters[0].arc_title if chapters else f"Arc {arc_number}"

            self.notify_status(
                f"Başlatıldı: {title_display} (Bölüm {start_k}-{end_k}, Toplam {total} bölüm) | Kaynak: {active_source.upper()}"
            )

            exhausted = False
            for idx_in_range, i in enumerate(target_keys, start=1):
                self._check_cancelled()
                self._range_prefix = f"[{idx_in_range}/{total} Blm]"
                self._remaining_chapters_after_current = max(0, total - idx_in_range)
                global_idx = (
                    (self.arc_manager.get_global_index(arc_number, i) or 0)
                    if self.arc_manager._loaded
                    else 0
                )

                if range_progress_cb:
                    range_progress_cb(
                        completed,
                        total,
                        f"Arc {arc_number} Bölüm {i} ({idx_in_range}/{total})",
                    )

                try:
                    success = await self.translate_chapter(
                        chapter_index=global_idx,
                        relative_index=i,
                        arc_number=arc_number,
                        source=active_source,
                        allow_fallback=allow_fallback,
                        progress_cb=chapter_progress_cb,
                    )
                    if success:
                        completed += 1
                except (CheckpointError, APIBudgetError) as exc:
                    self.notify_status(f"Çeviri durduruldu: {exc}")
                    self.bg_manager.finish_notification(
                        title="EMT Translator - Kayıt Hatası",
                        body="Çeviri durduruldu; kayıt hatasını kontrol edip yeniden deneyin.",
                        success=False,
                    )
                    raise
                except AllKeysExhaustedError:
                    exhausted = True
                    self.notify_status(f"API Kotaları Tükendi! Tamamlanan: {completed}/{total} bölüm.")
                    self.bg_manager.finish_notification(
                        title="EMT Translator - Kota Doldu",
                        body=f"API kotaları tükendi ({completed}/{total} bölüm tamamlandı).",
                        success=False,
                    )
                    break
                except TranslationCancelledError:
                    self.notify_status("Çeviri kesildi; ilerleme kaydedildi.")
                    self.bg_manager.finish_notification(
                        title="EMT Translator - Çeviri Durduruldu",
                        body=f"İlerleme kaydedildi ({completed}/{total} bölüm tamamlandı).",
                        success=False,
                    )
                    raise
                except Exception as e:
                    self.notify_status(f"Bölüm {i} işlenirken hata oluştu: {e}")

            if range_progress_cb:
                range_progress_cb(
                    completed,
                    total,
                    f"Kota doldu: {completed}/{total} bölüm" if exhausted else f"Tamamlandı: {completed}/{total} bölüm",
                )

            if exhausted:
                return

            summary_msg = (
                f"İşlem bitti: {completed}/{total} bölüm çevrildi | "
                f"Toplam Oturum: {self.session_tokens:,} token"
            )
            self.notify_status(summary_msg)
            notif_title = (
                f"[Tamam] Çeviri Tamamlandı (Arc {arc_number})"
                if completed > 0
                else f"Çeviri Tamamlanamadı (Arc {arc_number})"
            )
            self.bg_manager.finish_notification(
                title=notif_title,
                body=f"{completed}/{total} bölüm EPUB olarak kaydedildi ({self.session_tokens:,} token).",
                success=(completed > 0),
            )
        finally:
            self._range_prefix = ""
            self._remaining_chapters_after_current = 0
            self.bg_manager.release_locks()

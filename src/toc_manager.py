"""
EMT Translator - Bölüm Fihristi (TOC) ve Kalıcı Başlık Çevirisi Yöneticisi
WCT ve Syosetu bölüm/Arc listelerini çeker, başlık çevirilerini diske (chapter_titles_cache.json)
kaydeder ve yalnızca yeni çıkan / çevrilmemiş bölüm başlıklarını toplu (batch) olarak çevirir.
"""

import asyncio
import json
import os
import re
import tempfile
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from .api_manager import APIKeyManager
from .config import Config, get_config, get_platform_paths, _atomic_write_json, _settings_write_lock
from .chapter_identity import ChapterKey, chapter_sort_key, resolve_legacy_key
from .glossary import get_glossary
from .logger import get_logger
from .job_coordinator import owned_job
from .rate_limiter import get_rate_limiter, interruptible_sleep
from .scraper import SyosetuScraper, WCTScraper, format_fixed_turkish_title, strip_raw_title_prefix
from .translator import _post_json_sync, has_untranslated_cjk, is_untranslated_output
from .gemini_client import GeminiClient, extract_text, parse_numbered_response
from .exceptions import (
    AllKeysExhaustedError,
    APIBudgetError,
    APIHTTPError,
    APIPairUnavailableError,
    APITransportError,
    EmptyResponseError,
    RateLimitError,
    TranslationCancelledError,
    TranslationError,
)

logger = get_logger()

TITLES_CACHE_FILENAME = "chapter_titles_cache.json"

DEFAULT_ARC_TITLES_TR: Dict[int, str] = {
    1: "Arc 1: Çalkantılı Başkent Günü",
    2: "Arc 2: Malikânedeki Çalkantılı Hafta",
    3: "Arc 3: Kraliyet Başkenti'ne Dönüş",
    4: "Arc 4: Ebedi Sözleşme",
    5: "Arc 5: Tarihi Yazan Yıldızlar",
    6: "Arc 6: Anıların Koridoru",
    7: "Arc 7: Kurtlar Ülkesi",
    8: "Arc 8: Vincent Vollachia",
    9: "Arc 9: İsimsiz Yıldızın Işığı",
    10: "Arc 10: Aslan Kralın Ülkesi"
}


@dataclass
class TOCEntry:
    arc_number: int
    chapter_key: str
    original_title: str
    translated_title: str = ""
    source_type: str = "wct"
    url: str = ""
    update_date: str = ""
    is_interlude: bool = False


class TOCManager:
    """Hem WCT hem Syosetu fihristini ve çevrilmiş başlıkları kalıcı olarak yöneten sınıf."""

    def __init__(self, cache_dir: Optional[Path] = None, *, services=None, log=None):
        self.services = services
        self.logger = logger if log is None else log
        if cache_dir is None:
            _, internal_dir, _, _, _ = get_platform_paths()
            cache_dir = internal_dir
        self.cache_path = Path(cache_dir) / TITLES_CACHE_FILENAME
        self._legacy_data = None
        self._identity_error = None
        self._disk_signature = None
        self.data: Dict[str, dict] = {
            "arc_titles": {str(k): v for k, v in DEFAULT_ARC_TITLES_TR.items()},
            "wct": {},
            "syosetu": {},
            '_chapter_identity_version': 2,
            'catalogs': {},
        }
        self._load()

    def _load(self):
        if not self.cache_path.exists():
            return
        try:
            with self.cache_path.open('rb') as stream:
                loaded = json.loads(stream.read().decode('utf-8'))
                stat = os.fstat(stream.fileno())
                self._disk_signature = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
            if not isinstance(loaded, dict):
                raise ValueError('Fihrist kökü JSON nesnesi olmalı')
            if isinstance(loaded, dict):
                self._legacy_data = None
                version = loaded.get('_chapter_identity_version', 1)
                if version not in (1, 2):
                    raise ValueError('Fihrist kimlik sürümü desteklenmiyor')
                if version == 1:
                    original = loaded
                    loaded = dict(loaded)
                    for source in ('wct', 'syosetu'):
                        migrated_arcs = {}
                        for arc, entries in loaded.get(source, {}).items():
                            migrated = {}
                            for key, info in entries.items():
                                new_key = resolve_legacy_key(key, info.get('orig', ''), info.get('url', ''))
                                if new_key in migrated:
                                    raise ValueError('Fihrist kimlik migrasyonunda çakışma; eski dosya korundu')
                                entry = dict(info)
                                if new_key != key and entry.get('tr'):
                                    entry['tr'] = format_fixed_turkish_title(new_key, entry['tr'])
                                migrated[new_key] = entry
                            migrated_arcs[arc] = migrated
                        loaded[source] = migrated_arcs
                    self._legacy_data = original
                if "arc_titles" in loaded and isinstance(loaded["arc_titles"], dict):
                    self.data["arc_titles"].update(loaded["arc_titles"])
                for src in ("wct", "syosetu"):
                    if not isinstance(loaded.get(src, {}), dict):
                        raise ValueError('Fihrist kaynak verisi JSON nesnesi olmalı')
                    self.data[src] = loaded.get(src, {})
                self.data['catalogs'] = loaded.get('catalogs', {}) if isinstance(loaded.get('catalogs', {}), dict) else {}
                self._identity_error = None
        except Exception as e:
            self._identity_error = 'Fihrist önbelleği doğrulanamadı; dosya korunarak inceleme gerekiyor'
            self.logger.debug(f"Fihrist önbelleği okunamadı: {e}")

    def _ensure_identity(self):
        if self._identity_error:
            raise ValueError(self._identity_error)

    @staticmethod
    def _source_key(source):
        if not isinstance(source, str) or source.lower() not in {'wct', 'syosetu'}:
            raise ValueError('Kaynak wct veya syosetu olmalı')
        return source.lower()

    def _signature(self):
        try:
            stat = self.cache_path.stat()
            return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino
        except FileNotFoundError:
            return None

    def _reload_if_changed(self):
        signature = self._signature()
        if signature != self._disk_signature:
            if signature is None:
                self.data['wct'] = {}; self.data['syosetu'] = {}; self.data['catalogs'] = {}
                self._disk_signature = None
                self._legacy_data = None
                self._identity_error = None
            else:
                self._load()

    def save(self):
        try:
            with _settings_write_lock(self.cache_path):
                if self._signature() != self._disk_signature:
                    raise OSError('Fihrist başka bir işlemde güncellendi; güncel önbelleği yükleyip yeniden deneyin')
                return self._save_locked()
        except Exception as exc:
            self.logger.error('Fihrist kaydedilemedi: %s', exc)
            return False

    def _save_locked(self):
        try:
            self._ensure_identity()
            if self._legacy_data is not None:
                backup = self.cache_path.with_name(self.cache_path.name + '.identity-v1.backup')
                if not backup.exists():
                    _atomic_write_json(backup, self._legacy_data)
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{self.cache_path.name}.",
                suffix=".tmp",
                dir=self.cache_path.parent,
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=2)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError as sync_exc:
                        import errno as _errno
                        if sync_exc.errno not in (_errno.EINVAL, _errno.EROFS, _errno.EBADF):
                            raise
                os.replace(temp_name, self.cache_path)
            finally:
                Path(temp_name).unlink(missing_ok=True)
            self._legacy_data = None
            self._disk_signature = self._signature()
            return True
        except Exception as e:
            self.logger.error(f"Fihrist önbelleği kaydedilemedi: {e}")
            return False

    def get_arc_title_tr(self, arc_number: int) -> str:
        self._reload_if_changed()
        return self.data["arc_titles"].get(str(arc_number), f"Arc {arc_number}")

    def get_available_arcs(self, source: Optional[str] = None) -> List[int]:
        """Return verified baseline arcs plus any newer arcs discovered with real chapters."""
        self._reload_if_changed()
        arcs = set(DEFAULT_ARC_TITLES_TR.keys())
        sources = (self._source_key(source),) if source else ("wct", "syosetu")
        for src in sources:
            src_map = self.data.get(src)
            if isinstance(src_map, dict):
                for arc_str, chapters in src_map.items():
                    if isinstance(chapters, dict) and chapters:
                        try:
                            arc_num = int(arc_str)
                            if arc_num >= 1:
                                arcs.add(arc_num)
                        except (TypeError, ValueError):
                            pass
            cat_map = (self.data.get("catalogs") or {}).get(src)
            if isinstance(cat_map, dict):
                for arc_str, meta in cat_map.items():
                    if isinstance(meta, dict) and meta.get("keys"):
                        try:
                            arc_num = int(arc_str)
                            if arc_num >= 1:
                                arcs.add(arc_num)
                        except (TypeError, ValueError):
                            pass
        return sorted(arcs)

    def get_cached_entries(self, source: str, arc_number: int) -> List[TOCEntry]:
        self._reload_if_changed()
        self._ensure_identity()
        src_key = self._source_key(source)
        arc_map = self.data.get(src_key, {}).get(str(arc_number), {})
        active_keys = self.get_catalog_keys(src_key, arc_number)
        entries: List[TOCEntry] = []
        for ch_key, info in arc_map.items():
            if active_keys is not None and ch_key not in active_keys:
                continue
            entries.append(
                TOCEntry(
                    arc_number=arc_number,
                    chapter_key=ch_key,
                    original_title=info.get("orig", ""),
                    translated_title=info.get("tr", ""),
                    source_type=src_key,
                    url=info.get("url", ""),
                    update_date=info.get("date", ""),
                    is_interlude=bool(ChapterKey.parse(ch_key).suffix) or ch_key == '0',
                )
            )
        entries.sort(key=lambda x: chapter_sort_key(x.chapter_key))
        return entries

    def get_catalog_keys(self, source: str, arc_number: int) -> Optional[List[str]]:
        """None means partial/unverified cache; a list is a complete snapshot."""
        self._reload_if_changed()
        self._ensure_identity()
        source = self._source_key(source)
        catalogs = self.data.get('catalogs', {})
        source_meta = catalogs.get(source, {}) if isinstance(catalogs, dict) else {}
        meta = source_meta.get(str(arc_number), {}) if isinstance(source_meta, dict) else {}
        if not isinstance(meta, dict) or meta.get('complete') is not True:
            return None
        keys = meta.get('keys')
        entries = self.data.get(source, {}).get(str(arc_number), {})
        if (not isinstance(keys, list) or not keys
                or any(not isinstance(key, str) or key not in entries for key in keys)
                or len(keys) != len(set(keys))):
            return None
        try:
            return sorted(keys, key=chapter_sort_key)
        except ValueError:
            return None

    @owned_job("toc-cache", lambda self: self.cache_path.parent)
    async def fetch_and_merge_toc(
        self,
        source: str,
        arc_number: int,
        config: Optional[Config] = None,
        cancel_event=None,
    ) -> List[TOCEntry]:
        if self.services is not None:
            cancel_event = self.services.cancellation(cancel_event)
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError()
        self._reload_if_changed()
        self._ensure_identity()
        cfg = config or (self.services.get_config() if self.services is not None else get_config())
        src_key = self._source_key(source)
        arc_str = str(arc_number)

        if src_key == "wct":
            async with WCTScraper(
                base_url=cfg.source.wct_base_url,
                delay_between_requests=0.5,
                max_retries=2,
                cancel_event=cancel_event,
                **({"log": self.logger} if self.services is not None else {}),
            ) as wct:
                ch_infos = await wct.fetch_arc_toc_with_titles(arc_number)
        else:
            async with SyosetuScraper(
                delay_between_requests=0.5,
                max_retries=2,
                cancel_event=cancel_event,
                **({"log": self.logger} if self.services is not None else {}),
            ) as syo:
                # Tail-first helpers can miss the beginning of a long Arc.
                all_infos = await syo.get_chapter_list()
                ch_infos = [chapter for chapter in all_infos if chapter.arc_number == arc_number]

        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError()
        return self._merge_catalog(src_key, arc_number, ch_infos)

    @owned_job("toc-cache", lambda self: self.cache_path.parent)
    async def merge_catalog(self, source, arc_number, chapters, cancel_event=None):
        """Publish an already fetched complete catalog without fetching it twice."""
        return self._merge_catalog(self._source_key(source), arc_number, chapters)

    def _merge_catalog(self, src_key, arc_number, ch_infos):
        self._reload_if_changed()
        self._ensure_identity()
        arc_str = str(arc_number)
        candidate = deepcopy(self.data)
        existing_arc_map = candidate.setdefault(src_key, {}).setdefault(arc_str, {})
        keys = [chapter.chapter_key or str(chapter.index) for chapter in ch_infos]
        if not keys or len(keys) != len(set(keys)):
            raise ValueError('Tam fihrist boş veya yinelenen bölüm kimliği içeriyor; eski önbellek korundu')
        for key in keys:
            chapter_sort_key(key)
        for ch in ch_infos:
            k = ch.chapter_key or str(ch.index)
            prev = existing_arc_map.get(k, {})
            prev_tr = prev.get("tr", "")
            if prev.get("orig") != ch.title:
                prev_tr = ""
            existing_arc_map[k] = {
                "orig": ch.title,
                "tr": prev_tr,
                "url": ch.url,
                "date": ch.update_date,
            }

        candidate.setdefault('catalogs', {}).setdefault(src_key, {})[arc_str] = {
            'complete': True, 'keys': sorted(keys, key=chapter_sort_key),
            'fetched_at': datetime.now(timezone.utc).isoformat(),
        }
        previous = self.data
        self.data = candidate
        if not self.save():
            self.data = previous
            raise OSError('Tam fihrist kaydedilemedi; eski önbellek korundu')
        return self.get_cached_entries(src_key, arc_number)

    @owned_job("toc-cache", lambda self: self.cache_path.parent)
    async def translate_missing_titles(
        self,
        source: str,
        arc_number: int,
        config: Optional[Config] = None,
        progress_cb=None,
        cancel_event=None,
    ) -> int:
        if self.services is not None:
            cancel_event = self.services.cancellation(cancel_event)
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError()
        self._reload_if_changed()
        self._ensure_identity()
        cfg = deepcopy(config or (self.services.get_config() if self.services is not None else get_config()))
        if not cfg.api_keys:
            raise RuntimeError("Başlıkları çevirmek için önce Ayarlar sekmesinden API anahtarı girin.")

        src_key = self._source_key(source)
        arc_str = str(arc_number)
        arc_map = self.data.get(src_key, {}).get(arc_str, {})
        if not arc_map:
            return 0

        active_keys = self.get_catalog_keys(src_key, arc_number)
        active_set = set(active_keys) if active_keys is not None else None
        missing_keys = [
            k for k, v in sorted(arc_map.items(), key=lambda x: chapter_sort_key(x[0]))
            if (active_set is None or k in active_set)
            and v.get("orig")
            and (not v.get("tr") or has_untranslated_cjk(v.get("tr", "")))
        ]
        if not missing_keys:
            return 0

        if self.services is not None:
            api_mgr = APIKeyManager.from_config(cfg, directory=self.services.paths[1], log=self.logger)
            limiter = self.services.rate_limiter
        else:
            api_mgr = APIKeyManager.from_config(cfg)
            limiter = get_rate_limiter(cfg.rate_limit.rpm, cfg.rate_limit.delay_between_requests)
        post = self.services.post_json if self.services is not None else None
        client = GeminiClient(api_mgr, limiter, post=post if post is not None else lambda *a, **kw: _post_json_sync(*a, **kw))
        glossary = None
        if cfg.glossary.enabled:
            try:
                glossary = (self.services.get_glossary(cfg.glossary.path) if self.services is not None
                            else get_glossary(cfg.glossary.path))
            except Exception:
                pass

        translated_count = 0
        batch_size = 25
        total_missing = len(missing_keys)
        last_error = None
        max_attempts = max(6, len(api_mgr.model_configs))
        distinct_models = {c.model_name for c in api_mgr.model_configs}
        overload_budget = max(8, len(distinct_models) * 3)

        for start_i in range(0, total_missing, batch_size):
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            batch_k = missing_keys[start_i : start_i + batch_size]
            lines = []
            raw_joined = []
            pending_indices = set()
            for idx, k in enumerate(batch_k, start=1):
                orig_t = arc_map[k]["orig"]
                core_t = strip_raw_title_prefix(orig_t)
                if not core_t:
                    arc_map[k]["tr"] = format_fixed_turkish_title(k, "")
                    translated_count += 1
                    continue
                raw_joined.append(core_t)
                proc_t = glossary.pre_process(core_t, safe_only=True) if (glossary and src_key == "syosetu") else core_t
                lines.append(f"[{idx}] {proc_t}")
                pending_indices.add(idx - 1)

            if not lines:
                if not self.save():
                    raise OSError('Başlıklar kaydedilemedi; fihristi yenileyip yeniden deneyin')
                continue

            ctx_terms = glossary.get_compact_context("\n".join(raw_joined)) if glossary else ""
            sys_inst = (
                "Sen Re:Zero web romanı çevirmenisin. Sana verilen numaralı bölüm başlıklarını "
                "doğal ve akıcı bir Türkçeye çevir. Başlık metnine fazladan 'Bölüm X:' öneki ekleme; "
                "yalnızca saf Türkçe başlığı [numara] Çeviri formatında döndür."
            )
            if ctx_terms:
                sys_inst += f"\n\n{ctx_terms}"

            prompt = (
                "Aşağıdaki bölüm başlıklarının tamamını Türkçeye çevir:\n\n"
                + "\n".join(lines)
            )

            payload = {
                "systemInstruction": {"parts": [{"text": sys_inst}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": 4096},
            }

            failed_models = set()
            overloads = 0
            attempt = 0
            while attempt < max_attempts:
                if not pending_indices:
                    break
                # Tamamlanan başlıkları yeniden gönderme; kaynak indeksini koru.
                remaining_lines = [line for line in lines
                                   if int(line.split("]", 1)[0][1:]) - 1 in pending_indices]
                batch_prompt = "Aşağıdaki bölüm başlıklarını Türkçeye çevir:\n\n" + "\n".join(remaining_lines)
                payload["contents"][0]["parts"][0]["text"] = batch_prompt
                fallback_payload = {
                    "contents": [{"role": "user", "parts": [{"text": f"{sys_inst}\n\n{batch_prompt}"}]}],
                    "generationConfig": {"temperature": 0.2, "maxOutputTokens": 4096},
                }
                key_cfg = None
                try:
                    key_cfg = await api_mgr.get_next_async(
                        is_fallback=(attempt > 0), cancel_event=cancel_event,
                        exclude_models=failed_models)
                    if key_cfg.model_name in failed_models:
                        failed_models.clear()
                    resp = await client.generate(
                        key_cfg, payload, cancel_event=cancel_event, timeout=45.0,
                        fallback_payload=fallback_payload,
                    )
                    expected_1based = sorted(i + 1 for i in pending_indices)
                    parsed = parse_numbered_response(
                        extract_text(resp), len(batch_k), expected_indices=expected_1based
                    )
                    pending_before = len(pending_indices)
                    for index, tr_title in parsed.items():
                        b_idx = index - 1
                        tr_title = tr_title.strip().strip('"\'')
                        if glossary:
                            tr_title = glossary.post_process(tr_title)
                        if b_idx in pending_indices and not is_untranslated_output(
                                strip_raw_title_prefix(arc_map[batch_k[b_idx]]["orig"]), tr_title, src_key):
                            target_k = batch_k[b_idx]
                            arc_map[target_k]["tr"] = format_fixed_turkish_title(target_k, tr_title)
                            translated_count += 1
                            pending_indices.remove(b_idx)
                    if pending_indices and len(pending_indices) < pending_before and not self.save():
                        raise OSError('Başlıklar kaydedilemedi')
                    if pending_indices and len(pending_indices) == pending_before:
                        failed_models.add(key_cfg.model_name)
                except (TranslationCancelledError, AllKeysExhaustedError, APIBudgetError):
                    # Önceki başarılı kısmi yanıtları saklamaya çalış ama asıl hatayı maskeleme.
                    try:
                        if not self.save():
                            self.logger.error('Kesinti sırasında kısmi başlıklar kaydedilemedi.')
                    except Exception as save_exc:
                        self.logger.error('Kesinti sırasında kısmi başlık kaydı başarısız: %s', save_exc)
                    raise
                except APIPairUnavailableError as exc:
                    last_error = exc
                    await interruptible_sleep(0.25, cancel_event)
                    continue
                except RateLimitError as exc:
                    last_error = exc
                    wait_s = limiter.report_rate_limit_error()
                    if attempt + 1 < max_attempts:
                        await interruptible_sleep(min(wait_s, 1.5), cancel_event)
                except APIHTTPError as exc:
                    last_error = exc
                    self.logger.warning("Fihrist başlık HTTP hatası (%s): %s",
                                        key_cfg.model_name if key_cfg else "-", exc)
                    if 500 <= exc.status_code < 600 and overloads < overload_budget:
                        overloads += 1
                        await interruptible_sleep(1.0, cancel_event)
                        continue
                    if attempt + 1 < max_attempts:
                        await client.pause_before_retry(attempt, cancel_event)
                except (EmptyResponseError, APITransportError, Exception) as exc:
                    last_error = exc
                    if key_cfg is not None:
                        failed_models.add(key_cfg.model_name)
                    self.logger.warning("Fihrist başlık denemesi başarısız: %s", exc)
                    if attempt + 1 < max_attempts:
                        await client.pause_before_retry(attempt, cancel_event)
                attempt += 1

            if not self.save():
                raise OSError('Başlıklar kaydedilemedi; fihristi yenileyip yeniden deneyin')
            if progress_cb:
                progress_cb(min(start_i + batch_size, total_missing), total_missing)

        if translated_count == 0 and last_error is not None:
            raise TranslationError(
                'TOC_TITLE_TRANSLATION_FAILED',
                f'Fihrist başlıkları çevrilemedi: {last_error}',
            )

        return translated_count


_toc_manager: Optional[TOCManager] = None


def get_toc_manager() -> TOCManager:
    global _toc_manager
    if _toc_manager is None:
        _toc_manager = TOCManager()
    return _toc_manager

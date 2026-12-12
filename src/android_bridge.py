"""Pure-Python JSON bridge for the native Jetpack Compose + Chaquopy Android UI.

All methods return JSON strings and never leak raw API keys or secrets.
Designed to be 100% unit-testable on desktop without Kivy or Android runtime.
"""
import asyncio
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import __version__
from .chapter_identity import chapter_sort_key, normalize_chapter_key
from .config import DEFAULT_GEMINI_MODELS
from .epub_builder import build_arc_omnibus_epub, build_epub_from_state, get_epub_path
from .exceptions import TranslationCancelledError
from .session import AppSession
from .translation_controller import TranslationController
from .translator import is_separator_paragraph
from .update_checker import CHECK_INTERVAL_OPTIONS, get_interval_label


def _json_ok(**payload: Any) -> str:
    data = {"ok": True}
    data.update(payload)
    return json.dumps(data, ensure_ascii=False)


def _json_err(message: str, code: str = "error") -> str:
    return json.dumps({"ok": False, "code": code, "error": str(message)}, ensure_ascii=False)


def _mask_key(key: str) -> str:
    clean = str(key or "").strip()
    if len(clean) <= 8:
        return "••••"
    return f"{clean[:4]}…{clean[-4:]}"


def _parse_range(text: str):
    clean = str(text or "").strip()
    if not clean:
        raise ValueError("Geçersiz bölüm aralığı")
    if "-" in clean:
        s_raw, e_raw = [p.strip() for p in clean.split("-", 1)]
    else:
        s_raw = e_raw = clean
    start, end = normalize_chapter_key(s_raw), normalize_chapter_key(e_raw)
    if chapter_sort_key(end) < chapter_sort_key(start):
        raise ValueError("Bitiş bölümü başlangıçtan küçük olamaz")
    return start, end


class EMTBridge:
    """Thread-safe facade over AppSession for Kotlin/Chaquopy callers."""

    def __init__(self, data_root: str, assets_root: Optional[str] = None):
        self._root = Path(data_root)
        self._root.mkdir(parents=True, exist_ok=True)
        if assets_root:
            self._seed_bundled_assets(Path(assets_root))
            try:
                os.chdir(str(self._root))
            except OSError:
                pass
        self.session = AppSession(root=self._root)
        self._lock = threading.RLock()
        self._cancel_event = threading.Event()
        self._is_running = False
        self._worker: Optional[threading.Thread] = None
        self._recent_logs: List[str] = []
        self._progress: Dict[str, Any] = {
            "is_running": False,
            "status": "Kaynak ve bölüm seçip başlayabilirsiniz.",
            "badge": "HAZIR",
            "percent": 0,
            "detail": "",
            "active_model": (self._current_models() or DEFAULT_GEMINI_MODELS)[0],
        }
        self._event_cb: Optional[Callable[[str], None]] = None

    def _seed_bundled_assets(self, assets_dir: Path):
        """Ensure bundled read-only data files exist in data_root without overwriting user data."""
        for filename in ("glossary.json", "character_voices.json", "config.json"):
            src = assets_dir / filename
            dst = self._root / filename
            if src.is_file() and not dst.exists():
                try:
                    shutil.copy2(src, dst)
                except OSError:
                    pass

    def _all_api_keys(self, cfg=None) -> List[str]:
        c = cfg or self.session.get_config(reload=True)
        return [str(entry.key) for entry in getattr(c, "api_keys", ()) if getattr(entry, "key", "")]

    def _current_models(self) -> List[str]:
        try:
            cfg = self.session.get_config(reload=True)
            return list(getattr(getattr(cfg, "api", None), "models", None) or DEFAULT_GEMINI_MODELS)
        except Exception:
            return list(DEFAULT_GEMINI_MODELS)

    def _emit(self, event_type: str, **payload: Any):
        cb = self._event_cb
        if cb is None:
            return
        data = json.dumps({"type": event_type, **payload}, ensure_ascii=False)
        try:
            if hasattr(cb, "onEvent"):
                cb.onEvent(data)
            elif callable(cb):
                cb(data)
        except Exception:
            pass

    def _append_log(self, msg: str):
        line = str(msg or "").strip()
        if not line:
            return
        with self._lock:
            self._recent_logs.append(line)
            if len(self._recent_logs) > 200:
                self._recent_logs = self._recent_logs[-200:]
        self._emit("log", message=line)

    # ---------------- BOOTSTRAP & RESUME ----------------

    def get_bootstrap_state(self) -> str:
        try:
            settings = self.session.load_user_settings() or {}
            cfg = self.session.get_config(reload=True)
            key_count = len(self._all_api_keys(cfg))
            default_src = getattr(getattr(cfg, "source", None), "default_source", None) or "syosetu"
            source = str(settings.get("ui_selected_source") or default_src).lower()
            if source not in ("wct", "syosetu"):
                source = "syosetu"
            arc = int(settings.get("ui_translate_arc") or settings.get("last_active_arc") or 10)
            resume = self._build_resume_dict(source)
            with self._lock:
                prog = dict(self._progress)
                logs = list(self._recent_logs[-40:])
            return _json_ok(
                version=__version__,
                ui_theme=str(settings.get("ui_theme") or "emilia"),
                ui_reader_theme=str(settings.get("ui_reader_theme") or "same"),
                ui_reader_font_size=int(settings.get("ui_reader_font_size") or 16),
                selected_source=source,
                selected_arc=arc,
                api_key_count=key_count,
                resume=resume,
                progress=prog,
                logs=logs,
                available_arcs=self._available_arcs(source),
            )
        except Exception as exc:
            return _json_err(str(exc))

    def _available_arcs(self, source: str) -> List[int]:
        try:
            arcs = self.session.get_toc_manager().get_available_arcs(source=source)
            return list(arcs) if arcs else list(range(1, 11))
        except Exception:
            return list(range(1, 11))

    def _build_resume_dict(self, source: str) -> Dict[str, Any]:
        target = self.session.get_resume_target(source=source)
        return {
            "source": source,
            "arc": int(getattr(target, "arc", 10) or 10),
            "chapter_key": str(getattr(target, "chapter_key", "1") or "1"),
            "has_history": bool(getattr(target, "has_history", False)),
            "last_completed_arc": getattr(target, "last_completed_arc", None),
            "last_completed_key": getattr(target, "last_completed_key", None),
            "reason": str(getattr(target, "reason", "") or ""),
        }

    def get_resume_summary(self, source: str = "syosetu") -> str:
        try:
            src = "wct" if str(source).lower() == "wct" else "syosetu"
            return _json_ok(resume=self._build_resume_dict(src), available_arcs=self._available_arcs(src))
        except Exception as exc:
            return _json_err(str(exc))

    # ---------------- TRANSLATION ----------------

    def start_translation(self, source: str, arc: int, range_text: str, event_cb=None) -> str:
        src = "wct" if str(source).lower() == "wct" else "syosetu"
        try:
            arc_num = int(arc)
            start_key, end_key = _parse_range(range_text)
        except Exception as exc:
            return _json_err(str(exc), code="invalid_range")

        with self._lock:
            if self._is_running:
                return _json_err("Zaten aktif bir çeviri işi var.", code="busy")
            cfg = self.session.get_config(reload=True)
            if not self._all_api_keys(cfg):
                return _json_err("Önce Ayarlar'dan en az bir Gemini API anahtarı ekleyin.", code="no_api_key")
            if not self.session.translation_lock.acquire(blocking=False):
                return _json_err("Zaten aktif bir çeviri işi var.", code="busy")
            self._is_running = True
            self._cancel_event.clear()
            self._event_cb = event_cb
            self._progress.update({
                "is_running": True,
                "status": f"Başlatılıyor: Arc {arc_num} · Bölüm {start_key}",
                "badge": "ÇEVRİLİYOR",
                "percent": 0,
                "detail": f"{src.upper()} · {start_key}" + (f"–{end_key}" if end_key != start_key else ""),
            })

        self.session.save_user_settings({"ui_selected_source": src, "ui_translate_arc": arc_num})

        def _on_status(text: str, **_kwargs):
            with self._lock:
                self._progress["status"] = str(text)
            self._emit("status", status=str(text))

        def _on_progress(current: int, total: int, **_kwargs):
            pct = int(round((current / total) * 100)) if total > 0 else 0
            detail = f"{current} / {total} paragraf"
            with self._lock:
                self._progress["percent"] = pct
                self._progress["detail"] = detail
            self._emit("progress", current=current, total=total, percent=pct, detail=detail)

        def _on_range(cur_ch: int, tot_ch: int, label: str = "", **_kwargs):
            self._emit("range", current=cur_ch, total=tot_ch, label=str(label))

        lock_released = {"done": False}

        def _release_lock():
            with self._lock:
                if lock_released["done"]:
                    return
                lock_released["done"] = True
            try:
                self.session.translation_lock.release()
            except RuntimeError:
                pass

        def _on_finished():
            _release_lock()
            with self._lock:
                self._is_running = False
                self._progress["is_running"] = False
                if self._cancel_event.is_set():
                    self._progress["badge"] = "DURDURULDU"
                else:
                    self._progress["badge"] = "TAMAMLANDI"
                    self._progress["percent"] = 100
                snap = dict(self._progress)
            self._emit("finished", progress=snap)

        controller = TranslationController(
            config_provider=lambda: self.session.get_config(reload=True),
            pipeline_factory=lambda **kw: self.session.create_pipeline(**kw),
            cancel_event=self._cancel_event,
            status_callback=_on_status,
            progress_callback=_on_progress,
            range_callback=_on_range,
            log_callback=self._append_log,
            release_job=_release_lock,
            on_finished=_on_finished,
        )

        active_models = self._current_models()
        keys = self._all_api_keys(cfg)
        primary_key = keys[0] if keys else ""

        def _run():
            try:
                controller.run(
                    primary_key,
                    active_models,
                    src,
                    arc_num,
                    start_key,
                    end_key,
                )
            except TranslationCancelledError:
                self._append_log("[İptal] Çeviri durduruldu; ilerleme kaydedildi.")
            except Exception as exc:
                self._append_log(f"[Hata] {exc}")
                with self._lock:
                    self._progress["status"] = str(exc)
                    self._progress["badge"] = "HATA"
                self._emit("error", message=str(exc))

        self._worker = threading.Thread(target=_run, name="emt-bridge-translate", daemon=True)
        self._worker.start()
        return _json_ok(started=True, source=src, arc=arc_num, start_key=start_key, end_key=end_key)

    def stop_translation(self) -> str:
        self._cancel_event.set()
        with self._lock:
            self._progress["status"] = "Durduruluyor…"
            self._progress["badge"] = "DURDURULUYOR"
        self._emit("status", status="Durduruluyor…")
        return _json_ok(cancelling=True)

    def cancel_translation(self) -> str:
        return self.stop_translation()

    def get_translation_progress(self) -> str:
        with self._lock:
            return _json_ok(progress=dict(self._progress), logs=list(self._recent_logs[-40:]))

    # ---------------- TOC (BÖLÜMLER) ----------------

    def get_toc_chapters(self, source: str = "syosetu", arc: int = 10, filter_mode: str = "all", query: str = "") -> str:
        return self.get_toc_entries(source=source, arc=arc, filter_mode=filter_mode, query=query)

    def get_toc_entries(self, source: str = "syosetu", arc: int = 10, filter_mode: str = "all", query: str = "") -> str:
        try:
            src = "wct" if str(source).lower() == "wct" else "syosetu"
            arc_num = int(arc)
            toc = self.session.get_toc_manager()
            entries = toc.get_cached_entries(src, arc_num) or []
            cp_mgr = self.session.checkpoint_manager()
            read_store = self.session.get_read_status_store()
            summaries = sorted(
                cp_mgr.list_summaries(),
                key=lambda s: (int(s.arc_number), chapter_sort_key(s.chapter_key)),
                reverse=True,
            )
            done_keys = {}
            for s in summaries:
                if s.arc_number == arc_num and s.source_type == src:
                    done_keys[str(s.chapter_key)] = s

            q = str(query or "").strip().lower()
            items = []
            done_count = 0
            for e in entries:
                key = str(e.chapter_key)
                summ = done_keys.get(key)
                is_done = bool(summ and summ.is_complete)
                pct = int(round(summ.progress_percent)) if summ else 0
                status = "completed" if is_done else ("partial" if summ else "pending")
                is_read = bool(read_store.is_read(summ.chapter_id)) if summ else False
                if is_done:
                    done_count += 1
                if filter_mode == "done" and not is_done:
                    continue
                if filter_mode == "pending" and is_done:
                    continue
                title = str(
                    getattr(e, "translated_title", "")
                    or getattr(e, "original_title", "")
                    or f"Bölüm {key}"
                )
                if q and q not in key.lower() and q not in title.lower():
                    continue
                items.append({
                    "chapter_key": key,
                    "title": title,
                    "status": status,
                    "is_done": is_done,
                    "is_read": is_read,
                    "progress_percent": pct,
                    "chapter_id": summ.chapter_id if summ else "",
                })
            return _json_ok(
                source=src,
                arc=arc_num,
                total_count=len(entries),
                done_count=done_count,
                pending_count=max(0, len(entries) - done_count),
                available_arcs=self._available_arcs(src),
                items=items,
            )
        except Exception as exc:
            return _json_err(str(exc))

    def refresh_toc(self, source: str = "syosetu", arc: int = 10) -> str:
        try:
            src = "wct" if str(source).lower() == "wct" else "syosetu"
            arc_num = int(arc)
            toc = self.session.get_toc_manager()
            coro = toc.fetch_and_merge_toc(src, arc_num)
            entries = asyncio.run(coro) if asyncio.iscoroutine(coro) else coro
            return _json_ok(fetched=len(entries or []))
        except Exception as exc:
            return _json_err(str(exc))

    # ---------------- LIBRARY & OMNIBUS & READER ----------------

    def get_library_entries(self, filter_mode: str = "all", query: str = "") -> str:
        try:
            cp_mgr = self.session.checkpoint_manager()
            read_store = self.session.get_read_status_store()
            summaries = sorted(
                cp_mgr.list_summaries(),
                key=lambda s: (int(s.arc_number), chapter_sort_key(s.chapter_key)),
                reverse=True,
            )
            q = str(query or "").strip().lower()

            all_items = []
            unread_count = 0
            incomplete_count = 0
            for s in summaries:
                is_read = bool(read_store.is_read(s.chapter_id))
                pos = read_store.get_position(s.chapter_id)
                read_pct = int(round(float(pos.get("progress", 0.0)) * 100)) if isinstance(pos, dict) else 0
                if s.is_complete and not is_read:
                    unread_count += 1
                if not s.is_complete:
                    incomplete_count += 1
                title = str(s.translated_chapter_title or s.chapter_title or f"Bölüm {s.chapter_key}")
                if filter_mode == "unread" and (is_read or not s.is_complete):
                    continue
                if filter_mode == "completed" and not s.is_complete:
                    continue
                if filter_mode == "incomplete" and s.is_complete:
                    continue
                if q and q not in title.lower() and q not in str(s.chapter_key).lower() and q not in f"arc {s.arc_number}":
                    continue
                epub_file = get_epub_path(
                    s,
                    output_dir=str(self._root / "output"),
                    relative_chapter_number=s.chapter_key or None,
                )
                all_items.append({
                    "chapter_id": s.chapter_id,
                    "chapter_key": str(s.chapter_key),
                    "arc_number": int(s.arc_number),
                    "source_type": s.source_type,
                    "title": title,
                    "is_complete": bool(s.is_complete),
                    "is_read": is_read,
                    "read_percent": read_pct,
                    "progress_percent": int(round(s.progress_percent)),
                    "current_index": int(s.current_index),
                    "total_paragraphs": int(s.total_paragraphs),
                    "epub_path": str(epub_file) if epub_file.is_file() else "",
                })

            omnibus_items = self._list_omnibus()
            return _json_ok(
                total_count=len(summaries),
                unread_count=unread_count,
                incomplete_count=incomplete_count,
                omnibus_count=len(omnibus_items),
                items=omnibus_items if filter_mode == "omnibus" else all_items,
            )
        except Exception as exc:
            return _json_err(str(exc))

    def _list_omnibus(self) -> List[Dict[str, Any]]:
        out_dir = self._root / "output"
        if not out_dir.is_dir():
            return []
        records = []
        for p in sorted(out_dir.glob("*_Omnibus.epub"), key=lambda f: f.stat().st_mtime, reverse=True):
            try:
                size_mb = round(p.stat().st_size / (1024 * 1024), 2)
            except OSError:
                size_mb = 0.0
            records.append({
                "kind": "omnibus",
                "name": p.stem.replace("_", " "),
                "epub_path": str(p),
                "size_mb": size_mb,
            })
        return records

    def get_reader_chapter(self, chapter_id: str) -> str:
        try:
            cp_mgr = self.session.checkpoint_manager()
            state = cp_mgr.load(chapter_id)
            if state is None:
                return _json_err("Bölüm kaydı bulunamadı.", code="not_found")
            read_store = self.session.get_read_status_store()
            is_read = bool(read_store.is_read(state.chapter_id))
            pos = read_store.get_position(state.chapter_id) or {}
            blocks = []
            for p in (state.translated_paragraphs or []):
                clean = str(p or "").strip()
                if not clean:
                    continue
                kind = "sep" if is_separator_paragraph(clean) else "text"
                blocks.append({"kind": kind, "text": "*   *   *" if kind == "sep" else clean})

            # Find next completed chapter in same arc/source
            next_id = ""
            same_arc = [
                s for s in cp_mgr.list_summaries()
                if s.arc_number == state.arc_number and s.source_type == state.source_type and s.is_complete
            ]
            same_arc.sort(key=lambda s: chapter_sort_key(s.chapter_key))
            for i, s in enumerate(same_arc):
                if s.chapter_id == state.chapter_id and i + 1 < len(same_arc):
                    next_id = same_arc[i + 1].chapter_id
                    break

            epub_file = get_epub_path(
                state,
                output_dir=str(self._root / "output"),
                relative_chapter_number=state.chapter_key or None,
            )
            return _json_ok(
                chapter_id=state.chapter_id,
                chapter_key=str(state.chapter_key),
                arc_number=int(state.arc_number),
                source_type=state.source_type,
                title=str(state.translated_chapter_title or state.chapter_title or f"Bölüm {state.chapter_key}"),
                is_read=is_read,
                saved_block_index=int(pos.get("block_index", 0) or 0),
                saved_progress=float(pos.get("progress", 0.0) or 0.0),
                next_chapter_id=next_id,
                epub_path=str(epub_file) if epub_file.is_file() else "",
                blocks=blocks,
            )
        except Exception as exc:
            return _json_err(str(exc))

    def toggle_read(self, chapter_id: str) -> str:
        try:
            store = self.session.get_read_status_store()
            new_val = not bool(store.is_read(chapter_id))
            store.set_read(chapter_id, new_val)
            return _json_ok(chapter_id=chapter_id, is_read=new_val)
        except Exception as exc:
            return _json_err(str(exc))

    def save_reader_position(self, chapter_id: str, block_index: int, progress: float) -> str:
        try:
            store = self.session.get_read_status_store()
            store.set_position(chapter_id, block_index=max(0, int(block_index)), progress=max(0.0, min(1.0, float(progress))))
            return _json_ok(saved=True)
        except Exception as exc:
            return _json_err(str(exc))

    def delete_chapter(self, chapter_id: str) -> str:
        try:
            cp_mgr = self.session.checkpoint_manager()
            cp_mgr.delete(chapter_id)
            return _json_ok(deleted=chapter_id)
        except Exception as exc:
            return _json_err(str(exc))

    def delete_omnibus(self, epub_path: str) -> str:
        try:
            out_dir = (self._root / "output").resolve()
            target = Path(str(epub_path or "")).resolve()
            if target.parent != out_dir or target.suffix.lower() != ".epub":
                return _json_err("Geçersiz Omnibus dosya yolu.", code="invalid_path")
            if target.is_file():
                target.unlink()
            return _json_ok(deleted=str(target))
        except Exception as exc:
            return _json_err(str(exc))

    def export_epub(self, chapter_id: str) -> str:
        return self.rebuild_epub(chapter_id)

    def rebuild_epub(self, chapter_id: str) -> str:
        try:
            cp_mgr = self.session.checkpoint_manager()
            state = cp_mgr.load(chapter_id)
            if state is None:
                return _json_err("Bölüm bulunamadı.", code="not_found")
            existing = get_epub_path(
                state,
                output_dir=str(self._root / "output"),
                relative_chapter_number=state.chapter_key or None,
            )
            if existing.is_file():
                return _json_ok(epub_path=str(existing))
            path = self.session.build_epub_from_state(state)
            return _json_ok(epub_path=str(path))
        except Exception as exc:
            return _json_err(str(exc))

    def build_omnibus(self, source: Any = "syosetu", arc: Any = 10) -> str:
        try:
            # Support both (source, arc) and legacy (arc, source) argument order
            if isinstance(source, int) and isinstance(arc, str):
                arc_num = int(source)
                src = "wct" if arc.lower() == "wct" else "syosetu"
            else:
                src = "wct" if str(source).lower() == "wct" else "syosetu"
                arc_num = int(arc)
            cp_mgr = self.session.checkpoint_manager()
            states = [
                cp_mgr.load(s.chapter_id)
                for s in cp_mgr.list_summaries()
                if s.arc_number == arc_num and s.source_type == src and s.is_complete
            ]
            states = [st for st in states if st is not None]
            if not states:
                return _json_err("Bu Arc için tamamlanmış bölüm bulunamadı.", code="empty")
            out_path = build_arc_omnibus_epub(
                states,
                output_dir=str(self._root / "output"),
                arc_number=arc_num,
                source_type=src,
            )
            return _json_ok(epub_path=str(out_path), chapters=len(states))
        except Exception as exc:
            return _json_err(str(exc))

    # ---------------- GALLERY ----------------

    def get_gallery_state(self, arc: int = 10, volume: Optional[int] = None) -> str:
        try:
            repo = self.session.get_illustration_repository()
            cache = self.session.get_illustration_cache()
            arc_num = int(arc)
            available_arcs = repo.get_available_arcs() or list(range(1, 11))
            catalog = repo.get_cached_arc(arc_num)
            volumes = list(getattr(catalog, "volumes", None) or repo.get_known_volumes(arc_num) or [])
            raw_items = list(getattr(catalog, "items", None) or [])
            if volume is not None:
                raw_items = [it for it in raw_items if int(getattr(it, "volume", 0)) == int(volume)]
            items = []
            for idx, it in enumerate(raw_items):
                thumb = cache.get_cached_path(it.thumb_url, tier="thumb") if getattr(it, "thumb_url", "") else None
                full = cache.get_cached_path(it.full_url, tier="full") if getattr(it, "full_url", "") else None
                vol_num = int(getattr(it, "volume", 0) or 0)
                items.append({
                    "id": str(getattr(it, "filename", "") or f"img_{idx}"),
                    "volume": f"Cilt {vol_num}" if vol_num > 0 else "",
                    "caption": str(getattr(it, "title", "") or ""),
                    "title": str(getattr(it, "title", "") or ""),
                    "kind": str(getattr(it, "kind", "illustration")),
                    "thumb_url": str(getattr(it, "thumb_url", "") or ""),
                    "full_url": str(getattr(it, "full_url", "") or ""),
                    "thumb_path": str(thumb) if thumb else "",
                    "full_path": str(full) if full else "",
                })
            return _json_ok(
                arc=arc_num,
                volume=volume,
                available_arcs=available_arcs,
                volumes=volumes,
                items=items,
            )
        except Exception as exc:
            return _json_err(str(exc))

    def refresh_gallery(self, arc: int = 10) -> str:
        try:
            repo = self.session.get_illustration_repository()
            repo.refresh_arc(int(arc), force=True)
            return self.get_gallery_state(int(arc))
        except Exception as exc:
            return _json_err(str(exc))

    def ensure_gallery_image(self, url: str, tier: str = "thumb") -> str:
        try:
            cache = self.session.get_illustration_cache()
            path = cache.fetch_to_cache(url, tier="full" if tier == "full" else "thumb")
            return _json_ok(path=str(path) if path else "")
        except Exception as exc:
            return _json_err(str(exc))

    # ---------------- GLOSSARY ----------------

    def get_glossary_entries(self, filter_mode: str = "all", query: str = "", limit: int = 120, offset: int = 0) -> str:
        try:
            gl = self.session.get_glossary(path=str(self._root / "glossary.json"))
            all_rows = gl.search(query or "", limit=10000)
            custom_count = sum(1 for _, _, cat in all_rows if cat == "Özel")
            filtered = []
            for src_term, tr_term, cat in all_rows:
                is_custom = (cat == "Özel")
                if filter_mode == "custom" and not is_custom:
                    continue
                if filter_mode == "base" and is_custom:
                    continue
                filtered.append({
                    "src": src_term,
                    "tr": tr_term,
                    "category": cat,
                    "is_custom": is_custom,
                })
            total = len(filtered)
            page_items = filtered[max(0, int(offset)): max(0, int(offset)) + max(1, int(limit))]
            return _json_ok(
                total=total,
                total_all=len(all_rows),
                custom_count=custom_count,
                items=page_items,
            )
        except Exception as exc:
            return _json_err(str(exc))

    def upsert_glossary_term(self, src: str, tr: str, category: str = "terms") -> str:
        try:
            gl = self.session.get_glossary(path=str(self._root / "glossary.json"))
            s, t = str(src or "").strip(), str(tr or "").strip()
            if not s or not t:
                return _json_err("Kaynak ve Türkçe karşılık boş olamaz.", code="invalid")
            gl.add_user_terms([(s, t)])
            return _json_ok(src=s, tr=t)
        except Exception as exc:
            return _json_err(str(exc))

    def delete_glossary_term(self, src: str) -> str:
        try:
            gl = self.session.get_glossary(path=str(self._root / "glossary.json"))
            removed = gl.remove_user_term(str(src or "").strip())
            return _json_ok(removed=bool(removed))
        except Exception as exc:
            return _json_err(str(exc))

    def get_glossary_sync_status(self) -> str:
        try:
            mgr = self.session.get_glossary_sync_manager()
            st = mgr.get_status()
            countdown = str(getattr(st, "countdown_text", "") or "").strip()
            summary = getattr(st, "last_summary", None)
            parts = []
            if isinstance(summary, dict):
                added = int(summary.get("added_terms", 0) or 0)
                voices = int(summary.get("updated_voices", 0) or 0)
                err = str(summary.get("error", "") or "").strip()
                if err:
                    parts.append(f"Son hata: {err}")
                else:
                    if added > 0:
                        parts.append(f"+{added} terim")
                    if voices > 0:
                        parts.append(f"{voices} ses")
            if countdown:
                parts.append(countdown)
            label = " · ".join(parts) if parts else "Otomatik tarama hazır"
            return _json_ok(status={
                "label": label,
                "is_due": bool(getattr(st, "is_due", False)),
                "countdown_text": countdown,
            })
        except Exception as exc:
            return _json_err(str(exc))

    def sync_glossary_now(self, force: bool = True) -> str:
        try:
            mgr = self.session.get_glossary_sync_manager()
            res = mgr.sync_now(force=bool(force))
            err = str(getattr(res, "error", "") or "").strip()
            if err:
                return _json_err(err)
            summary = str(getattr(res, "summary_text", "") or "").strip() or "Sözlük taraması tamamlandı"
            return _json_ok(
                summary=summary,
                added_terms=int(getattr(res, "added_terms", 0) or 0),
                updated_voices=int(getattr(res, "updated_voices", 0) or 0),
            )
        except Exception as exc:
            return _json_err(str(exc))

    # ---------------- SETTINGS & UPDATES ----------------

    def get_settings_snapshot(self) -> str:
        try:
            settings = self.session.load_user_settings() or {}
            cfg = self.session.get_config(reload=True)
            keys = self._all_api_keys(cfg)
            masked_keys = []
            for idx, k in enumerate(keys, start=1):
                usage = self.session.get_api_key_usage_summary(k) or {}
                masked_keys.append({
                    "index": idx - 1,
                    "label": f"Anahtar #{idx} · {_mask_key(k)}",
                    "requests": int(usage.get("requests", 0) or 0),
                    "daily_limit": int(usage.get("daily_limit", 250) or 250),
                    "tokens": int(usage.get("tokens", 0) or 0),
                })
            interval_hours = int(settings.get("update_check_interval_hours", 0) or 0)
            return _json_ok(
                version=__version__,
                ui_theme=str(settings.get("ui_theme") or "emilia"),
                ui_reader_theme=str(settings.get("ui_reader_theme") or "same"),
                ui_reader_font_size=int(settings.get("ui_reader_font_size") or 16),
                rpm=int(settings.get("rpm", getattr(getattr(cfg, "rate_limit", None), "rpm", 12)) or 12),
                update_check_interval_hours=interval_hours,
                update_check_interval_label=get_interval_label(interval_hours),
                interval_options=[{"hours": h, "label": lbl} for h, lbl in CHECK_INTERVAL_OPTIONS],
                api_keys=masked_keys,
                models=list(getattr(getattr(cfg, "api", None), "models", None) or DEFAULT_GEMINI_MODELS),
            )
        except Exception as exc:
            return _json_err(str(exc))

    def save_setting(self, key: str, value_json: str) -> str:
        try:
            val = json.loads(value_json)
            k = str(key)
            if k == "rpm":
                ok = self.session.save_user_rpm(int(val))
            else:
                ok = self.session.save_user_setting(k, val)
            if not ok:
                return _json_err("Ayar kaydedilemedi.", code="save_failed")
            return _json_ok(key=k, value=val)
        except Exception as exc:
            return _json_err(str(exc))

    def add_api_key(self, key: str) -> str:
        try:
            clean = str(key or "").strip()
            if not clean:
                return _json_err("API anahtarı boş olamaz.", code="invalid")
            ok = self.session.save_user_api_key(clean)
            if not ok:
                return _json_err("API anahtarı kaydedilemedi.", code="save_failed")
            return self.get_settings_snapshot()
        except Exception as exc:
            return _json_err(str(exc))

    def delete_api_key(self, index: int) -> str:
        try:
            cfg = self.session.get_config(reload=True)
            keys = list(self._all_api_keys(cfg))
            idx = int(index)
            if idx < 0 or idx >= len(keys):
                return _json_err("Geçersiz anahtar sırası.", code="invalid_index")
            remaining = [k for i, k in enumerate(keys) if i != idx]
            self.session.clear_user_api_keys()
            for k in remaining:
                self.session.save_user_api_key(k)
            return self.get_settings_snapshot()
        except Exception as exc:
            return _json_err(str(exc))

    def save_models(self, models_json: str) -> str:
        try:
            models = json.loads(models_json)
            if not isinstance(models, list) or not models:
                return _json_err("En az bir model gerekli.", code="invalid")
            ok = self.session.save_user_models([str(m).strip() for m in models if str(m).strip()])
            if not ok:
                return _json_err("Model listesi kaydedilemedi.", code="save_failed")
            return _json_ok(models=models)
        except Exception as exc:
            return _json_err(str(exc))

    def check_new_chapters_now(self) -> str:
        try:
            res = self.session.check_for_new_chapters()
            new_count = 0
            if isinstance(res, dict):
                for val in res.values():
                    if isinstance(val, (list, tuple)):
                        new_count += len(val)
                    elif isinstance(val, int) and not isinstance(val, bool):
                        new_count += val
            elif isinstance(res, (list, tuple)):
                new_count = len(res)
            summary = f"{new_count} yeni bölüm bulundu!" if new_count > 0 else "Yeni bölüm bulunamadı."
            return _json_ok(summary=summary, new_count=new_count)
        except Exception as exc:
            return _json_err(str(exc))

    def check_app_update_now(self, force: bool = True) -> str:
        try:
            mgr = self.session.get_app_update_manager()
            res = mgr.check_for_update(__version__, force=bool(force))
            if res is None:
                return _json_ok(has_update=False, current_version=__version__)
            err = str(getattr(res, "error", "") or "").strip()
            has_upd = bool(getattr(res, "update_available", False))
            if err and not has_upd:
                return _json_err(err)
            rel = getattr(res, "release", None)
            return _json_ok(
                has_update=has_upd,
                current_version=__version__,
                latest_version=str(getattr(rel, "version", "") or getattr(rel, "tag_name", "") or ""),
                release_url=str(getattr(rel, "html_url", "") or ""),
                apk_url=str(getattr(rel, "apk_url", "") or ""),
                notes=str(getattr(rel, "body", "") or ""),
            )
        except Exception as exc:
            return _json_err(str(exc))

    def close(self):
        self._cancel_event.set()
        self.session.close()


_GLOBAL_BRIDGE: Optional[EMTBridge] = None
_GLOBAL_LOCK = threading.Lock()


def get_bridge(data_root: str, assets_root: Optional[str] = None) -> EMTBridge:
    global _GLOBAL_BRIDGE
    with _GLOBAL_LOCK:
        if _GLOBAL_BRIDGE is None or str(_GLOBAL_BRIDGE._root) != str(Path(data_root)):
            if _GLOBAL_BRIDGE is not None:
                try:
                    _GLOBAL_BRIDGE.close()
                except Exception:
                    pass
            _GLOBAL_BRIDGE = EMTBridge(data_root=data_root, assets_root=assets_root)
        return _GLOBAL_BRIDGE

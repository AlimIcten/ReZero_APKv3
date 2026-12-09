"""
EMT Translator - Kivy Modern Mobil Arayüz (Emilia Dark Theme)
4 Sekmeli (Çeviri, Kütüphane, Model & Sözlük, Ayarlar & Log) özel Canvas tasarımlı mobil arayüz.
Özellikler:
- Sadeleştirilmiş Ana Ekran Özeti + Detaylı Ayarlar Log Ekranı (CJK Font Destekli)
- 2 Satırlı Esnek İlerleme Bilgisi ve Türkçe Tam Sığan Sözlük Kategori Rozetleri
- Arka planda kesintisiz çalışma (WakeLock) ve Canlı Bildirim Çubuğu (ETA destekli)
- Kütüphaneden doğrudan harici e-kitap okuyucu ile EPUB açma ("Oku" butonu)
"""

import asyncio
import json
import re
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# libs klasörünü sys.path'in en başına ekle
libs_path = Path(__file__).resolve().parent / "libs"
if libs_path.exists() and str(libs_path) not in sys.path:
    sys.path.insert(0, str(libs_path))

from kivy.animation import Animation
from kivy.app import App
from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.screenmanager import NoTransition, ScreenManager
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.utils import platform

from src.android_notify import get_background_manager
from src.android_ui import configure_android_keyboard, request_android_permissions
from src.session import AppSession
from src.resume import get_resume_target
from src.translation_controller import TranslationController
from src.translation_foreground import TranslationForegroundGuard
from src.api_budget import APIBudget
from src.checkpoint import CheckpointManager, TranslationState
from src.config import (
    DEFAULT_GEMINI_MODELS,
    get_config,
    get_platform_paths,
    load_user_settings,
    save_user_api_key,
    save_user_models,
    save_user_rpm,
    save_user_setting,
)
from src.epub_builder import build_epub_from_state
from src.exceptions import TranslationCancelledError
from src.glossary import get_glossary
from src.logger import get_logger, register_ui_callback, setup_logger, unregister_ui_callback
from src.pipeline import TranslationPipeline
from src.ui_lifecycle import UIWorkController
from src.ui import theme as ui_theme
from src.ui.views import (
    TranslationView, TOCView, IllustrationView, LibraryView, ModelsGlossaryView, SettingsView, ViewAttribute
)
from src.ui.widgets import (
    CardBox, CrystalMark, DividerLine, FlowLabel, ModernButton, CompactPillButton,
    HeaderBanner, HeaderIconButton, NavigationButton, NavigationBar, FloatingNavBar,
    SmoothProgressBar, apply_theme_to_tree, cancel_widget_animations, style_scrollview,
    TOCRecycleRow, IllustrationRecycleCard, LibraryRecycleRow, GlossaryRecycleRow,
    C_BG, C_CARD, C_CARD_BORDER, C_HAIRLINE, C_INPUT_BG, C_PRIMARY, C_PRIMARY_CONTAINER,
    C_SECONDARY, C_SECONDARY_CONTAINER, C_SURFACE_CONTAINER, C_SURFACE_HIGH,
    C_SUCCESS, C_WARNING, C_DANGER, C_SUCCESS_TEXT, C_WARNING_TEXT, C_DANGER_TEXT,
    C_TEXT, C_MUTED, C_TRANSPARENT, CATEGORY_TR_MAP,
    _sanitize_ui_text, _format_simple_log, _init_cjk_font_safe,
)
from src.toc_manager import get_toc_manager
from src.update_checker import (
    CHECK_INTERVAL_OPTIONS,
    check_for_new_chapters,
    get_interval_label,
    get_local_progress,
    deliver_pending_notifications,
    get_update_check_status,
)

_ACTIVE_JOB_LOCK = threading.Lock()

# ============== EMILIA DARK TEMA RENK PALETİ ==============


# Sözlük kategorilerinin tam sığan Türkçe etiketleri

# SDL2_ttf'de kutucuk (tofu) çıkabilen emoji ve sembollerin güvenli karşılıkları







def parse_range(text: str) -> Tuple[str, str]:
    from src.chapter_identity import normalize_chapter_key, chapter_sort_key
    clean = text.strip()
    if not clean:
        raise ValueError("Geçersiz bölüm aralığı")
    if "-" in clean:
        parts = clean.split("-", 1)
        s_raw, e_raw = parts[0].strip(), parts[1].strip()
    else:
        s_raw = e_raw = clean
    start, end = normalize_chapter_key(s_raw), normalize_chapter_key(e_raw)
    if chapter_sort_key(end) < chapter_sort_key(start):
        raise ValueError("Geçersiz bölüm aralığı")
    return start, end


# ============== ÖZEL MODERN KIVY BİLEŞENLERİ ==============





















# ============== ANA UYGULAMA DÜZENİ ==============

class EMTAppLayout(BoxLayout):
    """Five views, UI callbacks and application-level commands."""
    arc_input = ViewAttribute("translate_screen", "arc_input")
    btn_load_next = ViewAttribute("translate_screen", "btn_load_next")
    btn_src_syo = ViewAttribute("translate_screen", "btn_src_syo")
    btn_src_wct = ViewAttribute("translate_screen", "btn_src_wct")
    mini_log_label = ViewAttribute("translate_screen", "mini_log_label")
    mini_log_scroll = ViewAttribute("translate_screen", "mini_log_scroll")
    progress_bar = ViewAttribute("translate_screen", "progress_bar")
    progress_detail_label = ViewAttribute("translate_screen", "progress_detail_label")
    progress_pct_label = ViewAttribute("translate_screen", "progress_pct_label")
    active_model_badge = ViewAttribute("translate_screen", "active_model_badge")
    range_input = ViewAttribute("translate_screen", "range_input")
    reset_all_btn = ViewAttribute("translate_screen", "reset_all_btn")
    reset_cp_btn = ViewAttribute("translate_screen", "reset_cp_btn")
    resume_info_lbl = ViewAttribute("translate_screen", "resume_info_lbl")
    resume_source_badge = ViewAttribute("translate_screen", "resume_source_badge")
    resume_title_lbl = ViewAttribute("translate_screen", "resume_title_lbl")
    start_btn = ViewAttribute("translate_screen", "start_btn")
    status_badge = ViewAttribute("translate_screen", "status_badge")
    status_label = ViewAttribute("translate_screen", "status_label")
    btn_toc_fetch = ViewAttribute("toc_screen", "btn_toc_fetch", prepare="ensure_operations_content")
    btn_toc_syo = ViewAttribute("toc_screen", "btn_toc_syo")
    btn_toc_translate = ViewAttribute("toc_screen", "btn_toc_translate", prepare="ensure_operations_content")
    btn_toc_wct = ViewAttribute("toc_screen", "btn_toc_wct")
    toc_arc_lbl = ViewAttribute("toc_screen", "toc_arc_lbl")
    toc_arc_title_lbl = ViewAttribute("toc_screen", "toc_arc_title_lbl")
    toc_rv = ViewAttribute("toc_screen", "toc_rv")
    btn_lib_clear_all = ViewAttribute("library_screen", "btn_lib_clear_all")
    library_rv = ViewAttribute("library_screen", "library_rv")
    lib_summary_label = ViewAttribute("library_screen", "lib_summary_label")
    gl_rv = ViewAttribute("models_screen", "gl_rv")
    gl_search_input = ViewAttribute("models_screen", "gl_search_input")
    gl_src_input = ViewAttribute("models_screen", "gl_src_input", prepare="ensure_term_content")
    gl_status_lbl = ViewAttribute("models_screen", "gl_status_lbl")
    gl_sync_card = ViewAttribute("models_screen", "gl_sync_card")
    gl_sync_countdown_lbl = ViewAttribute("models_screen", "gl_sync_countdown_lbl")
    gl_sync_detail_lbl = ViewAttribute("models_screen", "gl_sync_detail_lbl")
    btn_sync_glossary_now = ViewAttribute("models_screen", "btn_sync_glossary_now")
    gl_tr_input = ViewAttribute("models_screen", "gl_tr_input", prepare="ensure_term_content")
    models_list_box = ViewAttribute("settings_screen", "models_list_box", prepare="ensure_models_content")
    models_status_lbl = ViewAttribute("settings_screen", "models_status_lbl", prepare="ensure_models_content")
    new_model_input = ViewAttribute("settings_screen", "new_model_input", prepare="ensure_models_content")
    api_key_input = ViewAttribute("settings_screen", "api_key_input")
    bg_status_lbl = ViewAttribute("settings_screen", "bg_status_lbl")
    btn_battery = ViewAttribute("settings_screen", "btn_battery")
    btn_check_now = ViewAttribute("settings_screen", "btn_check_now")
    btn_copy_log = ViewAttribute("settings_screen", "btn_copy_log", prepare="ensure_advanced_content")
    btn_interval_cycle = ViewAttribute("settings_screen", "btn_interval_cycle")
    btn_toggle_pw = ViewAttribute("settings_screen", "btn_toggle_pw")
    log_label = ViewAttribute("settings_screen", "log_label")
    log_scroll = ViewAttribute("settings_screen", "log_scroll")
    rpm_val_label = ViewAttribute("settings_screen", "rpm_val_label")
    btn_benchmark = ViewAttribute("settings_screen", "btn_benchmark", prepare="ensure_advanced_content")
    btn_copy_benchmark = ViewAttribute("settings_screen", "btn_copy_benchmark", prepare="ensure_advanced_content")


    def __init__(self, *, services=None, **kwargs):
        super().__init__(orientation="vertical", padding=dp(10), spacing=dp(6), **kwargs)

        self.services = AppSession.from_platform() if services is None else services
        self._owns_services = services is None
        try:
            _boot_settings = self.services.load_user_settings()
            if isinstance(_boot_settings, dict) and _boot_settings.get("ui_theme"):
                ui_theme.set_active_theme(str(_boot_settings["ui_theme"]))
        except Exception:
            pass
        with self.canvas.before:
            self._bg_c = Color(*ui_theme.C_BG)
            self._bg_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[0])
        self.bind(
            pos=lambda inst, val: setattr(self._bg_rect, "pos", val),
            size=lambda inst, val: setattr(self._bg_rect, "size", val),
        )

        self.pipeline = None
        self.is_running = False
        self._worker = None
        self._cancel_event = threading.Event()
        self._log_lock = threading.Lock()
        self._pending_logs = deque()
        self._log_flush_scheduled = False
        self._ui_alive = True
        self._ui_jobs = UIWorkController(
            lambda cb, delay: Clock.schedule_once(cb, delay),
            lambda **kwargs: threading.Thread(**kwargs),
        )
        self._translation_controller = TranslationController(
            config_provider=lambda: self.services.get_config(reload=True),
            pipeline_factory=lambda **kwargs: self.services.create_pipeline(**kwargs),
            cancel_event=self._cancel_event,
            status_callback=self.update_status,
            progress_callback=self.update_chapter_progress,
            range_callback=self.update_range_progress,
            log_callback=self.append_log,
            release_job=lambda: self.services.translation_lock.release(),
            on_finished=lambda: self._ui_jobs.schedule(self._on_translation_finished),
        )
        self._current_range_info = ""
        self.selected_source = "wct"
        self._library_summaries = {}
        self._library_entries = {}
        self._confirm_all_reset_until = 0.0
        self.user_models: List[str] = list(DEFAULT_GEMINI_MODELS)
        self.saved_api_keys: List[str] = []
        self.current_rpm: int = 12
        self.check_interval_hours: int = 0
        self._next_suggested_arc: int = 7
        self._next_suggested_ch: str = "1"
        self._battery_popup: Optional[ModalView] = None
        self._last_main_tab: str = "translate"
        self._active_theme_id: str = ui_theme.get_active_theme()['id']
        self._reader_theme_pref: str = ui_theme.DEFAULT_READER_THEME_PREF
        self._restoring_ui_prefs: bool = False
        self._has_saved_selected_source: bool = False
        self._has_saved_translate_arc: bool = False
        self._pending_ui_prefs: Dict[str, object] = {}

        # 1. Üst Başlık ve Navigasyon Sekmeleri
        self._build_header_and_tabs()

        # 2. Ekran Yöneticisi (ScreenManager)
        self.sm = ScreenManager(transition=NoTransition())
        self.translate_screen = TranslationView(self, name="translate")
        self.toc_screen = TOCView(self, name="toc")
        self.gallery_screen = IllustrationView(self, name="gallery")
        self.library_screen = LibraryView(self, name="library")
        self.models_screen = ModelsGlossaryView(self, name="models")
        self.settings_screen = SettingsView(self, name="settings")
        self.toc_selected_source = "wct"
        self.toc_selected_arc = 7
        self.toc_page = 0
        self.toc_page_size = 25
        self._toc_render_ev = None
        self.gallery_selected_arc = 7
        self.gallery_selected_volume = None
        self._gallery_items = []
        self._gallery_filtered_items = []
        self._gallery_busy = False
        self._gallery_generation = 0
        self._gallery_cancel = threading.Event()
        self._gallery_update_lock = threading.Lock()
        self._gallery_pending_updates = {}
        self._gallery_jobs_by_idx = {}
        self._gallery_priority_order = deque()
        self._gallery_regular_order = deque()

        self._build_translate_tab()
        self._build_toc_tab()
        self._build_gallery_tab()
        self._build_library_tab()
        self._build_models_and_glossary_tab()
        self._build_settings_tab()

        self.sm.add_widget(self.translate_screen)
        self.sm.add_widget(self.toc_screen)
        self.sm.add_widget(self.gallery_screen)
        self.sm.add_widget(self.library_screen)
        self.sm.add_widget(self.models_screen)
        self.sm.add_widget(self.settings_screen)
        self._global_status_bar = CardBox(
            orientation='horizontal',
            padding=[dp(12), dp(4)],
            size_hint_y=None,
            height=0,
            opacity=0,
            bg_color=C_CARD,
            radius_val=dp(10),
        )
        self._global_status_label = Label(
            text='',
            font_size='11.5sp',
            color=C_TEXT,
            halign='left',
            valign='middle',
            shorten=True,
            shorten_from='right',
            max_lines=2,
            markup=False,
        )
        self._global_status_label.bind(size=lambda w, v: setattr(w, 'text_size', v))
        self._global_status_bar.add_widget(self._global_status_label)
        self._global_status_hide_ev = None

        self._app_update_release = None
        self._app_update_popup = None
        self._app_update_checking = False
        self._app_update_downloading = False
        self._app_update_cancel = threading.Event()
        self._glossary_syncing = False
        self._glossary_sync_cancel = threading.Event()
        self._glossary_sig = None
        self._app_update_banner = CardBox(
            orientation='horizontal',
            padding=[dp(12), dp(6)],
            spacing=dp(8),
            size_hint_y=None,
            height=0,
            opacity=0,
            bg_color=C_PRIMARY_CONTAINER,
            radius_val=dp(12),
        )
        self._app_update_banner_lbl = Label(
            text='',
            font_size='12sp',
            bold=True,
            color=C_TEXT,
            halign='left',
            valign='middle',
            shorten=True,
            shorten_from='right',
            markup=False,
        )
        self._app_update_banner_lbl.bind(size=lambda w, v: setattr(w, 'text_size', v))
        self._app_update_banner_open_btn = ModernButton(
            text='İncele',
            font_size='12sp',
            btn_color=C_PRIMARY,
            size_hint=(None, None),
            size=(dp(76), dp(36)),
            radius_val=dp(14),
            pos_hint={'center_y': 0.5},
        )
        self._app_update_banner_open_btn.bind(on_release=lambda *_: self._open_pending_app_update_modal())
        self._app_update_banner_close_btn = ModernButton(
            text='×',
            font_size='16sp',
            btn_color=C_PRIMARY_CONTAINER,
            size_hint=(None, None),
            size=(dp(36), dp(36)),
            radius_val=dp(14),
            pos_hint={'center_y': 0.5},
        )
        self._app_update_banner_close_btn.bind(on_release=lambda *_: self._hide_app_update_banner())
        self._app_update_banner.add_widget(self._app_update_banner_lbl)
        self._app_update_banner.add_widget(self._app_update_banner_open_btn)
        self._app_update_banner.add_widget(self._app_update_banner_close_btn)

        self.add_widget(self.sm)
        self.add_widget(self._navigation_bar)
        self._ime_height = 0.0
        self.bind(height=self._update_compact_frame)
        self._update_compact_frame()

        # Log sistemini yapılandır ve GUI'ye bağla
        try:
            cfg = self.services.get_config()
            self.services.setup_logger(log_dir=cfg.output.log_dir)
        except Exception:
            pass
        self.services.register_ui_callback(self.append_log)

        self._deferred_init_done = False
        from src.ui.reader_modal import ChapterReaderModal
        self._reader_modal = ChapterReaderModal(
            on_open_external=self._open_completed_epub,
            on_toggle_read=self._toggle_state_read_marker,
            on_next_chapter=self._open_next_completed_chapter,
            on_font_size_changed=lambda size: self._save_ui_pref("ui_reader_font_size", int(size)),
            on_save_position=self._save_reader_position,
            on_cycle_theme=self._on_cycle_reader_theme,
            initial_theme=ui_theme.resolve_reader_theme(self._active_theme_id, self._reader_theme_pref),
        )
        self._restore_ui_preferences()
        self._update_start_button_summary()
        self._ui_jobs.schedule(self._deferred_init, 0.15)

    def _write_ui_prefs(self, changes: Dict[str, object]):
        if not changes:
            return
        try:
            save_many = getattr(self.services, "save_user_settings", None)
            if callable(save_many):
                save_many(dict(changes))
            else:
                for key, val in changes.items():
                    self.services.save_user_setting(key, val)
        except Exception as exc:
            try:
                self.services.get_logger().debug(f"UI tercihi kaydedilemedi: {type(exc).__name__}")
            except Exception:
                pass

    def _save_ui_prefs(self, changes: Dict[str, object]):
        if getattr(self, "_restoring_ui_prefs", False) or not self._ui_alive or not changes:
            return
        self._write_ui_prefs(changes)

    def _save_ui_pref(self, key: str, value):
        self._save_ui_prefs({key: value})

    def _on_translate_arc_text_changed(self):
        if getattr(self, "_restoring_ui_prefs", False) or not self._ui_alive:
            return
        raw = self.arc_input.text.strip()
        if not raw:
            return
        try:
            val = int(raw)
        except ValueError:
            return
        if val < 1:
            return
        self._has_saved_translate_arc = True
        self._pending_ui_prefs["ui_translate_arc"] = val
        self._ui_jobs.schedule_latest("save-ui-prefs", lambda dt: self._flush_pending_ui_prefs(), 0.35)

    def _flush_pending_ui_prefs(self):
        pending = dict(getattr(self, "_pending_ui_prefs", None) or {})
        if hasattr(self, "_pending_ui_prefs"):
            self._pending_ui_prefs.clear()
        if not pending or getattr(self, "_restoring_ui_prefs", False):
            return
        self._write_ui_prefs(pending)

    def _restore_ui_preferences(self):
        try:
            settings = self.services.load_user_settings()
        except Exception:
            return
        if not isinstance(settings, dict) or not settings:
            return
        self._restoring_ui_prefs = True
        try:
            src = str(settings.get("ui_selected_source") or "").strip().lower()
            if src in ("wct", "syosetu"):
                self.selected_source = src
                self._has_saved_selected_source = True
                self.btn_src_wct.btn_color = C_PRIMARY_CONTAINER if src == "wct" else C_SURFACE_CONTAINER
                self.btn_src_syo.btn_color = C_PRIMARY_CONTAINER if src == "syosetu" else C_SURFACE_CONTAINER

            if "ui_translate_arc" in settings:
                try:
                    arc_val = int(settings["ui_translate_arc"])
                    if arc_val >= 1:
                        self.arc_input.text = str(arc_val)
                        self._has_saved_translate_arc = True
                except (TypeError, ValueError):
                    pass

            toc_src = str(settings.get("ui_toc_source") or "").strip().lower()
            if toc_src in ("wct", "syosetu"):
                self.toc_selected_source = toc_src
                self.toc_screen.source_select.text = "WCT" if toc_src == "wct" else "Syosetu"
                self.btn_toc_wct.btn_color = C_PRIMARY if toc_src == "wct" else C_SURFACE_CONTAINER
                self.btn_toc_syo.btn_color = C_PRIMARY if toc_src == "syosetu" else C_SURFACE_CONTAINER

            if "ui_toc_arc" in settings:
                try:
                    toc_arc = int(settings["ui_toc_arc"])
                    if toc_arc >= 1:
                        self.toc_selected_arc = toc_arc
                        self.toc_arc_lbl.text = f"Arc {toc_arc}"
                except (TypeError, ValueError):
                    pass

            toc_filter = str(settings.get("ui_toc_filter") or "").strip().lower()
            if toc_filter in ("all", "done", "pending"):
                labels = {"all": "Tümü", "done": "Çevrildi", "pending": "Bekliyor"}
                self.toc_screen._filter = toc_filter
                self.toc_screen.btn_toc_filter.text = labels[toc_filter]
                self.toc_screen.btn_toc_filter.btn_color = (
                    C_PRIMARY_CONTAINER if toc_filter != "all" else C_CARD
                )
                self.toc_screen.btn_toc_filter.border_color = (
                    C_TRANSPARENT if toc_filter != "all" else C_HAIRLINE
                )

            if "ui_gallery_arc" in settings:
                try:
                    g_arc = int(settings["ui_gallery_arc"])
                    if g_arc >= 1:
                        self.gallery_selected_arc = g_arc
                        self.gallery_screen.arc_select.text = f"Arc {g_arc}"
                except (TypeError, ValueError):
                    pass

            if "ui_gallery_volume" in settings:
                raw_vol = settings["ui_gallery_volume"]
                if raw_vol is None:
                    self.gallery_selected_volume = None
                    self.gallery_screen.vol_select.text = "Tüm Ciltler"
                else:
                    try:
                        g_vol = int(raw_vol)
                        if g_vol >= 1:
                            self.gallery_selected_volume = g_vol
                            self.gallery_screen.vol_select.text = f"Cilt {g_vol}"
                    except (TypeError, ValueError):
                        pass

            lib_filter = str(settings.get("ui_library_filter") or "").strip().lower()
            if lib_filter in ("all", "completed", "incomplete", "omnibus"):
                self.library_screen._filter = lib_filter
                if getattr(self.library_screen, "_built", False):
                    for key, button in self.library_screen.filter_buttons.items():
                        button.btn_color = C_PRIMARY_CONTAINER if lib_filter == key else C_CARD
                        button.border_color = C_TRANSPARENT if lib_filter == key else C_HAIRLINE

            gl_filter = str(settings.get("ui_glossary_filter") or "").strip().lower()
            if gl_filter in ("all", "custom", "base"):
                self.models_screen._filter = gl_filter
                for key, button in self.models_screen.gl_filter_buttons.items():
                    button.btn_color = C_PRIMARY_CONTAINER if gl_filter == key else C_CARD
                    button.border_color = C_TRANSPARENT if gl_filter == key else C_HAIRLINE

            if "ui_reader_font_size" in settings:
                try:
                    fs = int(settings["ui_reader_font_size"])
                    self._reader_modal._font_size = max(12, min(24, fs))
                except (TypeError, ValueError):
                    pass
            if "ui_theme" in settings:
                self.apply_character_theme(str(settings["ui_theme"]), persist=False)
            if "ui_reader_theme" in settings:
                self.apply_reader_theme_pref(str(settings["ui_reader_theme"]), persist=False)
        finally:
            self._restoring_ui_prefs = False

    def apply_character_theme(self, theme_id: str, *, persist: bool = True):
        prev_pal = ui_theme.get_active_theme()
        new_pal = ui_theme.set_active_theme(theme_id)
        self._active_theme_id = new_pal['id']
        if hasattr(self, '_bg_c'):
            self._bg_c.rgba = new_pal['bg']
        try:
            Window.clearcolor = new_pal['bg']
        except Exception:
            pass
        apply_theme_to_tree(self, new_pal, prev_pal)
        for detached_name in ('_global_status_card', '_app_update_banner'):
            detached = getattr(self, detached_name, None)
            if detached is not None and detached.parent is None:
                apply_theme_to_tree(detached, new_pal, prev_pal)
        if getattr(self, '_reader_modal', None) is not None and hasattr(self._reader_modal, 'apply_theme'):
            self._reader_modal.apply_theme(
                ui_theme.resolve_reader_theme(self._active_theme_id, self._reader_theme_pref)
            )
        if getattr(self, 'settings_screen', None) is not None and hasattr(self.settings_screen, 'sync_theme_summary'):
            self.settings_screen.sync_theme_summary(self._active_theme_id, self._reader_theme_pref)
        if persist:
            self._save_ui_pref("ui_theme", new_pal['id'])
        return new_pal

    def apply_reader_theme_pref(self, pref: str, *, persist: bool = True):
        clean = str(pref or '').strip().lower()
        if clean != 'same' and clean not in ui_theme.THEMES:
            clean = ui_theme.DEFAULT_READER_THEME_PREF
        self._reader_theme_pref = clean
        if getattr(self, '_reader_modal', None) is not None and hasattr(self._reader_modal, 'apply_theme'):
            self._reader_modal.apply_theme(
                ui_theme.resolve_reader_theme(self._active_theme_id, self._reader_theme_pref)
            )
        if getattr(self, 'settings_screen', None) is not None and hasattr(self.settings_screen, 'sync_theme_summary'):
            self.settings_screen.sync_theme_summary(self._active_theme_id, self._reader_theme_pref)
        if persist:
            self._save_ui_pref("ui_reader_theme", clean)
        return clean

    def _on_cycle_reader_theme(self):
        order = ui_theme.THEME_ORDER
        current_id = ui_theme.resolve_reader_theme(self._active_theme_id, self._reader_theme_pref)["id"]
        idx = (order.index(current_id) + 1) % len(order) if current_id in order else 0
        self.apply_reader_theme_pref(order[idx], persist=True)

    def _deferred_init(self, dt):
        self._prefill_api_key()
        self._report_recovery_candidates()
        self.refresh_battery_permission_ui()
        self._check_first_run_battery_popup()
        self.refresh_smart_resume_banner(auto_fill_initial=True)
        self._maybe_run_periodic_check_on_startup()
        self._maybe_check_app_update_on_startup()
        self._maybe_sync_glossary_on_startup()

    # ---------------- ÜST BAR & SEKMELER ----------------

    def _build_header_and_tabs(self):
        header_box = self.header_banner = HeaderBanner()

        self._header_back_btn = ModernButton(
            text="‹",
            font_size="24sp",
            btn_color=C_BG,
            size_hint=(None, None),
            size=(dp(0), dp(48)),
            pos_hint={'center_y': 0.5},
            radius_val=dp(24),
            visual_inset=dp(4),
            opacity=0.0,
            disabled=True,
        )
        self._header_back_btn.bind(on_release=lambda *_: self.switch_tab(self._last_main_tab))
        header_box.add_widget(self._header_back_btn)

        self._header_crystal = CrystalMark(
            size_hint=(None, None),
            size=(dp(24), dp(24)),
            pos_hint={'center_y': 0.5},
        )
        header_box.add_widget(self._header_crystal)

        self._header_title_lbl = Label(
            text="EMT Translator",
            font_size='18sp',
            bold=True,
            color=C_TEXT,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            markup=False,
        )
        self._header_title_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        header_box.add_widget(self._header_title_lbl)

        self.key_indicator_btn = ModernButton(
            text="API kontrolü…",
            size_hint=(None, None),
            size=(dp(20) + sp(88), dp(48)),
            pos_hint={'center_y': .5},
            font_size='10.5sp',
            btn_color=C_SURFACE_CONTAINER,
            radius_val=dp(18),
            visual_inset=dp(10),
        )
        self.key_indicator_btn.bind(on_press=lambda _: self.switch_tab("settings"))
        header_box.add_widget(self.key_indicator_btn)

        self.tab_btn_settings = HeaderIconButton(
            text='Ayarlar',
            kind='settings',
            pos_hint={'center_y': 0.5},
        )
        self.tab_btn_settings.bind(on_press=lambda _: self.switch_tab("settings"))
        header_box.add_widget(self.tab_btn_settings)
        self.add_widget(header_box)

        tab_bar = FloatingNavBar(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(26) + sp(36),
            padding=[dp(8), dp(1)],
            spacing=dp(2),
            radius_val=dp(24),
        )
        self.tab_btn_translate = NavigationButton(text='Çeviri', kind='translate', active=True)
        self.tab_btn_toc = NavigationButton(text='Bölümler', kind='toc')
        self.tab_btn_library = NavigationButton(text='Kütüphane', kind='library')
        self.tab_btn_gallery = NavigationButton(text='Galeri', kind='gallery')
        self.tab_btn_models = NavigationButton(text='Sözlük', kind='models')

        self.tab_btn_translate.bind(on_press=lambda _: self.switch_tab("translate"))
        self.tab_btn_toc.bind(on_press=lambda _: self.switch_tab("toc"))
        self.tab_btn_library.bind(on_press=lambda _: self.switch_tab("library"))
        self.tab_btn_gallery.bind(on_press=lambda _: self.switch_tab("gallery"))
        self.tab_btn_models.bind(on_press=lambda _: self.switch_tab("models"))

        tab_bar.add_widget(self.tab_btn_translate)
        tab_bar.add_widget(self.tab_btn_toc)
        tab_bar.add_widget(self.tab_btn_library)
        tab_bar.add_widget(self.tab_btn_gallery)
        tab_bar.add_widget(self.tab_btn_models)
        self._navigation_bar = tab_bar

    def set_ime_height(self, height_px: float) -> bool:
        """Apply Android IME bottom inset without resizing the SDL SurfaceView."""
        try:
            raw = max(0.0, float(height_px))
        except (TypeError, ValueError):
            raw = 0.0
        max_inset = max(0.0, self.height - dp(160)) if self.height > 0 else raw
        clamped = min(raw, max_inset)
        if abs(clamped - self._ime_height) < 1.0:
            return False
        self._ime_height = clamped
        self._update_compact_frame()
        return True

    def _update_compact_frame(self, *args):
        # Hide bottom navigation (and idle sticky Start CTA) while the soft keyboard
        # is open or while inside the contextual Settings screen.
        ime = min(self._ime_height, max(0.0, self.height - dp(160))) if self.height > 0 else 0.0
        effective_height = max(0.0, self.height - ime)
        compact = effective_height < dp(400)
        keyboard_open = ime > dp(40)
        in_settings = getattr(self, 'sm', None) is not None and self.sm.current == 'settings'
        pad = dp(4) if compact else dp(10)
        self.padding = [pad, pad, pad, pad + ime]
        self._navigation_bar.compact = compact
        if keyboard_open or in_settings:
            self._navigation_bar.height = 0
            self._navigation_bar.opacity = 0.0
            self._navigation_bar.disabled = True
        else:
            self._navigation_bar.height = dp(50) if compact else dp(26) + sp(36)
            self._navigation_bar.opacity = 1.0
            self._navigation_bar.disabled = False

        if keyboard_open and not self.is_running:
            self.start_btn.height = 0
            self.start_btn.opacity = 0.0
            self.start_btn.disabled = True
        else:
            self.start_btn.height = dp(48)
            self.start_btn.opacity = 1.0
            if not self.is_running:
                self.start_btn.disabled = False

        if compact and self.header_banner.parent is self:
            self.remove_widget(self.header_banner)
        elif not compact and self.header_banner.parent is None:
            self.add_widget(self.header_banner, index=len(self.children))

    def _sync_header_for_tab(self, tab_name: str):
        in_settings = tab_name == 'settings'
        if in_settings:
            self._header_title_lbl.text = "Ayarlar"
            self._header_back_btn.width = dp(48)
            self._header_back_btn.opacity = 1.0
            self._header_back_btn.disabled = False
            self._header_crystal.width = 0
            self._header_crystal.opacity = 0.0
            self.tab_btn_settings.opacity = 0.0
            self.tab_btn_settings.disabled = True
        else:
            self._header_title_lbl.text = "EMT Translator"
            self._header_back_btn.width = 0
            self._header_back_btn.opacity = 0.0
            self._header_back_btn.disabled = True
            self._header_crystal.width = dp(24)
            self._header_crystal.opacity = 1.0
            self.tab_btn_settings.opacity = 1.0
            self.tab_btn_settings.disabled = False

    def switch_tab(self, tab_name: str, *, animate: bool = True):
        if tab_name != 'settings':
            self._last_main_tab = tab_name
            self._mask_api_key()
            self.settings_screen.dismiss_actions()
        if tab_name != 'library':
            self.library_screen.dismiss_actions()
        if tab_name != 'toc':
            self.toc_screen.dismiss_actions()
        if tab_name != 'gallery':
            self.gallery_screen.dismiss_actions()
        if tab_name != 'models':
            self.models_screen.dismiss_actions()
        if getattr(self, '_reader_modal', None) is not None and self._reader_modal.is_open:
            self._reader_modal.dismiss()
        if getattr(self, '_ime_height', 0) > 0 or getattr(Window, 'keyboard_height', 0) > 0:
            try:
                Window.release_all_keyboards()
            except Exception:
                pass
        else:
            # Release focus only if an input currently owns the keyboard.
            for w in getattr(Window, '_keyboards', ()):
                try:
                    Window.release_all_keyboards()
                except Exception:
                    pass
                break
        changed = self.sm.current != tab_name
        if changed:
            for scr in self.sm.screens:
                Animation.cancel_all(scr)
                scr.opacity = 1.0
            self.sm.current = tab_name
            if animate and getattr(self, '_ui_alive', True):
                target_screen = self.sm.current_screen
                target_screen.opacity = 0.0
                Animation(opacity=1.0, duration=0.16, t='out_cubic').start(target_screen)
        self._sync_header_for_tab(tab_name)
        self._update_compact_frame()
        if tab_name == 'translate':
            self._hide_global_status()
        for name, button in (('translate', self.tab_btn_translate), ('toc', self.tab_btn_toc),
                             ('gallery', self.tab_btn_gallery), ('library', self.tab_btn_library),
                             ('models', self.tab_btn_models), ('settings', self.tab_btn_settings)):
            if button.active != (name == tab_name):
                button.active = name == tab_name
        if hasattr(self._navigation_bar, '_update_icons'):
            self._navigation_bar._update_icons(animate=animate and changed)
        if tab_name == "toc":
            self.refresh_toc_view_from_cache()
        elif tab_name == "gallery":
            self.refresh_gallery_from_cache()
        elif tab_name == "library":
            self.refresh_library_list()
        elif tab_name == "models":
            self.refresh_glossary_list()
            self._refresh_glossary_sync_status()
        elif tab_name == "settings":
            if platform == "android":
                now_ts = time.monotonic()
                if now_ts - getattr(self, '_last_battery_ui_ts', 0.0) >= 4.0:
                    self._last_battery_ui_ts = now_ts
                    self._ui_jobs.schedule(lambda _dt: self.refresh_battery_permission_ui(), 0)
            else:
                self.refresh_battery_permission_ui()
            if self.settings_screen.models_disclosure.expanded:
                self.refresh_models_list()

    # ---------------- SEKME 1: ÇEVİRİ EKRANI ----------------

    def _build_translate_tab(self):
        self.translate_screen.build_content()


    # ---------------- SEKME 1.5: BÖLÜMLER (RECYCLEVIEW İLE TAM LİSTE & 60 FPS) ----------------

    def _build_toc_tab(self):
        self.toc_screen.build_content()

    # ---------------- SEKME 2.5: GALERİ (LN İLÜSTRASYONLARI) ----------------

    def _build_gallery_tab(self):
        self.gallery_screen.build_content()

    def _set_gallery_arc(self, arc: int):
        repo = self.services.get_illustration_repository()
        available = repo.get_available_arcs()
        target = int(arc)
        if available:
            target = max(min(available), min(max(available), target))
        else:
            target = max(1, target)
        self.gallery_selected_arc = target
        self.gallery_selected_volume = None
        self._save_ui_prefs({"ui_gallery_arc": target, "ui_gallery_volume": None})
        self.refresh_gallery_from_cache()

    def _set_gallery_volume(self, volume: Optional[int]):
        self.gallery_selected_volume = int(volume) if volume is not None else None
        self._save_ui_pref("ui_gallery_volume", self.gallery_selected_volume)
        self.refresh_gallery_from_cache()

    def _format_arc_volumes_subtitle(self, arc: int, volumes: List[int]) -> str:
        if not volumes:
            return f"Arc {arc} · LN cilt bilgisi Wiki'den alınabilir"
        if len(volumes) == 1:
            return f"Arc {arc} · Light Novel Cilt {volumes[0]}"
        return f"Arc {arc} · Light Novel Cilt {volumes[0]}–{volumes[-1]} ({len(volumes)} cilt)"

    def refresh_gallery_from_cache(self, *, force: bool = False):
        repo = self.services.get_illustration_repository()
        catalog = repo.get_cached_arc(self.gallery_selected_arc)
        if self.gallery_selected_volume is not None and self.gallery_selected_volume not in catalog.volumes:
            self.gallery_selected_volume = None
        items = catalog.items
        sig = (
            self.gallery_selected_arc,
            self.gallery_selected_volume,
            getattr(catalog, "fetched_at", None),
            tuple(catalog.volumes),
            len(items),
            items[0].thumb_url if items else "",
            items[-1].thumb_url if items else "",
        )
        if not force and getattr(self, "_last_gallery_render_sig", None) == sig:
            return
        self._last_gallery_render_sig = sig
        self._gallery_items = list(items)
        self._render_gallery_items(catalog.volumes)

    def _render_gallery_items(self, volumes: List[int], subtitle: Optional[str] = None):
        cache = self.services.get_illustration_cache()
        if self.gallery_selected_volume is None:
            filtered = list(self._gallery_items)
        else:
            filtered = [it for it in self._gallery_items if it.volume == self.gallery_selected_volume]
        self._gallery_filtered_items = filtered

        rows = []
        missing_thumbs = []
        for idx, item in enumerate(filtered):
            cached = cache.get_cached_path(item.thumb_url, tier="thumb")
            thumb_str = str(cached) if cached is not None else ""
            if not thumb_str:
                missing_thumbs.append((idx, item.thumb_url))
            rows.append({
                "item_index": idx,
                "title_text": item.title,
                "subtitle_text": "",
                "thumb_path": thumb_str,
                "status_text": "Önizleme indiriliyor…" if not thumb_str else "",
                "open_callback": self._on_open_gallery_item,
                "prioritize_callback": self._prioritize_gallery_thumb,
            })

        self._gallery_generation += 1
        generation = self._gallery_generation
        text_sub = subtitle if subtitle is not None else self._format_arc_volumes_subtitle(
            self.gallery_selected_arc, volumes
        )
        self.gallery_screen.update_summary(
            self.gallery_selected_arc,
            volumes,
            self.gallery_selected_volume,
            len(filtered),
            text_sub,
        )
        self.gallery_screen.gallery_rv.data = rows
        self.gallery_screen.gallery_rv.scroll_y = 1.0
        if missing_thumbs:
            self._start_gallery_thumb_downloads(missing_thumbs, generation)

    def _prioritize_gallery_thumb(self, idx: int):
        with self._gallery_update_lock:
            if idx in self._gallery_jobs_by_idx:
                self._gallery_priority_order.appendleft(idx)

    def _pop_next_gallery_job(self, generation: int) -> Optional[Tuple[int, str]]:
        with self._gallery_update_lock:
            if generation != self._gallery_generation:
                return None
            while self._gallery_priority_order:
                idx = self._gallery_priority_order.popleft()
                url = self._gallery_jobs_by_idx.pop(idx, None)
                if url is not None:
                    return idx, url
            while self._gallery_regular_order:
                idx = self._gallery_regular_order.popleft()
                url = self._gallery_jobs_by_idx.pop(idx, None)
                if url is not None:
                    return idx, url
            return None

    def _start_gallery_thumb_downloads(self, jobs: List[Tuple[int, str]], generation: int):
        cache = self.services.get_illustration_cache()
        with self._gallery_update_lock:
            self._gallery_pending_updates.clear()
            self._gallery_jobs_by_idx = {idx: url for idx, url in jobs}
            self._gallery_priority_order.clear()
            self._gallery_regular_order = deque(idx for idx, _url in jobs)

        worker_count = min(4, max(1, len(jobs)))

        def worker():
            while True:
                if self._gallery_cancel.is_set() or not self._ui_alive:
                    return
                if generation != self._gallery_generation:
                    return
                job = self._pop_next_gallery_job(generation)
                if job is None:
                    return
                idx, url = job
                try:
                    path = cache.fetch_to_cache(url, tier="thumb")
                    path_str = str(path) if path is not None else ""
                    err_text = ""
                except Exception:
                    path_str = ""
                    err_text = "Yüklenemedi"

                with self._gallery_update_lock:
                    if generation != self._gallery_generation:
                        return
                    self._gallery_pending_updates[idx] = (path_str, err_text)
                self._ui_jobs.schedule_latest(
                    "gallery-thumbs",
                    lambda dt, gen=generation: self._flush_gallery_thumbs(gen),
                )

        for _ in range(worker_count):
            self._ui_jobs.start(worker)

    def _flush_gallery_thumbs(self, generation: int):
        if not self._ui_alive or generation != self._gallery_generation:
            return
        with self._gallery_update_lock:
            if not self._gallery_pending_updates:
                return
            batch = dict(self._gallery_pending_updates)
            self._gallery_pending_updates.clear()

        rv = self.gallery_screen.gallery_rv
        data = rv.data
        if not data:
            return
        for idx, (path_str, err_text) in batch.items():
            if 0 <= idx < len(data):
                updated = dict(data[idx])
                if path_str:
                    updated["thumb_path"] = path_str
                    updated["status_text"] = ""
                else:
                    updated["status_text"] = err_text
                data[idx] = updated

        # Update only currently visible cards in-place instead of calling refresh_from_data().
        adapter = getattr(rv, "view_adapter", None)
        views = getattr(adapter, "views", None) if adapter is not None else None
        if isinstance(views, dict):
            for idx, (path_str, err_text) in batch.items():
                card = views.get(idx)
                if card is not None and hasattr(card, "apply_thumb_path"):
                    card.apply_thumb_path(path_str, err_text)

    def _on_fetch_illustrations_pressed(self, instance=None, *, force: bool = False):
        if self._gallery_busy:
            return
        arc = self.gallery_selected_arc
        self._gallery_busy = True
        self.gallery_screen.set_busy(True)
        self.update_status(f"Arc {arc} ilüstrasyonları Wiki'den alınıyor…")

        def worker():
            repo = self.services.get_illustration_repository()
            try:
                def on_progress(step, total, vol):
                    msg = f"Arc {arc} · Cilt {vol} taranıyor ({step}/{total})…"
                    self._ui_jobs.schedule(lambda dt, m=msg: self.update_status(m))

                catalog = repo.refresh_arc(
                    arc,
                    force=force,
                    cancel_event=self._gallery_cancel,
                    progress_cb=on_progress,
                )
                count = len(catalog.items)
                vols = list(catalog.volumes)

                def on_done(dt, arc=arc, count=count, vols=vols):
                    self._gallery_busy = False
                    self.gallery_screen.set_busy(False)
                    if not self._ui_alive:
                        return
                    if self.gallery_selected_arc == arc:
                        self.refresh_gallery_from_cache(force=True)
                    if count > 0:
                        self.update_status(f"Arc {arc}: {count} ilüstrasyon ({len(vols)} cilt) hazır.")
                    else:
                        self.update_status(f"Arc {arc} için Wiki'de görsel bulunamadı.")

                self._ui_jobs.schedule(on_done)
            except Exception as exc:
                err_msg = str(exc)

                def on_err(dt, err_msg=err_msg):
                    self._gallery_busy = False
                    self.gallery_screen.set_busy(False)
                    if self._ui_alive:
                        self.update_status(f"Wiki bağlantı hatası: {err_msg}")

                self._ui_jobs.schedule(on_err)

        self._ui_jobs.start(worker)

    def _on_open_gallery_item(self, index: int):
        items = list(self._gallery_filtered_items)
        if not items or index < 0 or index >= len(items):
            return
        item = items[index]
        cache = self.services.get_illustration_cache()
        full_path = cache.get_cached_path(item.full_url, tier="full")
        thumb_path = cache.get_cached_path(item.thumb_url, tier="thumb")
        initial = str(full_path or thumb_path or "")

        self.gallery_screen.show_fullscreen(
            index,
            items,
            initial,
            self._on_open_gallery_item,
            on_save=self._on_save_gallery_item,
            on_share=self._on_share_gallery_item,
        )

        if full_path is not None:
            return

        self.gallery_screen.update_fullscreen_image(
            index, initial, "Tam çözünürlük indiriliyor…"
        )
        generation = self._gallery_generation

        def worker():
            try:
                downloaded = cache.fetch_to_cache(item.full_url, tier="full")
                path_str = str(downloaded) if downloaded is not None else ""
                status = "" if path_str else "Tam çözünürlük yüklenemedi."
            except Exception as exc:
                try:
                    self.services.logger.warning(
                        f"Galeri tam çözünürlük indirilemedi ({item.filename}): {exc}"
                    )
                except Exception:
                    pass
                path_str = ""
                status = "Tam çözünürlük indirilemedi (önizleme gösteriliyor)."

            def apply(dt, idx=index, path_str=path_str, status=status, gen=generation):
                if not self._ui_alive or gen != self._gallery_generation:
                    return
                self.gallery_screen.update_fullscreen_image(idx, path_str, status)

            self._ui_jobs.schedule(apply)

        self._ui_jobs.start(worker)

    def _resolve_gallery_item_path(self, index: int):
        items = list(self._gallery_filtered_items)
        if not items or index < 0 or index >= len(items):
            return None, None
        item = items[index]
        cache = self.services.get_illustration_cache()
        path = cache.get_cached_path(item.full_url, tier="full") or cache.get_cached_path(item.thumb_url, tier="thumb")
        return item, path

    def _on_save_gallery_item(self, index: int):
        item, path = self._resolve_gallery_item_path(index)
        if item is None or path is None:
            msg = "Görsel henüz yüklenmedi."
            self.gallery_screen.set_fullscreen_status(msg)
            self.update_status(msg, transient=True)
            return
        ok, msg = self.services.get_background_manager().save_image_to_downloads(str(path), item.filename)
        self.append_log(f"[Galeri]: {msg}")
        self.gallery_screen.set_fullscreen_status(msg)
        self.update_status(msg, transient=True)

    def _on_share_gallery_item(self, index: int):
        item, path = self._resolve_gallery_item_path(index)
        if item is None or path is None:
            msg = "Görsel henüz yüklenmedi."
            self.gallery_screen.set_fullscreen_status(msg)
            self.update_status(msg, transient=True)
            return
        mime = "image/jpeg" if str(path).lower().endswith((".jpg", ".jpeg")) else "image/png"
        ok, msg = self.services.get_background_manager().share_file(
            str(path),
            mime_type=mime,
            title=f"Paylaş: {item.title}",
            display_name=item.filename,
        )
        self.append_log(f"[Galeri]: {msg}")
        self.gallery_screen.set_fullscreen_status(msg)
        self.update_status(msg, transient=True)

    def _on_clear_illustration_cache(self):
        cache = self.services.get_illustration_cache()
        removed = cache.clear()
        self._last_gallery_render_sig = None
        self.update_status(f"Görsel önbelleği temizlendi ({removed} dosya silindi).")
        if self.sm.current == "gallery":
            self.refresh_gallery_from_cache(force=True)

    def _set_toc_source(self, source: str):
        self.toc_screen.dismiss_actions()
        self.toc_selected_source = source
        self.btn_toc_wct.btn_color = C_PRIMARY if source == "wct" else C_SURFACE_CONTAINER
        self.btn_toc_syo.btn_color = C_PRIMARY if source == "syosetu" else C_SURFACE_CONTAINER
        self._save_ui_pref("ui_toc_source", source)
        self.refresh_toc_view_from_cache(reset_scroll=True)

    def _step_toc_arc(self, delta: int):
        toc_mgr = self.services.get_toc_manager()
        available = toc_mgr.get_available_arcs(self.toc_selected_source)
        low = min(available) if available else 1
        high = max(available) if available else 10
        self.toc_selected_arc = max(low, min(high, self.toc_selected_arc + delta))
        self.toc_arc_lbl.text = f"Arc {self.toc_selected_arc}"
        self._save_ui_pref("ui_toc_arc", self.toc_selected_arc)
        self.refresh_toc_view_from_cache(reset_scroll=True)

    def _get_completed_chapter_ids_fast(self) -> set:
        done_ids = set()
        try:
            cfg = self.services.get_config()
            for state in self.services.checkpoint_manager(cfg.output.checkpoint_dir).list_summaries():
                if state.is_complete and state.chapter_key and state.source_type == self.toc_selected_source:
                    done_ids.add(f'arc{state.arc_number}_chapter{state.chapter_key}')
        except Exception:
            pass
        return done_ids

    def queue_toc_filter(self):
        self._ui_jobs.schedule_latest('toc-filter', lambda dt: self.refresh_toc_view_from_cache(reset_scroll=True), 0.12)

    def _scroll_rv_to_edge(self, rv, *, to_bottom: bool):
        if rv is None:
            return
        from kivy.animation import Animation
        from src.ui.widgets import cancel_widget_animations
        cancel_widget_animations(rv)
        effect_y = getattr(rv, "effect_y", None)
        if effect_y is not None:
            Animation.cancel_all(effect_y)
            effect_y.velocity = 0.0
            effect_y.overscroll = 0.0
        lm = getattr(rv, "layout_manager", None)
        content_h = float(getattr(lm, "height", 0.0) or 0.0)
        view_h = float(getattr(rv, "height", 0.0) or 0.0)
        if not to_bottom or content_h <= view_h:
            target_val = getattr(effect_y, "max", 0.0) if effect_y is not None else 0.0
            if effect_y is not None:
                if hasattr(effect_y, "reset"):
                    effect_y.reset(target_val)
                else:
                    effect_y.value = target_val
                effect_y.velocity = 0.0
                effect_y.overscroll = 0.0
            rv.scroll_y = 1.0
        else:
            target_val = getattr(effect_y, "min", 0.0) if effect_y is not None else 0.0
            if effect_y is not None:
                if hasattr(effect_y, "reset"):
                    effect_y.reset(target_val)
                else:
                    effect_y.value = target_val
                effect_y.velocity = 0.0
                effect_y.overscroll = 0.0
            rv.scroll_y = 0.0
        if hasattr(rv, "update_from_scroll"):
            try:
                rv.update_from_scroll()
            except Exception:
                pass
        if hasattr(rv, "refresh_from_scroll"):
            try:
                rv.refresh_from_scroll()
            except Exception:
                pass

    def _on_toc_jump_latest(self):
        data = self.toc_rv.data or []
        if not data:
            return
        # Kinetik kaydırma etkisini sıfırla ve bir sonraki karede de en alta sabitle.
        self._scroll_rv_to_edge(self.toc_rv, to_bottom=True)
        self._ui_jobs.schedule_latest(
            "toc-jump",
            lambda dt: self._scroll_rv_to_edge(self.toc_rv, to_bottom=True),
            0.05,
        )

    @staticmethod
    def _clean_toc_display_title(raw_title: str) -> str:
        text = _sanitize_ui_text(raw_title or "").strip()
        cleaned = re.sub(
            r"^(?:Bölüm|Chapter|Ara\s+Bölüm)\s*[0-9A-Za-z.]*\s*[:\-–—]\s*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        return cleaned or text

    def refresh_toc_view_from_cache(self, reset_scroll: bool = False):
        toc_mgr = self.services.get_toc_manager()
        arc_tr = toc_mgr.get_arc_title_tr(self.toc_selected_arc)
        entries = toc_mgr.get_cached_entries(self.toc_selected_source, self.toc_selected_arc)
        total_entries = len(entries)
        untranslated_cnt = sum(1 for e in entries if not e.translated_title)

        done_ids = self._get_completed_chapter_ids_fast() if total_entries else set()
        query_raw = self.toc_screen.toc_search_input.text.strip().lower()
        status_filter = getattr(self.toc_screen, "_filter", "all")
        toc_sig = (
            self.toc_selected_source,
            self.toc_selected_arc,
            status_filter,
            query_raw,
            total_entries,
            untranslated_cnt,
            frozenset(done_ids),
            arc_tr,
            entries[0].translated_title if entries else "",
            entries[-1].translated_title if entries else "",
        )
        if not reset_scroll and getattr(self, "_last_toc_render_sig", None) == toc_sig:
            return
        self._last_toc_render_sig = toc_sig

        done_count = sum(
            1 for e in entries
            if f"arc{e.arc_number}_chapter{e.chapter_key}" in done_ids
        )
        self.toc_screen.update_catalog_summary(
            arc_tr, total_entries, untranslated_cnt, done_count=done_count
        )
        if not total_entries:
            if self.toc_rv.data:
                self.toc_rv.data = []
            return

        query_terms = query_raw.split()

        from functools import partial
        row_action = partial(self.on_toc_row_action, context=(self.toc_selected_arc, self.toc_selected_source))
        row_menu = partial(self.toc_screen.show_chapter_actions,
                           context=(self.toc_selected_arc, self.toc_selected_source))
        rv_data = []

        for entry in entries:
            ch_id = f"arc{entry.arc_number}_chapter{entry.chapter_key}"
            is_done = (ch_id in done_ids)
            if status_filter == "done" and not is_done:
                continue
            if status_filter == "pending" and is_done:
                continue
            is_inter = entry.is_interlude

            raw_main = entry.translated_title or entry.original_title
            main_t = self._clean_toc_display_title(raw_main)
            sub_t = _sanitize_ui_text(
                entry.original_title if entry.translated_title else "Başlık henüz Türkçeye çevrilmedi"
            )
            if query_terms:
                haystack = f"{entry.chapter_key} {raw_main} {entry.original_title}".lower()
                if not all(term in haystack for term in query_terms):
                    continue

            badge_txt = (
                "PROLOG"
                if entry.chapter_key == "0"
                else (f"#{entry.chapter_key}\nARA" if is_inter else f"#{entry.chapter_key}")
            )

            rv_data.append({
                "chapter_key": entry.chapter_key,
                "action_callback": row_action,
                "menu_callback": row_menu,
                "badge_text": badge_txt,
                "badge_color": list(C_WARNING if is_inter else C_SECONDARY),
                "main_title": main_t,
                "sub_title": sub_t,
                "action_text": "Oku" if is_done else "Seç",
                "action_color": list(C_SUCCESS if is_done else C_PRIMARY),
                "border_col": list(C_SUCCESS if is_done else (C_WARNING if is_inter else C_CARD_BORDER)),
                "is_done": is_done,
                "is_interlude": is_inter,
            })

        self.toc_rv.data = rv_data
        self.toc_rv.refresh_from_data()
        if len(rv_data) != total_entries:
            self.toc_screen.total_label.text = f"{len(rv_data)} / {total_entries} bölüm"
        if reset_scroll:
            self._scroll_rv_to_edge(self.toc_rv, to_bottom=False)

    def on_toc_row_action(self, chapter_key: str, is_done: bool, *, context=None):
        if not chapter_key or not self._ui_alive:
            return
        arc, source = context or (self.toc_selected_arc, self.toc_selected_source)
        if is_done:
            cfg = self.services.get_config()
            state = self.services.checkpoint_manager(cfg.output.checkpoint_dir).load_chapter(arc, chapter_key, source=source)
            if state and state.is_complete:
                self._open_completed_epub(state)
                return
        self.set_source(source)
        self.arc_input.text = str(arc)
        self.range_input.text = str(chapter_key)
        self.switch_tab("translate")
        self.update_status(f"Fihristten seçildi: Arc {arc} Bölüm {chapter_key}")

    def _set_toc_busy_ui(self, busy: bool, *, fetch_text: Optional[str] = None, translate_text: Optional[str] = None):
        self._toc_busy = busy
        if fetch_text is not None:
            self.btn_toc_fetch.text = fetch_text
        self.btn_toc_fetch.disabled = busy
        empty_btn = getattr(self.toc_screen, "btn_toc_empty_fetch", None)
        if empty_btn is not None:
            empty_btn.text = "Çekiliyor..." if busy and fetch_text and "Çekil" in fetch_text else "Listeyi Çek"
            empty_btn.disabled = busy
        if translate_text is not None:
            self.btn_toc_translate.text = translate_text
        self.btn_toc_translate.disabled = busy

    def _on_fetch_toc_pressed(self, instance):
        if getattr(self, "_toc_busy", False):
            return
        self._set_toc_busy_ui(True, fetch_text="Çekiliyor...")
        src = self.toc_selected_source
        arc = self.toc_selected_arc

        def _worker():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                entries = loop.run_until_complete(self.services.get_toc_manager().fetch_and_merge_toc(src, arc, cancel_event=self._ui_jobs.cancel_event))
                def _ok(dt):
                    self._set_toc_busy_ui(False, fetch_text="Listeyi Çek / Güncelle")
                    if (self.toc_selected_source, self.toc_selected_arc) == (src, arc):
                        self.refresh_toc_view_from_cache(reset_scroll=True)
                    self.append_log(f"[Fihrist]: {src.upper()} Arc {arc} için {len(entries)} bölüm listelendi.")
                self._ui_jobs.schedule(_ok)
            except TranslationCancelledError:
                def _cancel(dt):
                    self._set_toc_busy_ui(False, fetch_text="Listeyi Çek / Güncelle")
                self._ui_jobs.schedule(_cancel)
            except Exception as exc:
                def _err(dt, error_message=str(exc)):
                    self._set_toc_busy_ui(False, fetch_text="Listeyi Çek / Güncelle")
                    if (self.toc_selected_source, self.toc_selected_arc) == (src, arc):
                        self.toc_arc_title_lbl.text = f"Hata: {error_message}"
                    self.update_status(f"Hata: Fihrist çekilemedi ({error_message})")
                self._ui_jobs.schedule(_err)
            finally:
                loop.close()

        self._ui_jobs.start(_worker)

    def _on_translate_toc_titles_pressed(self, instance):
        if getattr(self, "_toc_busy", False):
            return
        self._set_toc_busy_ui(True, translate_text="Çevriliyor...")
        src = self.toc_selected_source
        arc = self.toc_selected_arc

        def _prog(done, total):
            def _apply(dt):
                self.btn_toc_translate.text = f"Çevriliyor ({done}/{total})"
                if (self.toc_selected_source, self.toc_selected_arc) == (src, arc):
                    self.refresh_toc_view_from_cache(reset_scroll=False)
            self._ui_jobs.schedule(_apply)

        def _worker():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                toc_mgr = self.services.get_toc_manager()
                entries = toc_mgr.get_cached_entries(src, arc)
                if not entries:
                    entries = loop.run_until_complete(toc_mgr.fetch_and_merge_toc(src, arc, cancel_event=self._ui_jobs.cancel_event))
                count = loop.run_until_complete(
                    toc_mgr.translate_missing_titles(src, arc, progress_cb=_prog, cancel_event=self._ui_jobs.cancel_event)
                )
                def _ok(dt):
                    self._set_toc_busy_ui(False, translate_text="Başlıkları Türkçeye Çevir")
                    if (self.toc_selected_source, self.toc_selected_arc) == (src, arc):
                        self.refresh_toc_view_from_cache(reset_scroll=False)
                    self.append_log(f"[Fihrist]: Arc {arc} için {count} yeni bölüm başlığı Türkçeye çevrildi ve kaydedildi.")
                self._ui_jobs.schedule(_ok)
            except TranslationCancelledError:
                def _cancel(dt):
                    self._set_toc_busy_ui(False, translate_text="Başlıkları Türkçeye Çevir")
                self._ui_jobs.schedule(_cancel)
            except Exception as exc:
                def _err(dt, error_message=str(exc)):
                    self._set_toc_busy_ui(False, translate_text="Başlıkları Türkçeye Çevir")
                    if (self.toc_selected_source, self.toc_selected_arc) == (src, arc):
                        self.toc_arc_title_lbl.text = f"Başlık Çeviri Hatası: {error_message}"
                    self.update_status(f"Hata: Başlıklar çevrilemedi ({error_message})")
                self._ui_jobs.schedule(_err)
            finally:
                loop.close()

        self._ui_jobs.start(_worker)

    # ---------------- SEKME 2: KÜTÜPHANE (CHECKPOINT & OKU) ----------------

    def _build_library_tab(self):
        self.library_screen.build_content()

    def queue_library_filter(self):
        self._ui_jobs.schedule_latest('library-filter', self.library_screen.apply_filters)

    def refresh_library_list(self):
        from src.ui.library import library_entry, list_omnibus_records, omnibus_entry
        try:
            cfg = self.services.get_config()
            summaries = self.services.checkpoint_manager(cfg.output.checkpoint_dir).list_summaries()
            read_ids = self.services.get_read_status_store().get_read_ids()
            self._library_summaries = {summary.chapter_id: summary for summary in summaries}
            callback = self.on_library_action
            entries, cache = [], {}
            for summary in summaries:
                is_read = summary.chapter_id in read_ids
                cached = self._library_entries.get(summary.chapter_id)
                if (cached is None or cached.data['record_token'] != summary
                        or cached.data['action_callback'] != callback
                        or bool(cached.data.get('is_read', False)) != is_read):
                    cached = library_entry(summary, callback, is_read=is_read)
                entries.append(cached)
                cache[summary.chapter_id] = cached
            self._library_entries = cache

            omnibus_records = list_omnibus_records(cfg.output.epub_dir)
            omni_prev = getattr(self, '_omnibus_entries_cache', {})
            omni_entries, omni_cache = [], {}
            for rec in omnibus_records:
                key = f'omnibus::{rec.filename}'
                cached_omni = omni_prev.get(key)
                if (cached_omni is None or cached_omni.data['record_token'] != rec
                        or cached_omni.data['action_callback'] != callback):
                    cached_omni = omnibus_entry(rec, callback)
                omni_entries.append(cached_omni)
                omni_cache[key] = cached_omni
            self._omnibus_entries_cache = omni_cache
            self._omnibus_records = {f'omnibus::{rec.filename}': rec for rec in omnibus_records}

            self.library_screen.set_records(entries, omnibus_entries=omni_entries)
        except Exception as exc:
            self._library_summaries = {}
            self._library_entries = {}
            self._omnibus_entries_cache = {}
            self._omnibus_records = {}
            self.library_screen.set_records([], omnibus_entries=[])
            self.lib_summary_label.text = 'Kütüphane yüklenemedi; menüden Listeyi Yenile ile tekrar deneyin.'
            self.append_log(f'[Kütüphane Hatası]: {exc}')

    def on_library_action(self, chapter_id, action, record_token=None):
        if not self._ui_alive:
            return
        from src.ui.library import OmnibusRecord
        if isinstance(record_token, OmnibusRecord) or str(chapter_id).startswith('omnibus::'):
            record = record_token if isinstance(record_token, OmnibusRecord) else getattr(self, '_omnibus_records', {}).get(chapter_id)
            if record is None:
                self.update_status('Hata: Omnibus dosyası artık listede yok; liste yenilendi.')
                self.refresh_library_list()
                return
            if action == 'menu':
                self.library_screen.show_omnibus_actions(
                    record,
                    lambda choice: self._perform_omnibus_action(record, choice),
                )
            else:
                self._perform_omnibus_action(record, action)
            return
        summary = record_token if record_token is not None else self._library_summaries.get(chapter_id)
        if summary is None or summary.chapter_id != chapter_id:
            self.update_status('Hata: Kayıt artık listede yok; kütüphaneyi yenileyin.')
            return
        if action == 'menu':
            is_read = self.services.get_read_status_store().is_read(summary.chapter_id)
            self.library_screen.show_actions(
                summary,
                lambda choice: self._perform_library_action(summary, choice),
                is_read=is_read,
            )
        else:
            self._perform_library_action(summary, action)

    def _perform_omnibus_action(self, record, action: str):
        if not self._ui_alive or action not in ('read', 'share', 'rebuild', 'delete', 'confirmed-delete'):
            return
        if action == 'delete':
            self.library_screen.show_omnibus_delete_confirmation(
                record,
                lambda: self._perform_omnibus_action(record, 'confirmed-delete'),
            )
            return
        if action == 'rebuild':
            if record.arc_number > 0 and record.source_type in ('wct', 'syosetu'):
                self._build_arc_omnibus_async(record.source_type, record.arc_number)
            return
        epub_path = Path(record.path)
        if not epub_path.is_file():
            self.update_status('Hata: Omnibus EPUB dosyası bulunamadı; liste yenilendi.', transient=True)
            self.refresh_library_list()
            return
        try:
            if action == 'read':
                ok, msg = self.services.get_background_manager().open_epub_file(str(epub_path))
                self.append_log(f"[Omnibus Oku]: {msg}")
                self.update_status(msg, transient=True)
            elif action == 'share':
                ok, msg = self.services.get_background_manager().share_file(
                    str(epub_path),
                    mime_type="application/epub+zip",
                    title=f"Omnibus Paylaş: {epub_path.name}",
                    display_name=epub_path.name,
                )
                self.append_log(f"[Omnibus Paylaş]: {msg}")
                self.update_status(msg, transient=True)
            elif action == 'confirmed-delete':
                epub_path.unlink(missing_ok=True)
                self.append_log(f"[Omnibus]: {epub_path.name} silindi.")
                self.update_status(f"Omnibus silindi: {epub_path.name}", transient=True)
                self.refresh_library_list()
        except Exception as exc:
            self.update_status(f'Hata: Omnibus işlemi tamamlanamadı ({exc})', transient=True)
            self.append_log(f'[Omnibus Hatası]: {exc}')

    def _perform_library_action(self, expected, action):
        if not self._ui_alive or action not in ('read', 'reader', 'share', 'toggle_read', 'select', 'delete', 'confirmed-delete'):
            return
        if action in ('delete', 'confirmed-delete') and self.is_running:
            self.update_status('Hata: Çeviri çalışırken bölüm silinemez.')
            return
        if action == 'delete':
            self.library_screen.show_delete_confirmation(expected,
                lambda: self._perform_library_action(expected, 'confirmed-delete'))
            return
        try:
            cfg = self.services.get_config()
            manager = self.services.checkpoint_manager(cfg.output.checkpoint_dir)
            live = next((summary for summary in manager.list_summaries()
                         if summary.chapter_id == expected.chapter_id), None)
            def identity(value):
                return (value.chapter_id, value.arc_number, value.chapter_key, value.source_type)
            if live is None or identity(live) != identity(expected):
                self.update_status('Hata: Kayıt silinmiş veya kaynak/bölüm kimliği değişmiş; liste yenilendi.')
                self.refresh_library_list()
                return
            if action == 'select':
                self._load_state_into_form(live)
            elif action == 'toggle_read':
                marked = self.services.get_read_status_store().toggle_read(live.chapter_id)
                self.refresh_library_list()
                self.update_status(
                    f"{'Okundu' if marked else 'Okunmadı'} işaretlendi: Arc {live.arc_number} Bölüm {live.chapter_key}",
                    transient=True,
                )
            elif action == 'reader':
                if not live.is_complete:
                    self.update_status('Hata: Okunabilir kayıt değişmiş; liste yenilendi.')
                    self.refresh_library_list()
                    return
                self._open_chapter_reader_async(live)
            elif action in ('read', 'share'):
                state = manager.load(live.chapter_id)
                if state is None or identity(state) != identity(expected) or not state.is_complete:
                    self.update_status('Hata: Okunabilir kayıt değişmiş; liste yenilendi.')
                    self.refresh_library_list()
                    return
                if action == 'read':
                    self._open_completed_epub(state)
                elif action == 'share':
                    self._share_completed_epub(state)
            elif action == 'confirmed-delete':
                if live != expected:
                    self.update_status('Hata: Onay beklerken kayıt güncellendi; silmek için yeniden seçin.')
                    self.refresh_library_list()
                    return
                manager.delete(live.chapter_id)
                self.append_log(f'[Temizlik]: {live.source_type.upper()} Arc {live.arc_number} '
                                f'Bölüm {live.chapter_key} kaydı silindi.')
                self.refresh_library_list()
                self.refresh_smart_resume_banner(auto_fill_initial=False)
        except Exception as exc:
            self.update_status(f'Hata: Kütüphane işlemi tamamlanamadı ({exc})')
            self.append_log(f'[Kütüphane Hatası]: {exc}')

    def _find_next_completed_summary(self, state: TranslationState):
        from src.chapter_identity import chapter_sort_key
        cfg = self.services.get_config()
        summaries = self.services.checkpoint_manager(cfg.output.checkpoint_dir).list_summaries()
        same_arc = [
            s for s in summaries
            if s.is_complete and s.source_type == state.source_type and s.arc_number == state.arc_number
        ]
        same_arc.sort(key=lambda s: chapter_sort_key(s.chapter_key or s.chapter_id))
        cur_key = chapter_sort_key(state.chapter_key or state.chapter_id)
        for item in same_arc:
            if chapter_sort_key(item.chapter_key or item.chapter_id) > cur_key:
                return item
        return None

    def _save_reader_position(self, state: TranslationState, block_index: int, progress: float):
        try:
            self.services.get_read_status_store().set_position(
                state.chapter_id,
                block_index=block_index,
                progress=progress,
            )
        except Exception:
            pass

    def _open_chapter_reader(self, state: TranslationState):
        store = self.services.get_read_status_store()
        is_read = store.is_read(state.chapter_id)
        saved_pos = store.get_position(state.chapter_id)
        has_next = self._find_next_completed_summary(state) is not None
        self._reader_modal.open(state, is_read=is_read, has_next=has_next, saved_position=saved_pos)

    def _open_chapter_reader_async(self, summary):
        src = "WCT" if summary.source_type == "wct" else "Syosetu"
        key_txt = summary.chapter_key or summary.chapter_id
        title = summary.translated_chapter_title or summary.chapter_title or summary.chapter_id
        gen = self._reader_modal.open_loading(
            header_loc=f"Arc {summary.arc_number} · Bölüm {key_txt}",
            title=title,
            subtitle=f"BÖLÜM {key_txt} · {src.upper()} ÇEVİRİSİ",
        )

        def worker():
            try:
                from src.ui.reader_modal import _chunk_reader_blocks
                cfg = self.services.get_config()
                manager = self.services.checkpoint_manager(cfg.output.checkpoint_dir)
                state = manager.load(summary.chapter_id)
                expected_id = (summary.chapter_id, summary.arc_number, summary.chapter_key, summary.source_type)
                if (
                    state is None
                    or not state.is_complete
                    or (state.chapter_id, state.arc_number, state.chapter_key, state.source_type) != expected_id
                ):
                    def apply_invalid(dt, expected_gen=gen):
                        if not self._ui_alive or self._reader_modal._render_generation != expected_gen:
                            return
                        self._reader_modal.dismiss()
                        self.update_status('Hata: Okunabilir kayıt değişmiş; liste yenilendi.')
                        self.refresh_library_list()

                    self._ui_jobs.schedule(apply_invalid)
                    return

                store = self.services.get_read_status_store()
                is_read = store.is_read(state.chapter_id)
                saved_pos = store.get_position(state.chapter_id)
                has_next = self._find_next_completed_summary(state) is not None
                blocks = _chunk_reader_blocks(state.translated_paragraphs)

                def apply_loaded(dt, st=state, rd=is_read, nxt=has_next, blk=blocks, pos=saved_pos, expected_gen=gen):
                    if not self._ui_alive:
                        return
                    self._reader_modal.open(
                        st,
                        is_read=rd,
                        has_next=nxt,
                        prechunked_blocks=blk,
                        expected_generation=expected_gen,
                        saved_position=pos,
                    )

                self._ui_jobs.schedule(apply_loaded)
            except Exception as exc:
                err_msg = str(exc)

                def apply_error(dt, msg=err_msg, expected_gen=gen):
                    if not self._ui_alive or self._reader_modal._render_generation != expected_gen:
                        return
                    self._reader_modal.dismiss()
                    self.update_status(f'Hata: Bölüm okunamadı ({msg})', transient=True)
                    self.append_log(f'[Okuyucu Hatası]: {msg}')

                self._ui_jobs.schedule(apply_error)

        self._ui_jobs.start(worker)

    def _toggle_state_read_marker(self, state: TranslationState) -> bool:
        marked = self.services.get_read_status_store().toggle_read(state.chapter_id)
        self.refresh_library_list()
        return marked

    def _open_next_completed_chapter(self, state: TranslationState):
        nxt = self._find_next_completed_summary(state)
        if nxt is None:
            self.update_status("Bu Arc'ta sonraki tamamlanmış bölüm yok.", transient=True)
            return
        self._open_chapter_reader_async(nxt)

    def _share_completed_epub(self, state: TranslationState):
        try:
            cfg = self.services.get_config()
            from src.epub_builder import get_epub_path
            rel_ch = state.chapter_key or None
            epub_path = get_epub_path(state, cfg.output.epub_dir, rel_ch)
            if not epub_path.exists():
                epub_path = Path(
                    self.services.build_epub_from_state(
                        state,
                        output_dir=cfg.output.epub_dir,
                        relative_chapter_number=rel_ch,
                    )
                )
            ok, msg = self.services.get_background_manager().share_file(
                str(epub_path),
                mime_type="application/epub+zip",
                title=f"EPUB Paylaş: {epub_path.name}",
                display_name=epub_path.name,
            )
            self.append_log(f"[EPUB Paylaş]: {msg}")
            self.update_status(msg, transient=True)
        except Exception as e:
            self.append_log(f"[EPUB Paylaş Hatası]: {e}")
            self.update_status(f"EPUB paylaşılamadı: {e}", transient=True)

    def _on_open_omnibus_picker(self):
        try:
            cfg = self.services.get_config()
            summaries = self.services.checkpoint_manager(cfg.output.checkpoint_dir).list_summaries()
            counts = {}
            for s in summaries:
                if s.is_complete and s.arc_number > 0:
                    key = (s.source_type, s.arc_number)
                    counts[key] = counts.get(key, 0) + 1
            groups = sorted(
                [(src, arc, cnt) for (src, arc), cnt in counts.items()],
                key=lambda item: (-item[1], item[0]),
            )
            self.library_screen.show_omnibus_groups(groups, self._build_arc_omnibus_async)
        except Exception as exc:
            self.update_status(f"Hata: Arc listesi okunamadı ({exc})", transient=True)

    def _find_cached_arc_cover(self, arc_number: int) -> Optional[str]:
        try:
            repo = self.services.get_illustration_repository()
            cache = self.services.get_illustration_cache()
            catalog = repo.get_cached_arc(arc_number)
            for item in catalog.items:
                if item.kind == "cover":
                    p = cache.get_cached_path(item.full_url, tier="full") or cache.get_cached_path(item.thumb_url, tier="thumb")
                    if p is not None and p.is_file():
                        return str(p)
        except Exception:
            pass
        return None

    def _build_arc_omnibus_async(self, source_type: str, arc_number: int):
        self.update_status(f"Arc {arc_number} tek EPUB (Omnibus) derleniyor…", transient=True)

        def worker():
            try:
                from src.epub_builder import build_arc_omnibus_epub
                from src.pipeline import _export_epub_to_android
                cfg = self.services.get_config()
                mgr = self.services.checkpoint_manager(cfg.output.checkpoint_dir)
                summaries = [
                    s for s in mgr.list_summaries()
                    if s.is_complete and s.source_type == source_type and s.arc_number == arc_number
                ]
                states = []
                for s in summaries:
                    loaded = mgr.load(s.chapter_id)
                    if loaded and loaded.is_complete:
                        states.append(loaded)
                cover = self._find_cached_arc_cover(arc_number)
                out_path = build_arc_omnibus_epub(
                    states,
                    output_dir=cfg.output.epub_dir,
                    arc_number=arc_number,
                    source_type=source_type,
                    cover_path=cover,
                    log=self.services.get_logger(),
                )
                if platform == "android":
                    _export_epub_to_android(out_path, log=self.services.get_logger())
                msg = f"Omnibus EPUB hazır ({len(states)} bölüm): {Path(out_path).name}"
                def on_done(dt, m=msg):
                    if not self._ui_alive:
                        return
                    self.append_log(f"[Omnibus]: {m}")
                    self.update_status(m, transient=True)
                    self.refresh_library_list()
                    if self.sm.current == 'library':
                        self.library_screen.set_filter('omnibus')
                self._ui_jobs.schedule(on_done)
            except Exception as exc:
                err_msg = f"Omnibus EPUB oluşturulamadı: {exc}"
                self._ui_jobs.schedule(lambda dt, m=err_msg: (
                    self.append_log(f"[Omnibus Hatası]: {m}"),
                    self.update_status(m, transient=True),
                ))

        self._ui_jobs.start(worker)

    def cancel_all_reset_confirmation(self):
        pending = bool(self._confirm_all_reset_until)
        self._confirm_all_reset_until = 0
        self._ui_jobs.unschedule(self._reset_confirm_button_label)
        if self._ui_alive and pending:
            self.reset_all_btn.text = 'Tüm Bölümleri Sıfırla'
            self.btn_lib_clear_all.text = 'Tümünü Sil'
            self.library_screen.apply_filters(reset_scroll=False)

    def _open_completed_epub(self, state: TranslationState):
        try:
            cfg = self.services.get_config()
            from src.epub_builder import get_epub_path
            rel_ch = state.chapter_key or None
            epub_path = get_epub_path(state, cfg.output.epub_dir, rel_ch)
            if not epub_path.exists():
                epub_path = Path(
                    self.services.build_epub_from_state(
                        state,
                        output_dir=cfg.output.epub_dir,
                        relative_chapter_number=rel_ch,
                    )
                )

            ok, msg = self.services.get_background_manager().open_epub_file(str(epub_path))
            self.append_log(f"[EPUB Okuyucu]: {msg}")
            self.update_status(msg, transient=True)
        except Exception as e:
            self.append_log(f"[EPUB Açma Hatası]: {e}")

    def _load_state_into_form(self, state: TranslationState):
        if state.chapter_key and state.arc_number > 0:
            self.arc_input.text = str(state.arc_number)
            self.range_input.text = state.chapter_key
        elif state.arc_number > 0:
            self.arc_input.text = str(state.arc_number)
        if state.source_type in ("wct", "syosetu"):
            self.set_source(state.source_type)
        self.switch_tab("translate")
        self.update_status(f"Seçildi: {state.chapter_id} (%{int(state.progress_percent)})")

    # ---------------- SEKME 3: MODELLER & TERİM SÖZLÜĞÜ ----------------

    def _build_models_and_glossary_tab(self):
        self.models_screen.build_content()

    def _switch_sub_models_tab(self, view_name: str):
        if view_name == "models_view":
            self.switch_tab("settings")
            self.settings_screen.models_disclosure.expanded = True
            self.refresh_models_list()
        else:
            self.switch_tab("models")
            self.refresh_glossary_list()

    def _on_glossary_search_typing(self, instance, value):
        self._ui_jobs.unschedule(self._debounced_glossary_search)
        self._ui_jobs.schedule(self._debounced_glossary_search, 0.20)

    def _debounced_glossary_search(self, dt):
        self.refresh_glossary_list()

    def refresh_glossary_list(self, *, status_override: Optional[str] = None, status_color=None):
        try:
            cfg = self.services.get_config()
            gl = self.services.get_glossary(cfg.glossary.path)
            stats = gl.get_stats()
            query = self.gl_search_input.text.strip()
            active_filter = getattr(self.models_screen, "_filter", "all")
            pending_del = getattr(self, "_confirm_delete_term", None)
            now = time.monotonic()
            confirming_src = pending_del[0] if (pending_del and now <= pending_del[1]) else None

            gl_sig = (
                id(gl),
                getattr(gl, "_user_revision", None),
                stats.total_terms,
                stats.user_terms,
                tuple(sorted(gl.user_custom_terms.items())),
                query,
                active_filter,
                confirming_src,
                status_override,
                tuple(status_color) if status_color is not None else None,
            )
            if getattr(self, "_last_glossary_render_sig", None) == gl_sig:
                return

            results = gl.search(query=query, limit=5000)

            custom_count = 0
            base_count = 0
            rv_data = []
            for src_term, tr_term, cat in results:
                is_user = cat.strip().lower() in ("user", "özel")
                if is_user:
                    custom_count += 1
                else:
                    base_count += 1
                if active_filter == "custom" and not is_user:
                    continue
                if active_filter == "base" and is_user:
                    continue
                title, _color = CATEGORY_TR_MAP.get(cat.strip().lower(), ("TERİM", C_SECONDARY))
                rv_data.append({
                    "src_term": src_term,
                    "tr_term": tr_term,
                    "combined_text": _sanitize_ui_text(f"{src_term} → {tr_term}"),
                    "cat_label": title,
                    "is_custom": is_user,
                    "confirming_delete": bool(is_user and confirming_src == src_term),
                    "edit_callback": self._on_edit_glossary_term,
                    "delete_callback": self._confirm_delete_glossary_term if is_user else None,
                })

            if hasattr(self.models_screen, "gl_filter_buttons"):
                self.models_screen.gl_filter_buttons["all"].text = f"Tümü ({custom_count + base_count})"
                self.models_screen.gl_filter_buttons["custom"].text = f"Özel ({custom_count})"
                self.models_screen.gl_filter_buttons["base"].text = f"Yerleşik ({base_count})"

            if status_override:
                self.gl_status_lbl.text = status_override
                self.gl_status_lbl.color = status_color or C_SUCCESS_TEXT
            elif not rv_data:
                self.gl_status_lbl.text = "Eşleşen terim bulunamadı."
                self.gl_status_lbl.color = C_MUTED
            else:
                self.gl_status_lbl.text = (
                    f"Toplam: {stats.total_terms} terim ({stats.user_terms} özel) · "
                    f"Gösterilen: {len(rv_data)}"
                )
                self.gl_status_lbl.color = C_MUTED

            self.gl_rv.data = rv_data
            self._last_glossary_render_sig = gl_sig
        except Exception as e:
            self._last_glossary_render_sig = None
            self.gl_status_lbl.text = f"Sözlük yüklenemedi: {e}"
            self.gl_status_lbl.color = C_DANGER_TEXT

    def _on_edit_glossary_term(self, src_term: str, tr_term: str):
        self.models_screen.add_term.expanded = True
        self.gl_src_input.text = src_term
        self.gl_tr_input.text = tr_term
        self.gl_status_lbl.text = f"Düzenleniyor: '{src_term}' — yeni karşılığı yazıp 'Terimi Kaydet'e dokunun."
        self.gl_status_lbl.color = C_TEXT

    def _reset_glossary_delete_confirm(self, dt=0):
        pending = getattr(self, "_confirm_delete_term", None)
        if pending and time.monotonic() > pending[1]:
            self._confirm_delete_term = None

    @staticmethod
    def _format_sync_cursor(prefix: str, cursor) -> str:
        if not cursor:
            return ""
        if isinstance(cursor, dict):
            arc = cursor.get("arc")
            ch = cursor.get("chapter") or cursor.get("chapter_key") or cursor.get("last_chapter")
            if arc is not None and ch:
                return f"{prefix} Arc {arc}/{ch}"
            if arc is not None:
                return f"{prefix} Arc {arc}"
            if ch:
                return f"{prefix} {ch}"
            return ""
        text = str(cursor).strip()
        if not text:
            return ""
        if text.lower().startswith(prefix.lower()):
            return text
        return f"{prefix} {text}"

    def _format_glossary_sync_detail(self, status) -> str:
        parts = []
        last_summary = getattr(status, "last_summary", None)
        if isinstance(last_summary, str) and last_summary.strip():
            parts.append(last_summary.strip())
        elif isinstance(last_summary, dict) and last_summary:
            summary_bits = []
            added = last_summary.get("added_terms") or 0
            resolved = last_summary.get("resolved_conflicts") or 0
            voices = last_summary.get("updated_voices") or 0
            if added:
                summary_bits.append(f"+{added} terim")
            if resolved:
                summary_bits.append(f"{resolved} çakışma")
            if voices:
                summary_bits.append(f"{voices} karakter")
            if summary_bits:
                parts.append(" · ".join(summary_bits))

        wct_txt = self._format_sync_cursor("WCT", getattr(status, "wct_cursor", None))
        if wct_txt:
            parts.append(wct_txt)
        syo_txt = self._format_sync_cursor("Syo", getattr(status, "syosetu_cursor", None))
        if syo_txt:
            parts.append(syo_txt)
        if parts:
            return " · ".join(parts)
        return "WCT MoS + yeni EN/JP bölümleri haftalık taranır."

    def _refresh_glossary_sync_status(self, status=None):
        try:
            st = status if status is not None else self.services.get_glossary_sync_manager().get_status()
        except Exception:
            return
        if st is None:
            return
        countdown_lbl = getattr(self.models_screen, "gl_sync_countdown_lbl", None)
        if countdown_lbl is not None:
            countdown_text = getattr(st, "countdown_text", None) or "İlk tarama bekliyor"
            countdown_lbl.text = f"Oto tarama: {countdown_text}"
        detail_lbl = getattr(self.models_screen, "gl_sync_detail_lbl", None)
        if detail_lbl is not None and (status is not None or not self._glossary_syncing):
            detail_lbl.text = self._format_glossary_sync_detail(st)

    def _maybe_sync_glossary_on_startup(self):
        try:
            mgr = self.services.get_glossary_sync_manager()
            status = mgr.get_status()
            if self._ui_alive:
                self._refresh_glossary_sync_status(status)
            if not mgr.should_sync():
                return
        except Exception:
            return
        if (
            getattr(self, "is_translating", False)
            or getattr(self, "is_running", False)
            or self._glossary_syncing
        ):
            return
        self._start_glossary_sync(force=False)

    def _on_sync_glossary_now(self, instance=None):
        if self._glossary_syncing:
            self.update_status("Sözlük taraması zaten sürüyor…", transient=True)
            return
        self._start_glossary_sync(force=True)

    def _start_glossary_sync(self, *, force: bool):
        self._glossary_syncing = True
        self._glossary_sync_cancel.clear()

        btn = getattr(self.models_screen, "btn_sync_glossary_now", None)
        if btn is not None:
            btn.disabled = True
            btn.text = "Taranıyor…"
        detail_lbl = getattr(self.models_screen, "gl_sync_detail_lbl", None)
        if detail_lbl is not None:
            detail_lbl.text = "WCT MoS ve yeni bölümler taranıyor…"

        def _progress(msg):
            text = str(msg or "").strip()
            if not text:
                return

            def _apply_progress(dt, m=text):
                if not self._ui_alive or not self._glossary_syncing:
                    return
                lbl = getattr(self.models_screen, "gl_sync_detail_lbl", None)
                if lbl is not None:
                    lbl.text = m

            self._ui_jobs.schedule(_apply_progress)

        def _worker():
            try:
                mgr = self.services.get_glossary_sync_manager()
                res = mgr.sync_now(
                    force=force,
                    progress_cb=_progress,
                    cancel_event=self._glossary_sync_cancel,
                )

                def _done(dt, result=res):
                    self._glossary_syncing = False
                    b = getattr(self.models_screen, "btn_sync_glossary_now", None)
                    if b is not None:
                        b.disabled = False
                        b.text = "Şimdi Tara"
                    if not self._ui_alive:
                        return
                    st = getattr(result, "status", None)
                    if st is not None:
                        self._refresh_glossary_sync_status(st)
                    else:
                        self._refresh_glossary_sync_status()
                    err = getattr(result, "error", None)
                    added = getattr(result, "added_terms", 0) or 0
                    resolved = getattr(result, "resolved_conflicts", 0) or 0
                    voices = getattr(result, "updated_voices", 0) or 0
                    if err:
                        lbl = getattr(self.models_screen, "gl_sync_detail_lbl", None)
                        if lbl is not None:
                            lbl.text = f"Tarama hatası: {err}"
                        if force:
                            self.update_status(f"Sözlük taraması başarısız: {err}", transient=True)
                        return
                    if added > 0 or resolved > 0:
                        self._glossary_sig = None
                        self._last_glossary_render_sig = None
                        self.refresh_glossary_list()
                    if force or added > 0 or resolved > 0 or voices > 0:
                        summary = getattr(result, "summary_text", None) or "Sözlük taraması tamamlandı."
                        self.update_status(summary, transient=True)

                self._ui_jobs.schedule(_done)
            except Exception as exc:
                err_msg = str(exc)

                def _err(dt, msg=err_msg):
                    self._glossary_syncing = False
                    b = getattr(self.models_screen, "btn_sync_glossary_now", None)
                    if b is not None:
                        b.disabled = False
                        b.text = "Şimdi Tara"
                    if not self._ui_alive:
                        return
                    lbl = getattr(self.models_screen, "gl_sync_detail_lbl", None)
                    if lbl is not None:
                        lbl.text = f"Tarama hatası: {msg}"
                    if force:
                        self.update_status(f"Sözlük taraması başarısız: {msg}", transient=True)

                self._ui_jobs.schedule(_err)

        started = self._ui_jobs.start(_worker)
        if not started:
            self._glossary_syncing = False
            if btn is not None:
                btn.disabled = False
                btn.text = "Şimdi Tara"
            if self._ui_alive and self.sm.current == "models":
                self.refresh_glossary_list()

    def _confirm_delete_glossary_term(self, src_term: str):
        now = time.monotonic()
        pending = getattr(self, "_confirm_delete_term", None)
        if pending and pending[0] == src_term and now <= pending[1]:
            self._confirm_delete_term = None
            self._on_delete_glossary_term(src_term)
            return
        self._confirm_delete_term = (src_term, now + 4.0)
        self._ui_jobs.schedule_latest("gl-del-reset", self._reset_glossary_delete_confirm, 4.1)
        self.refresh_glossary_list(
            status_override=f"'{src_term}' terimini silmek için 4 sn içinde tekrar 'Onayla?'ya dokunun.",
            status_color=C_WARNING_TEXT,
        )

    def _on_add_glossary_term(self, instance):
        src_t = self.gl_src_input.text.strip()
        tr_t = self.gl_tr_input.text.strip()
        if not src_t or not tr_t:
            self.gl_status_lbl.text = "Lütfen hem kaynak hem Türkçe terimi girin."
            self.gl_status_lbl.color = C_WARNING_TEXT
            return
        try:
            cfg = self.services.get_config()
            gl = self.services.get_glossary(cfg.glossary.path)
            if gl.add_user_term(src_t, tr_t):
                self.gl_src_input.text = ""
                self.gl_tr_input.text = ""
                self.append_log(f"[Sözlük]: Terim kaydedildi -> {src_t} = {tr_t}")
                self.refresh_glossary_list(
                    status_override=f"Kaydedildi: {src_t} → {tr_t}",
                    status_color=C_SUCCESS_TEXT,
                )
            else:
                self.gl_status_lbl.text = "Geçersiz terim formatı (noktalama veya cümle içeremez)."
                self.gl_status_lbl.color = C_WARNING_TEXT
        except Exception as e:
            self.gl_status_lbl.text = f"Hata: {e}"
            self.gl_status_lbl.color = C_DANGER_TEXT

    def _glossary_backup_path(self) -> Path:
        if platform == "android":
            try:
                from jnius import autoclass
                Environment = autoclass("android.os.Environment")
                pub = Path(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS).getAbsolutePath())
                return pub / "EMT_Translator" / "emt_glossary_backup.json"
            except Exception:
                pass
        return Path(self.services.paths[1]) / "emt_glossary_backup.json"

    def _on_export_glossary_backup(self):
        try:
            cfg = self.services.get_config()
            gl = self.services.get_glossary(cfg.glossary.path)
            dest = self._glossary_backup_path()
            count = gl.export_user_terms_json(dest)
            msg = f"{count} özel terim yedeklendi: {dest.name}"
            self.append_log(f"[Sözlük]: {msg}")
            self.refresh_glossary_list(status_override=msg, status_color=C_SUCCESS_TEXT)
            self.update_status(msg, transient=True)
        except Exception as exc:
            self.update_status(f"Sözlük yedeklenemedi: {exc}", transient=True)

    def _on_import_glossary_backup(self):
        try:
            cfg = self.services.get_config()
            gl = self.services.get_glossary(cfg.glossary.path)
            src = self._glossary_backup_path()
            added = gl.import_user_terms_json(src)
            msg = f"Yedekten {added} özel terim içe aktarıldı."
            self.append_log(f"[Sözlük]: {msg}")
            self.refresh_glossary_list(status_override=msg, status_color=C_SUCCESS_TEXT)
            self.update_status(msg, transient=True)
        except Exception as exc:
            self.update_status(f"Sözlük içe aktarılamadı: {exc}", transient=True)

    def _on_delete_glossary_term(self, src_term: str):
        try:
            cfg = self.services.get_config()
            gl = self.services.get_glossary(cfg.glossary.path)
            if gl.remove_user_term(src_term):
                self.append_log(f"[Sözlük]: '{src_term}' özel terimi kaldırıldı.")
                self.refresh_glossary_list()
        except Exception as e:
            self.append_log(f"[Sözlük Hatası]: {e}")

    def refresh_models_list(self):
        try:
            cfg = self.services.get_config(reload=True)
            self.user_models = list(cfg.models) if cfg.models else list(DEFAULT_GEMINI_MODELS)
        except Exception:
            if not self.user_models:
                self.user_models = list(DEFAULT_GEMINI_MODELS)

        self.models_list_box.clear_widgets()
        total = len(self.user_models)

        for idx, model_name in enumerate(self.user_models):
            self.models_list_box.add_widget(self._create_model_card(idx, model_name, total))

    def _create_model_card(self, idx: int, model_name: str, total: int) -> CardBox:
        card = CardBox(
            orientation='horizontal',
            bg_color=C_SURFACE_CONTAINER,
            border_color=C_HAIRLINE,
            padding=[dp(12), dp(6), dp(6), dp(6)],
            spacing=dp(6),
            size_hint_y=None,
            height=dp(64),
            radius_val=dp(14),
        )
        info = BoxLayout(orientation='vertical', spacing=dp(2))
        role = 'ANA MODEL' if idx == 0 else 'YEDEK'
        role_lbl = Label(
            text=f'{idx + 1}. · {role}',
            font_size='10.5sp',
            color=C_SUCCESS_TEXT if idx == 0 else C_MUTED,
            halign='left',
            valign='middle',
            size_hint_y=None,
            height=sp(16),
            markup=False,
        )
        role_lbl.bind(size=lambda w, v: setattr(w, 'text_size', v))
        name_lbl = Label(
            text=model_name,
            font_size='12.5sp',
            bold=True,
            color=C_TEXT,
            halign='left',
            valign='middle',
            shorten=True,
            shorten_from='right',
            markup=False,
        )
        name_lbl.bind(size=lambda w, v: setattr(w, 'text_size', v))
        info.add_widget(role_lbl)
        info.add_widget(name_lbl)
        card.add_widget(info)

        actions = BoxLayout(spacing=dp(4), size_hint_x=None, width=dp(152))
        for text, action, disabled, is_del in (
            ('↑', lambda _, i=idx: self._move_model(i, -1), idx == 0, False),
            ('↓', lambda _, i=idx: self._move_model(i, 1), idx >= total - 1, False),
            ('Sil', lambda btn, i=idx, m=model_name: self._confirm_delete_model(btn, i, m), total <= 1, True),
        ):
            button = ModernButton(
                text=text,
                font_size='12sp',
                btn_color=C_DANGER if is_del else C_SURFACE_HIGH,
                disabled=disabled,
                size_hint=(None, None),
                size=(dp(48), dp(48)),
                pos_hint={'center_y': 0.5},
                radius_val=dp(14),
                visual_inset=dp(6),
            )
            button.bind(on_release=action)
            actions.add_widget(button)
        card.add_widget(actions)
        return card

    def _confirm_delete_model(self, button, idx: int, model_name: str):
        now = time.monotonic()
        pending = getattr(self, "_confirm_delete_model_state", None)
        if pending and pending[0] == (idx, model_name) and now <= pending[1]:
            self._confirm_delete_model_state = None
            self._delete_model(idx)
            return
        self._confirm_delete_model_state = ((idx, model_name), now + 4.0)
        button.text = "Onayla?"
        self.models_status_lbl.text = f"'{model_name}' modelini silmek için 4 sn içinde tekrar dokunun."
        def _reset(dt, btn=button):
            st = getattr(self, "_confirm_delete_model_state", None)
            if st and time.monotonic() > st[1]:
                self._confirm_delete_model_state = None
                if btn.text == "Onayla?":
                    btn.text = "Sil"
        self._ui_jobs.schedule_latest("model-del-reset", _reset, 4.1)

    def _persist_models(self, status_msg: str, models):
        if self.services.save_user_models(models, expected_models=list(self.user_models)):
            self.user_models = list(models)
            if self.user_models and hasattr(self, "translate_screen") and hasattr(self.translate_screen, "active_model_badge"):
                self.active_model_badge.text = self.user_models[0]
            self.models_status_lbl.text = status_msg
            self.models_status_lbl.color = C_SUCCESS_TEXT
            self.append_log(f"[Modeller]: Güncel sıra -> {', '.join(self.user_models)}")
            self.refresh_models_list()
        else:
            self.models_status_lbl.text = "Model listesi kaydedilemedi; listeyi yenileyip yeniden deneyin."
            self.models_status_lbl.color = C_DANGER_TEXT
            self.refresh_models_list()

    def _move_model(self, index: int, direction: int):
        if self.is_running:
            self.models_status_lbl.text = "Çeviri çalışırken sıralama değiştirilemez."
            self.models_status_lbl.color = C_WARNING_TEXT
            return
        target = index + direction
        if 0 <= target < len(self.user_models):
            models = list(self.user_models)
            models[index], models[target] = models[target], models[index]
            moved_name = models[target]
            self._persist_models(f"'{moved_name}' {target + 1}. sıraya taşındı.", models)

    def _delete_model(self, index: int):
        if self.is_running:
            self.models_status_lbl.text = "Çeviri çalışırken model silinemez."
            self.models_status_lbl.color = C_WARNING_TEXT
            return
        if len(self.user_models) <= 1:
            self.models_status_lbl.text = "En az 1 model listede kalmalıdır."
            self.models_status_lbl.color = C_WARNING_TEXT
            return
        models = list(self.user_models)
        removed = models.pop(index)
        self._persist_models(f"'{removed}' listeden kaldırıldı.", models)

    def _on_add_model(self, instance):
        if self.is_running:
            self.models_status_lbl.text = "Çeviri çalışırken model eklenemez."
            self.models_status_lbl.color = C_WARNING_TEXT
            return
        raw = self.new_model_input.text.strip().lower()
        if not raw:
            self.models_status_lbl.text = "Lütfen geçerli bir model adı yazın."
            self.models_status_lbl.color = C_WARNING_TEXT
            return
        if not re.match(r"^[a-z0-9._-]+$", raw):
            self.models_status_lbl.text = "Geçersiz karakter! (Örn: gemini-3.5-flash-lite)"
            self.models_status_lbl.color = C_DANGER_TEXT
            return
        if raw in self.user_models:
            self.models_status_lbl.text = f"'{raw}' zaten listede mevcut."
            self.models_status_lbl.color = C_WARNING_TEXT
            return

        self._persist_models(f"'{raw}' listeye eklendi.", [*self.user_models, raw])
        if raw in self.user_models:
            self.new_model_input.text = ""

    def _on_reset_default_models(self, instance):
        if self.is_running:
            self.models_status_lbl.text = "Çeviri çalışırken sıfırlanamaz."
            self.models_status_lbl.color = C_WARNING_TEXT
            return
        self._persist_models("Varsayılan model listesi geri yüklendi.", list(DEFAULT_GEMINI_MODELS))

    # ---------------- SEKME 4: AYARLAR, PİL, RPM & LOG EKRANI ----------------

    def _build_settings_tab(self):
        self.settings_screen.build_content()

    def _on_checkpoint_benchmark(self, instance):
        if getattr(self, '_benchmark_busy', False):
            return
        if self.is_running or getattr(self, '_toc_busy', False) or getattr(self, '_checking_updates', False):
            self.update_status('Yerel hız testi için önce çalışan işin bitmesini bekleyin.')
            return
        from src.checkpoint_benchmark import run_checkpoint_benchmark
        self._benchmark_busy = True
        self.btn_benchmark.disabled = True
        self.btn_benchmark.text = 'Ölçülüyor...'
        self.update_status('Geçici 100–5000 bölümle yerel hız testi başladı; birkaç dakika sürebilir.')
        directory = self.services.get_platform_paths()[1]
        signal = self.services.cancellation(self._ui_jobs.cancel_event)

        def finish(dt, report=None, error=None):
            self._benchmark_busy = False
            self.btn_benchmark.disabled = False
            self.btn_benchmark.text = 'Yerel Hız Testi'
            if error:
                self.update_status('Yerel hız testi tamamlanamadı; önceki rapor korundu.')
                self.append_log(f'[Yerel Hız Testi]: {error}')
                return
            self._benchmark_report = report
            self.btn_copy_benchmark.disabled = False
            for result in report['results']:
                self.append_log(f"[Yerel Hız Testi]: {result['chapters']} bölüm; P95 ilk liste "
                    f"{result['first_listing_new_manager']['p95_ms']} ms, sıcak liste "
                    f"{result['listing_warm']['p95_ms']} ms, kayıt "
                    f"{result['chunk_save_with_backup_and_index']['p95_ms']} ms.")
            self.update_status('Yerel hız testi tamamlandı; raporu kopyalayabilirsiniz.')

        def worker():
            try:
                report = run_checkpoint_benchmark(directory, cancel_event=signal,
                    log=self.services.get_logger(), runtime=platform,
                    progress=lambda message: self._ui_jobs.schedule(lambda dt, text=message: self.update_status(text)))
                self._ui_jobs.schedule(lambda dt: finish(dt, report=report))
            except TranslationCancelledError:
                self._ui_jobs.schedule(lambda dt: (
                    setattr(self, '_benchmark_busy', False),
                    setattr(self.btn_benchmark, 'disabled', False),
                    setattr(self.btn_benchmark, 'text', 'Yerel Hız Testi'),
                ))
            except Exception as exc:
                self._ui_jobs.schedule(lambda dt, error=type(exc).__name__: finish(dt, error=error))
        try:
            started = self._ui_jobs.start(worker)
        except Exception as exc:
            finish(0, error=type(exc).__name__)
        else:
            if started is None:
                finish(0, error='İş kuyruğu kapalı.')

    def _copy_benchmark_report(self, instance):
        report = getattr(self, '_benchmark_report', None)
        if report:
            try:
                Clipboard.copy(json.dumps(report, ensure_ascii=False, indent=2))
                self.update_status('Yerel hız testi raporu panoya kopyalandı.')
            except Exception:
                self.update_status('Rapor panoya kopyalanamadı; özel veri klasöründeki kopya korundu.')

    # ---------------- PİL İZNİ DURUM KONTROLÜ & İLK AÇILIŞ POP-UP'I ----------------

    def refresh_battery_permission_ui(self):
        bg_mgr = self.services.get_background_manager()
        is_ignored = bg_mgr.is_battery_optimization_ignored()
        follow = getattr(self.settings_screen, "_follow_card", None)
        if is_ignored:
            self.bg_status_lbl.text = "Arka Plan Çalışma İzni: Aktif"
            self.bg_status_lbl.color = C_SUCCESS_TEXT
            self.btn_battery.text = "Pil İzni Verildi"
            self.btn_battery.btn_color = C_SURFACE_CONTAINER
            self.btn_battery.disabled = True
            if follow is not None and self.btn_battery.parent is follow:
                follow.remove_widget(self.btn_battery)
        else:
            self.bg_status_lbl.text = "Arka Plan Pil Kısıtlaması: Açık"
            self.bg_status_lbl.color = C_MUTED
            self.btn_battery.text = "Pil İzni Ver"
            self.btn_battery.btn_color = C_PRIMARY_CONTAINER
            self.btn_battery.disabled = False
            if follow is not None and self.btn_battery.parent is None:
                idx = follow.children.index(self.bg_status_lbl) if self.bg_status_lbl in follow.children else 0
                follow.add_widget(self.btn_battery, index=idx)

    def _on_request_battery_permission(self, instance):
        bg_mgr = self.services.get_background_manager()
        bg_mgr.request_battery_optimization_exemption()
        self._ui_jobs.schedule(lambda dt: self.refresh_battery_permission_ui(), 2.0)

    def _check_first_run_battery_popup(self):
        if platform != "android":
            return
        bg_mgr = self.services.get_background_manager()
        if bg_mgr.is_battery_optimization_ignored():
            return
        try:
            settings = self.services.load_user_settings()
        except Exception:
            self.append_log("[Ayar Hatası]: Pil izni tercihi okunamadı; kayıt kurtarılmalı.")
            return
        if settings.get("battery_popup_dismissed", False):
            return

        modal = ModalView(
            size_hint=(0.90, None),
            height=dp(240),
            background="",
            background_color=(0, 0, 0, 0.65),
            auto_dismiss=False,
        )
        card = CardBox(
            orientation="vertical",
            padding=dp(18),
            spacing=dp(12),
            bg_color=C_CARD,
            border_color=C_HAIRLINE,
            radius_val=dp(20),
            size_hint=(1, 1),
        )
        content_scroll = style_scrollview(ScrollView(do_scroll_x=False, size_hint=(1, 1)))
        text_box = BoxLayout(orientation="vertical", spacing=dp(10), size_hint_y=None)
        text_box.bind(minimum_height=text_box.setter("height"))
        title = FlowLabel(
            text="Arka Planda Kesintisiz Çeviri",
            font_size="16sp",
            bold=True,
            color=C_TEXT,
        )
        desc = FlowLabel(
            text=(
                "Çoklu bölüm çevirilerinde ekran kapandığında veya başka uygulamaya "
                "geçtiğinizde Android'in çeviriyi durdurmaması için pil kısıtlamasını "
                "kaldırmanız önerilir."
            ),
            font_size="13sp",
            color=C_MUTED,
        )
        text_box.add_widget(title)
        text_box.add_widget(desc)
        content_scroll.add_widget(text_box)

        btn_row = BoxLayout(orientation="horizontal", spacing=dp(10), size_hint_y=None, height=dp(48))
        btn_later = ModernButton(
            text="Daha Sonra",
            font_size="13sp",
            btn_color=C_SECONDARY,
        )
        btn_allow = ModernButton(
            text="Şimdi İzin Ver",
            font_size="13sp",
            btn_color=C_PRIMARY,
        )

        def _fit_battery_modal(*_):
            desired = text_box.minimum_height + dp(48) + dp(48)
            modal.height = min(Window.height * 0.85, max(dp(180), desired))

        text_box.bind(minimum_height=_fit_battery_modal)

        def _dismiss_later(_):
            self.services.save_user_setting("battery_popup_dismissed", True)
            modal.dismiss()

        def _allow_now(_):
            self.services.save_user_setting("battery_popup_dismissed", True)
            modal.dismiss()
            bg_mgr.request_battery_optimization_exemption()
            self._ui_jobs.schedule(lambda dt: self.refresh_battery_permission_ui(), 2.0)

        btn_later.bind(on_release=_dismiss_later)
        btn_allow.bind(on_release=_allow_now)

        btn_row.add_widget(btn_later)
        btn_row.add_widget(btn_allow)

        card.add_widget(content_scroll)
        card.add_widget(btn_row)
        modal.add_widget(card)
        modal.bind(on_dismiss=lambda *_: setattr(self, "_battery_popup", None))
        self._battery_popup = modal
        _fit_battery_modal()
        modal.open()

    def _dismiss_battery_popup(self):
        popup = getattr(self, "_battery_popup", None)
        if popup is not None:
            self._battery_popup = None
            try:
                popup.dismiss()
            except Exception:
                pass


    def queue_resume_refresh(self):
        self._ui_jobs.schedule_latest('resume-banner', lambda dt: self.refresh_smart_resume_banner())

    def refresh_smart_resume_banner(self, auto_fill_initial: bool = False):
        try:
            prog = self.services.get_resume_target(source=self.selected_source)
            settings = self.services.load_user_settings()
            self.check_interval_hours = int(settings.get("update_check_interval_hours", 0))
            if hasattr(self, "btn_interval_cycle"):
                self.btn_interval_cycle.text = get_interval_label(self.check_interval_hours)
                self.btn_interval_cycle.btn_color = C_SUCCESS if self.check_interval_hours > 0 else C_SECONDARY

            self._next_suggested_arc = prog.active_arc
            self._next_suggested_ch = prog.next_chapter_to_translate

            remote_info = ''
            try:
                publication = self.services.get_update_check_status()['sources'].get(self.selected_source, {})
            except Exception:
                publication = {}
            if publication.get('keys'):
                from src.chapter_identity import chapter_sort_key
                latest = max(publication['keys'], key=chapter_sort_key)
                remote_info = f" (Yayın: Arc {publication['arc']} Bölüm {latest})"
            has_local = getattr(prog, 'has_local_progress', False)
            origin_arc = getattr(prog, 'resume_from_arc', 0) or prog.active_arc
            if getattr(prog, 'resume_incomplete', False):
                self.resume_info_lbl.text = f"Yarım kalan: Arc {origin_arc} Bölüm {prog.last_worked_chapter}{remote_info}"
                self.resume_info_lbl.color = C_WARNING_TEXT
            elif prog.last_completed_chapter != '0' or '0' in prog.completed_keys:
                self.resume_info_lbl.text = f"Son tamamlanan: Arc {origin_arc} Bölüm {prog.last_completed_chapter}{remote_info}"
                self.resume_info_lbl.color = C_SUCCESS_TEXT
            elif prog.last_worked_chapter != '0' or has_local:
                self.resume_info_lbl.text = f"Yarım kalan: Arc {origin_arc} Bölüm {prog.last_worked_chapter}{remote_info}"
                self.resume_info_lbl.color = C_WARNING_TEXT
            else:
                self.resume_info_lbl.text = f"Kayıtlı ilerleme yok{remote_info}"
                self.resume_info_lbl.color = C_MUTED

            source_label = 'WCT' if self.selected_source == 'wct' else 'Syosetu'
            source_full = 'WCT · İngilizce' if self.selected_source == 'wct' else 'Syosetu · Japonca'
            if hasattr(self, 'translate_screen') and hasattr(self.translate_screen, 'resume_source_badge'):
                self.resume_source_badge.text = source_full
                self.resume_source_badge.badge_color = (
                    C_SECONDARY_CONTAINER if self.selected_source == 'wct' else C_SURFACE_CONTAINER
                )
            if hasattr(self, 'translate_screen') and hasattr(self.translate_screen, 'resume_title_lbl'):
                if self._next_suggested_ch:
                    self.resume_title_lbl.text = f"Arc {prog.active_arc} · Bölüm {self._next_suggested_ch}"
                else:
                    self.resume_title_lbl.text = f"Arc {prog.active_arc} · Güncel"
            self.resume_info_lbl.text = f"{source_label} · Arc {prog.active_arc}\n{self.resume_info_lbl.text}"

            self.btn_load_next.disabled = not bool(self._next_suggested_ch)
            self.btn_load_next.text = (f"Sonrakini Seç ({self._next_suggested_ch})"
                                       if self._next_suggested_ch else 'Fihrist Tamamlandı')

            if auto_fill_initial and self._next_suggested_ch and (has_local or prog.last_completed_chapter != "0" or prog.last_worked_chapter != "0"):
                prev_restoring = self._restoring_ui_prefs
                self._restoring_ui_prefs = True
                try:
                    if not self._has_saved_translate_arc:
                        self.arc_input.text = str(self._next_suggested_arc)
                        self.range_input.text = str(self._next_suggested_ch)
                    elif self.arc_input.text.strip() == str(self._next_suggested_arc):
                        self.range_input.text = str(self._next_suggested_ch)
                    self._update_start_button_summary()
                finally:
                    self._restoring_ui_prefs = prev_restoring
        except Exception as e:
            self._next_suggested_ch = ''
            self.btn_load_next.disabled = True
            self.resume_info_lbl.text = 'Devam konumu okunamadı; kayıt korundu.'
            self.services.get_logger().debug(f"Smart resume güncellenemedi: {type(e).__name__}")

    def _on_apply_smart_next_chapter(self, instance):
        self.refresh_smart_resume_banner(auto_fill_initial=False)
        if not self._next_suggested_ch:
            self.update_status('Seçili kaynağın bilinen fihristi tamamlandı; yeni bölüm bekleniyor.')
            return
        self.arc_input.text = str(self._next_suggested_arc)
        self.range_input.text = str(self._next_suggested_ch)
        self._update_start_button_summary()
        self.update_status(
            f"Hazır: Arc {self._next_suggested_arc} Bölüm {self._next_suggested_ch} seçildi."
        )

    def set_update_check_interval(self, next_hours: int) -> bool:
        try:
            next_hours = int(next_hours)
        except (TypeError, ValueError):
            return False
        if not self.services.save_user_setting("update_check_interval_hours", next_hours):
            self.append_log("[Ayar Hatası]: Kontrol sıklığı kaydedilemedi; tekrar deneyin.")
            return False
        self.check_interval_hours = next_hours
        label = get_interval_label(next_hours)
        pal = ui_theme.get_active_theme()
        self.btn_interval_cycle.text = label
        self.btn_interval_cycle.btn_color = list(pal["success_bg"] if next_hours > 0 else pal["elevated"])

        if not self.services.get_background_manager().schedule_update_check_alarm(next_hours):
            self.btn_interval_cycle.btn_color = list(pal["warn_bg"])
            self.append_log('[Takip Hatası]: Tercih kaydedildi fakat sistem işi kurulamadı; uygulama açılışında yeniden denenecek.')
            return False
        self.append_log(f"[Yeni Bölüm Takibi]: Kontrol sıklığı '{label}' olarak ayarlandı.")
        return True

    def _cycle_update_check_interval(self, instance):
        hours_list = [h for h, _ in CHECK_INTERVAL_OPTIONS]
        try:
            idx = hours_list.index(self.check_interval_hours)
            next_hours = hours_list[(idx + 1) % len(hours_list)]
        except ValueError:
            next_hours = 24
        EMTAppLayout.set_update_check_interval(self, next_hours)

    def _on_check_new_chapters_now(self, instance):
        if getattr(self, "_checking_updates", False):
            return
        self._checking_updates = True
        self.btn_check_now.text = "Bakılıyor..."
        self.btn_check_now.disabled = True

        def _worker():
            try:
                res = self.services.check_for_new_chapters(cancel_event=self._ui_jobs.cancel_event)
                delivered = self.services.deliver_pending_notifications()
                def _ui_done(dt):
                    self._checking_updates = False
                    self.btn_check_now.text = "Şimdi Kontrol"
                    self.btn_check_now.disabled = False
                    self.refresh_smart_resume_banner(auto_fill_initial=False)
                    msg = (
                        f"[Bölüm Kontrolü] WCT Arc {getattr(res, 'wct_arc', 0)}: {res.wct_latest} | "
                        f"Syosetu Arc {getattr(res, 'syosetu_arc', 0)}: {res.syosetu_latest}"
                    )
                    self.append_log(msg)
                    warnings = getattr(res, 'catalog_warnings', ())
                    if warnings:
                        self.append_log(f"[Kısmi Kontrol]: Tam fihrist doğrulanamadı: {', '.join(warnings)}. Kayıtlı liste korundu.")
                    if res.has_new_wct or res.has_new_syosetu:
                        self.update_status(res.notification_title)
                        if not delivered:
                            self.append_log('[Bildirim]: Yeni yayın kaydedildi; bildirim izni/kanalı veya gönderim engeli nedeniyle bekliyor.')
                    else:
                        self.update_status(
                            'Kontrol kısmi; kayıtlı fihrist korundu.' if warnings else
                            f"Yeni bölüm bulunmadı. (WCT: Blm {res.wct_latest}, Syosetu: Blm {res.syosetu_latest})"
                        )
                self._ui_jobs.schedule(_ui_done)
            except TranslationCancelledError:
                def _ui_cancel(dt):
                    self._checking_updates = False
                    self.btn_check_now.text = "Şimdi Kontrol"
                    self.btn_check_now.disabled = False
                self._ui_jobs.schedule(_ui_cancel)
            except Exception as exc:
                def _ui_err(dt, error_message=str(exc)):
                    self._checking_updates = False
                    self.btn_check_now.text = "Şimdi Kontrol"
                    self.btn_check_now.disabled = False
                    self.append_log(f"[Kontrol Hatası]: {error_message}")
                self._ui_jobs.schedule(_ui_err)

        self._ui_jobs.start(_worker)

    def _maybe_run_periodic_check_on_startup(self):
        try:
            settings = self.services.load_user_settings()
            interval_hours = int(settings.get('update_check_interval_hours', 0))
            if interval_hours <= 0:
                return
            if not self.services.get_background_manager().schedule_update_check_alarm(interval_hours):
                self.append_log('[Takip Hatası]: Sistem işi kurulamadı; takip tercihi korundu.')
            status = self.services.get_update_check_status()
            due = time.time() - status.get('last_success_ts', 0) >= interval_hours * 3600
            if not due and not status['pending']:
                return
        except Exception as exc:
            self.append_log('[Takip Hatası]: Kayıt okunamadı; veri korunarak kontrol durduruldu.')
            self.services.get_logger().debug('Takip başlangıç hatası: %s', type(exc).__name__)
            return

        def _bg_startup_check():
            try:
                res = self.services.check_for_new_chapters(cancel_event=self._ui_jobs.cancel_event) if due else None
                delivered = self.services.deliver_pending_notifications()
                def done(dt):
                    self.refresh_smart_resume_banner(auto_fill_initial=False)
                    if res and (res.has_new_wct or res.has_new_syosetu):
                        self.update_status(res.notification_title)
                        self.append_log(f'[Yeni Yayın]: {res.notification_body}')
                    if not delivered:
                        self.append_log('[Bildirim]: Bekleyen yayın bildirimi gönderilemedi; kaydı korunuyor.')
                    if res and res.catalog_warnings:
                        self.append_log('[Kısmi Kontrol]: Bazı kaynaklara erişilemedi; tekrar denenecek.')
                self._ui_jobs.schedule(done)
            except TranslationCancelledError:
                pass
            except Exception as exc:
                self._ui_jobs.schedule(lambda dt: self.append_log('[Takip Hatası]: Kontrol tamamlanamadı; bekleyen yayınlar korunuyor.'))
                self.services.get_logger().debug('Takip kontrol hatası: %s', type(exc).__name__)
        self._ui_jobs.start(_bg_startup_check)

    # ---------------- UYGULAMA SÜRÜM GÜNCELLEMESİ (GITHUB RELEASES) ----------------

    def _set_app_update_status_text(self, text: str, color=None):
        lbl = getattr(self.settings_screen, "app_update_status_lbl", None)
        if lbl is not None:
            lbl.text = text
            if color is not None:
                lbl.color = color

    def _show_app_update_banner(self, release):
        self._app_update_release = release
        banner = getattr(self, "_app_update_banner", None)
        if banner is None:
            return
        self._app_update_banner_lbl.text = f"Yeni sürüm mevcut: v{release.version}"
        banner.height = dp(48)
        banner.opacity = 1.0
        if banner.parent is None and self.sm in self.children:
            idx = self.children.index(self.sm) + 1
            self.add_widget(banner, index=idx)

    def _hide_app_update_banner(self):
        banner = getattr(self, "_app_update_banner", None)
        if banner is None:
            return
        banner.height = 0
        banner.opacity = 0.0
        if banner.parent is self:
            self.remove_widget(banner)

    def _dismiss_app_update_popup(self, *args):
        popup = getattr(self, "_app_update_popup", None)
        self._app_update_popup = None
        if popup is not None:
            try:
                popup.dismiss(animation=False)
            except Exception:
                pass
            cancel_widget_animations(popup)

    def _open_pending_app_update_modal(self):
        rel = getattr(self, "_app_update_release", None)
        if rel is not None:
            self._show_app_update_modal(rel)

    def _show_app_update_modal(self, release):
        self._dismiss_app_update_popup()
        self._app_update_release = release
        from src import __version__

        modal = ModalView(
            size_hint=(0.92, None),
            height=min(dp(500), max(dp(340), Window.height * 0.76)),
            auto_dismiss=True,
            background="",
            background_color=(0, 0, 0, 0.72),
        )
        card = CardBox(
            orientation="vertical",
            bg_color=C_CARD,
            border_color=C_HAIRLINE,
            padding=[dp(18), dp(16)],
            spacing=dp(10),
            radius_val=dp(20),
        )
        title_lbl = FlowLabel(
            text=f"Yeni Sürüm Mevcut: v{release.version}",
            font_size="16sp",
            bold=True,
            color=C_TEXT,
        )
        sub_lbl = FlowLabel(
            text=f"Mevcut sürüm: v{__version__} → Yeni sürüm: v{release.version}",
            font_size="12sp",
            color=C_PRIMARY,
        )
        notes_text = (release.body or "Bu sürüm için sürüm notu eklenmemiş.").strip()
        if len(notes_text) > 3500:
            notes_text = notes_text[:3500].rstrip() + "…"
        notes_scroll = style_scrollview(ScrollView(do_scroll_x=False, size_hint=(1, 1)))
        notes_lbl = FlowLabel(text=notes_text, font_size="12.5sp", color=C_TEXT)
        notes_lbl.line_height = 1.4
        notes_scroll.add_widget(notes_lbl)

        prog_bar = SmoothProgressBar(
            max_val=100.0,
            val=0.0,
            size_hint_y=None,
            height=dp(6),
            opacity=0.0,
        )
        status_lbl = FlowLabel(
            text=(
                f"APK boyutu: {release.apk_size / (1024 * 1024):.1f} MB"
                if release.apk_size > 0 else "GitHub Releases üzerinden indirilebilir."
            ),
            font_size="11.5sp",
            color=C_MUTED,
        )

        btn_install = ModernButton(
            text="İndir ve Kur" if release.apk_url else "GitHub'da Aç",
            font_size="13sp",
            btn_color=C_PRIMARY,
            size_hint_y=None,
            height=dp(48),
            radius_val=dp(20),
        )
        row_secondary = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(46), spacing=dp(8))
        btn_browser = ModernButton(
            text="Tarayıcıda Aç",
            font_size="12sp",
            btn_color=C_SURFACE_CONTAINER,
            size_hint_y=None,
            height=dp(46),
            radius_val=dp(18),
        )
        btn_skip = ModernButton(
            text="Bu Sürümü Atla",
            font_size="12sp",
            btn_color=C_SURFACE_CONTAINER,
            size_hint_y=None,
            height=dp(46),
            radius_val=dp(18),
        )
        row_secondary.add_widget(btn_browser)
        row_secondary.add_widget(btn_skip)

        btn_later = ModernButton(
            text="Sonra",
            font_size="12sp",
            btn_color=C_CARD,
            size_hint_y=None,
            height=dp(42),
            radius_val=dp(18),
        )

        def _on_install(*_):
            if not release.apk_url:
                ok, msg = self.services.get_background_manager().open_url(release.html_url)
                status_lbl.text = msg
                if ok:
                    self._dismiss_app_update_popup()
                return
            self._start_app_update_download(
                release,
                status_lbl=status_lbl,
                prog_bar=prog_bar,
                btn_install=btn_install,
            )

        def _on_browser(*_):
            ok, msg = self.services.get_background_manager().open_url(release.html_url)
            status_lbl.text = msg
            if ok:
                self.update_status(msg, transient=True)

        def _on_skip(*_):
            try:
                self.services.get_app_update_manager().dismiss_version(release.version)
            except Exception:
                pass
            self._hide_app_update_banner()
            self._dismiss_app_update_popup()
            self.update_status(f"v{release.version} bildirimi atlandı.", transient=True)

        btn_install.bind(on_release=_on_install)
        btn_browser.bind(on_release=_on_browser)
        btn_skip.bind(on_release=_on_skip)
        btn_later.bind(on_release=self._dismiss_app_update_popup)

        card.add_widget(title_lbl)
        card.add_widget(sub_lbl)
        card.add_widget(notes_scroll)
        card.add_widget(prog_bar)
        card.add_widget(status_lbl)
        card.add_widget(btn_install)
        card.add_widget(row_secondary)
        card.add_widget(btn_later)
        modal.add_widget(card)

        def _closed(*_):
            if self._app_update_popup is modal:
                self._app_update_popup = None

        modal.bind(on_dismiss=_closed)
        self._app_update_popup = modal
        modal.open(animation=False)

    def _start_app_update_download(self, release, *, status_lbl, prog_bar, btn_install):
        if self._app_update_downloading:
            return
        self._app_update_downloading = True
        self._app_update_cancel.clear()
        btn_install.disabled = True
        btn_install.text = "İndiriliyor…"
        prog_bar.opacity = 1.0
        prog_bar.val = 2.0
        status_lbl.text = "APK indiriliyor…"
        status_lbl.color = C_MUTED

        def _worker():
            last_ui_ts = [0.0]

            def _on_progress(downloaded: int, total: int):
                now = time.monotonic()
                if now - last_ui_ts[0] < 0.12 and (total <= 0 or downloaded < total):
                    return
                last_ui_ts[0] = now
                pct = (downloaded * 100.0 / total) if total > 0 else 50.0
                dl_mb = downloaded / (1024 * 1024)
                tot_mb = total / (1024 * 1024) if total > 0 else 0.0
                msg = (
                    f"İndiriliyor… %{pct:.0f} ({dl_mb:.1f} / {tot_mb:.1f} MB)"
                    if tot_mb > 0 else f"İndiriliyor… {dl_mb:.1f} MB"
                )

                def _upd(dt, p=pct, m=msg):
                    if not self._ui_alive:
                        return
                    prog_bar.val = max(2.0, min(98.0, p))
                    status_lbl.text = m

                self._ui_jobs.schedule(_upd)

            try:
                bg = self.services.get_background_manager()
                dest_dir = bg.get_update_cache_dir(fallback_root=self.services.paths[1])
                apk_path, verified = self.services.get_app_update_manager().download_apk(
                    release,
                    dest_dir,
                    progress_callback=_on_progress,
                    cancel_check=lambda: self._app_update_cancel.is_set() or self._ui_jobs.cancel_event.is_set(),
                )
                ok, install_msg = bg.install_apk_file(str(apk_path))
                sha_note = " (SHA-256 doğrulandı)" if verified else ""

                def _done(dt, success=ok, msg=install_msg, note=sha_note):
                    self._app_update_downloading = False
                    if not self._ui_alive:
                        return
                    prog_bar.val = 100.0 if success else prog_bar.val
                    btn_install.disabled = False
                    btn_install.text = "Tekrar Kur" if success else "İndir ve Kur"
                    status_lbl.text = f"{msg}{note}"
                    status_lbl.color = C_SUCCESS_TEXT if success else C_WARNING
                    self.append_log(f"[Güncelleme]: {msg}{note}")
                    if success:
                        self.update_status(f"Güncelleme hazır: {msg}", transient=True)

                self._ui_jobs.schedule(_done)
            except InterruptedError:
                def _cancelled(dt):
                    self._app_update_downloading = False
                    if not self._ui_alive:
                        return
                    btn_install.disabled = False
                    btn_install.text = "İndir ve Kur"
                    status_lbl.text = "İndirme iptal edildi."
                    status_lbl.color = C_MUTED

                self._ui_jobs.schedule(_cancelled)
            except Exception as exc:
                err_text = str(exc)

                def _err(dt, msg=err_text):
                    self._app_update_downloading = False
                    if not self._ui_alive:
                        return
                    btn_install.disabled = False
                    btn_install.text = "İndir ve Kur"
                    status_lbl.text = f"Hata: {msg}"
                    status_lbl.color = C_DANGER
                    self.append_log(f"[Güncelleme Hatası]: {msg}")

                self._ui_jobs.schedule(_err)

        self._ui_jobs.start(_worker)

    def _apply_startup_app_update_result(self, result):
        if not self._ui_alive:
            return
        if result.update_available and result.release is not None:
            self._set_app_update_status_text(
                f"Yeni sürüm mevcut: v{result.release.version}",
                C_PRIMARY,
            )
            if not result.dismissed:
                self._show_app_update_banner(result.release)
        elif not result.error:
            self._set_app_update_status_text(
                f"Uygulama güncel (v{result.current_version}).",
                C_MUTED,
            )

    def _maybe_check_app_update_on_startup(self):
        if self._app_update_checking:
            return
        from src import __version__
        try:
            mgr = self.services.get_app_update_manager()
            if not mgr.should_check():
                res = mgr.get_cached_result(__version__)
                if self._ui_alive:
                    self._apply_startup_app_update_result(res)
                return
        except Exception:
            pass
        self._app_update_checking = True

        def _worker():
            try:
                mgr = self.services.get_app_update_manager()
                res = mgr.check_for_update(__version__, force=False)

                def _apply(dt, result=res):
                    self._app_update_checking = False
                    self._apply_startup_app_update_result(result)

                self._ui_jobs.schedule(_apply)
            except Exception:
                def _reset(dt):
                    self._app_update_checking = False

                self._ui_jobs.schedule(_reset)

        self._ui_jobs.start(_worker)

    def _on_check_app_update_now(self, instance=None):
        if self._app_update_checking:
            self.update_status("Güncelleme kontrolü sürüyor…", transient=True)
            return
        self._app_update_checking = True
        from src import __version__

        btn = getattr(self.settings_screen, "btn_check_app_update", None)
        if btn is not None:
            btn.disabled = True
            btn.text = "Kontrol Ediliyor…"
        self._set_app_update_status_text("GitHub Releases kontrol ediliyor…", C_MUTED)

        def _worker():
            try:
                mgr = self.services.get_app_update_manager()
                res = mgr.check_for_update(__version__, force=True)

                def _apply(dt, result=res):
                    self._app_update_checking = False
                    if not self._ui_alive:
                        return
                    if btn is not None:
                        btn.disabled = False
                        btn.text = "Güncellemeleri Kontrol Et"
                    if result.error:
                        self._set_app_update_status_text(result.error, C_WARNING)
                        self.update_status(result.error, transient=True)
                        return
                    if result.update_available and result.release is not None:
                        self._set_app_update_status_text(
                            f"Yeni sürüm mevcut: v{result.release.version}",
                            C_PRIMARY,
                        )
                        self._show_app_update_banner(result.release)
                        self._show_app_update_modal(result.release)
                    else:
                        msg = f"Uygulama güncel (v{result.current_version})."
                        self._set_app_update_status_text(msg, C_SUCCESS_TEXT)
                        self.update_status(msg, transient=True)

                self._ui_jobs.schedule(_apply)
            except Exception as exc:
                err_msg = f"Güncelleme kontrolü başarısız: {exc}"

                def _err(dt, msg=err_msg):
                    self._app_update_checking = False
                    if not self._ui_alive:
                        return
                    if btn is not None:
                        btn.disabled = False
                        btn.text = "Güncellemeleri Kontrol Et"
                    self._set_app_update_status_text(msg, C_DANGER)
                    self.update_status(msg, transient=True)

                self._ui_jobs.schedule(_err)

        self._ui_jobs.start(_worker)

    # ---------------- YARDIMCI KONTROLLER, RPM, LOG KOPYALAMA & SIFIRLAMA ----------------

    def _step_rpm(self, delta: int):
        new_rpm = max(2, min(60, self.current_rpm + delta))
        if self.services.save_user_rpm(new_rpm):
            self.current_rpm = new_rpm
            self.rpm_val_label.text = f"{new_rpm} RPM"
            self.append_log(f"[Hız Sınırı]: Dakikalık istek limiti {new_rpm} RPM olarak güncellendi.")
        else:
            self.append_log("[Ayar Hatası]: Hız sınırı kaydedilemedi; tekrar deneyin.")

    def _copy_logs_to_clipboard(self, instance):
        try:
            Clipboard.copy(self.log_label.text)
            self.btn_copy_log.text = "Kopyalandı"
            self.btn_copy_log.btn_color = C_SUCCESS
            self._ui_jobs.schedule(self._reset_copy_btn, 2.0)
        except Exception as e:
            self.append_log(f"[Kopyalama Hatası]: {e}")

    def _reset_copy_btn(self, dt):
        self.btn_copy_log.text = "Kopyala"
        self.btn_copy_log.btn_color = C_SECONDARY

    def _update_start_button_summary(self):
        if getattr(self, "is_running", False):
            return
        if not hasattr(self, "translate_screen") or not hasattr(self.translate_screen, "start_btn"):
            return
        src = "WCT" if self.selected_source == "wct" else "Syosetu"
        arc_val = self.arc_input.text.strip() or "?"
        rng_val = self.range_input.text.strip()
        if rng_val:
            parts = rng_val.split("-", 1)
            if len(parts) == 2 and parts[0].strip() == parts[1].strip():
                rng_val = parts[0].strip()
            self.start_btn.text = f"Çeviriyi Başlat · {src} Arc {arc_val} · Blm {rng_val}"
        else:
            self.start_btn.text = f"Çeviriyi Başlat · {src} Arc {arc_val}"

    def set_source(self, source: str):
        self.selected_source = source
        self.btn_src_wct.btn_color = C_PRIMARY_CONTAINER if source == "wct" else C_SURFACE_CONTAINER
        self.btn_src_syo.btn_color = C_PRIMARY_CONTAINER if source == "syosetu" else C_SURFACE_CONTAINER
        if not getattr(self, "_restoring_ui_prefs", False):
            self._has_saved_selected_source = True
        self._save_ui_pref("ui_selected_source", source)
        self._update_start_button_summary()
        if hasattr(self, 'resume_info_lbl'):
            self.refresh_smart_resume_banner(auto_fill_initial=False)

    def _step_arc(self, delta: int):
        try:
            curr = int(self.arc_input.text.strip() or "1")
        except ValueError:
            curr = 1
        try:
            avail = self.services.get_toc_manager().get_available_arcs(self.selected_source)
            max_arc = max(avail) if avail else 10
        except Exception:
            max_arc = 10
        new_val = max(1, min(max(10, max_arc), curr + delta))
        self._has_saved_translate_arc = True
        self._pending_ui_prefs.pop("ui_translate_arc", None)
        self.arc_input.text = str(new_val)
        self._save_ui_pref("ui_translate_arc", new_val)

    def _mask_api_key(self):
        self.api_key_input.ti.password = True
        self.btn_toggle_pw.text = 'Anahtarı Göster'

    def cancel_ui_animations(self):
        cancel_widget_animations(self)
        if hasattr(self, 'sm') and self.sm is not None:
            for scr in self.sm.screens:
                Animation.cancel_all(scr)
                scr.opacity = 1.0
        if hasattr(self, '_navigation_bar') and hasattr(self._navigation_bar, '_selection'):
            Animation.cancel_all(self._navigation_bar._selection)

    def on_stop(self):
        self.cancel_ui_animations()

    def _toggle_api_visibility(self, instance):
        self.api_key_input.ti.password = not self.api_key_input.ti.password
        self.btn_toggle_pw.text = "Anahtarı Göster" if self.api_key_input.ti.password else "Anahtarı Gizle"

    @staticmethod
    def _mask_key_preview(key: str) -> str:
        clean = str(key or "").strip()
        if len(clean) <= 8:
            return "••••"
        return f"{clean[:4]}…{clean[-4:]}"

    def _update_key_indicator(self, count: int):
        if count > 0:
            self.key_indicator_btn.text = f"API hazır ({count})"
            self.key_indicator_btn.btn_color = C_SUCCESS
        else:
            self.key_indicator_btn.text = "Anahtar ekle"
            self.key_indicator_btn.btn_color = C_DANGER

    def _refresh_api_keys_list(self):
        settings = getattr(self, "settings_screen", None)
        container = getattr(settings, "api_keys_list_box", None) if settings is not None else None
        if container is None:
            return
        container.clear_widgets()
        keys = list(getattr(self, "saved_api_keys", []))
        if not keys:
            container.add_widget(FlowLabel(
                text="Henüz kayıtlı API anahtarı yok.",
                font_size="12sp",
                color=C_MUTED,
            ))
            return
        for idx, key in enumerate(keys):
            usage = self.services.get_api_key_usage_summary(key)
            req_cnt = int(usage.get("requests", 0) or 0)
            tok_cnt = int(usage.get("tokens", 0) or 0)
            usage_txt = (
                f"{req_cnt}/250 istek · {tok_cnt:,} token"
                if (req_cnt > 0 or tok_cnt > 0)
                else "Henüz kaydedilmiş kullanım yok"
            )
            row = CardBox(
                orientation="vertical",
                size_hint_y=None,
                height=dp(76),
                padding=[dp(12), dp(8), dp(8), dp(8)],
                spacing=dp(6),
                bg_color=C_SURFACE_CONTAINER,
                border_color=C_HAIRLINE,
                radius_val=dp(14),
            )
            top_line = BoxLayout(orientation="horizontal", spacing=dp(8))
            text_box = BoxLayout(orientation="vertical", spacing=dp(2))
            lbl = Label(
                text=f"Anahtar #{idx + 1} · {self._mask_key_preview(key)}",
                font_size="12.5sp",
                bold=True,
                color=C_TEXT,
                halign="left",
                valign="middle",
                shorten=True,
                shorten_from="right",
                markup=False,
            )
            lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
            sub_lbl = Label(
                text=usage_txt,
                font_size="10.5sp",
                color=C_MUTED,
                size_hint_y=None,
                height=sp(16),
                halign="left",
                valign="middle",
                shorten=True,
                shorten_from="right",
                markup=False,
            )
            sub_lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
            text_box.add_widget(lbl)
            text_box.add_widget(sub_lbl)
            btn_del = ModernButton(
                text="Sil",
                size_hint=(None, None),
                size=(dp(56), dp(48)),
                pos_hint={"center_y": 0.5},
                font_size="12sp",
                btn_color=C_DANGER,
                radius_val=dp(14),
                visual_inset=dp(6),
            )
            btn_del.bind(on_release=lambda _, i=idx: self._delete_api_key_at(i))
            top_line.add_widget(text_box)
            top_line.add_widget(btn_del)
            row.add_widget(top_line)
            row.add_widget(SmoothProgressBar(max_val=250.0, val=float(min(250, req_cnt)), size_hint_y=None, height=dp(5)))
            container.add_widget(row)

    def _get_saved_api_keys(self) -> List[str]:
        raw = getattr(self, "saved_api_keys", None)
        return list(raw) if isinstance(raw, (list, tuple)) else []

    def _save_api_key_from_ui(self, instance):
        raw_input = self.api_key_input.text.strip()
        new_keys = [k.strip() for k in raw_input.split(",") if k.strip()]
        if not new_keys:
            self.update_status("Hata: Kaydedilecek API anahtarı boş olamaz.")
            return
        raw_saved = getattr(self, "saved_api_keys", None)
        existing = list(raw_saved) if isinstance(raw_saved, (list, tuple)) else []
        merged = list(existing)
        added = 0
        for key in new_keys:
            if key not in merged:
                merged.append(key)
                added += 1
        if added == 0:
            self.api_key_input.text = ""
            self.update_status("Bu API anahtarı zaten listede kayıtlı.")
            return
        joined = ",".join(merged)
        if self.services.save_user_api_key(joined):
            self.saved_api_keys = merged
            self.api_key_input.text = ""
            if hasattr(self, "api_key_input") and hasattr(self.api_key_input, "ti"):
                self._mask_api_key()
            self._update_key_indicator(len(merged))
            self._refresh_api_keys_list()
            self.append_log(f"[Ayar]: {len(merged)} adet API anahtarı güvenli depolamaya kaydedildi.")
            self.update_status(f"API anahtarı eklendi (toplam {len(merged)} anahtar).")
        else:
            self.append_log("[Ayar Hatası]: API anahtarı kaydedilemedi; tekrar deneyin.")
            self.update_status("Hata: API anahtarı kaydedilemedi.")

    def _delete_api_key_at(self, index: int):
        raw = getattr(self, "saved_api_keys", None)
        existing = list(raw) if isinstance(raw, (list, tuple)) else []
        if index < 0 or index >= len(existing):
            return
        remaining = [k for i, k in enumerate(existing) if i != index]
        if remaining:
            ok = self.services.save_user_api_key(",".join(remaining))
        else:
            ok = self.services.clear_user_api_keys()
        if ok:
            self.saved_api_keys = remaining
            self._update_key_indicator(len(remaining))
            self._refresh_api_keys_list()
            self.append_log(f"[Ayar]: API anahtarı silindi (kalan: {len(remaining)}).")
            self.update_status(
                f"API anahtarı silindi (kalan: {len(remaining)})."
                if remaining
                else "Tüm API anahtarları silindi."
            )
        else:
            self.update_status("Hata: API anahtarı silinemedi.")

    def _reenable_api_from_ui(self, instance):
        if self.is_running or getattr(self, "_toc_busy", False):
            self.update_status("API engellerini yeniden denemeden önce çalışan işi durdurun.")
            return
        try:
            cfg = self.services.get_config(reload=True)
            candidates = [(entry.key, model) for entry in cfg.api_keys for model in entry.models]
            if not candidates:
                self.update_status("Hata: Önce API anahtarını kaydedin.")
                return
            changed = APIBudget(self.services.get_platform_paths()[1]).reenable(candidates)
            self.update_status(f"{changed} kayıtlı API engeli açıldı; sonraki iş yeniden deneyecek.")
        except Exception:
            self.update_status("Hata: API engelleri açılamadı; bütçe kaydı korundu.")

    def _clear_logs(self, instance):
        self.log_label.text = "[Sistem] Log ekranı temizlendi.\n"
        self.mini_log_label.text = "> Log ekranı temizlendi.\n"

    def _prefill_api_key(self):
        try:
            cfg = self.services.get_config(reload=True)
            if cfg.models:
                self.user_models = list(cfg.models)
            if self.user_models and hasattr(self, "translate_screen") and hasattr(self.translate_screen, "active_model_badge"):
                self.active_model_badge.text = self.user_models[0]
            if cfg.rate_limit and cfg.rate_limit.rpm:
                self.current_rpm = int(cfg.rate_limit.rpm)
                self.rpm_val_label.text = f"{self.current_rpm} RPM"
            if cfg.api_keys:
                loaded_keys = [entry.key.strip() for entry in cfg.api_keys if entry.key and entry.key.strip()]
                self.saved_api_keys = loaded_keys
                self.api_key_input.text = ""
                self._update_key_indicator(len(loaded_keys))
                self._refresh_api_keys_list()
                if loaded_keys:
                    self.append_log(f"[Ayar]: {len(loaded_keys)} kayıtlı API anahtarı yüklendi.")
            else:
                self.saved_api_keys = []
                self.api_key_input.text = ""
                self._update_key_indicator(0)
                self._refresh_api_keys_list()
                self.append_log("[Uyarı]: Henüz API anahtarı girilmemiş. 'Ayarlar' sekmesinden ekleyin.")

            if not getattr(self, "_has_saved_selected_source", False) and cfg.source and cfg.source.default_source in ("wct", "syosetu"):
                prev_restoring = self._restoring_ui_prefs
                self._restoring_ui_prefs = True
                try:
                    self.set_source(cfg.source.default_source)
                finally:
                    self._restoring_ui_prefs = prev_restoring
            if hasattr(cfg, "output") and hasattr(cfg.output, "epub_dir"):
                if platform == "android":
                    self.append_log("[Kayıt Konumu]: İndirilenler (Downloads/EMT_Translator)")
                else:
                    self.append_log(f"[Kayıt Konumu]: {cfg.output.epub_dir}")
        except Exception as e:
            self.append_log(f"[Ayar Yükleme Uyarısı]: {e}")

    def _report_recovery_candidates(self):
        try:
            cfg = self.services.get_config()
            summaries = [
                summary
                for summary in self.services.checkpoint_manager(cfg.output.checkpoint_dir).list_summaries()
                if summary.status in {"interrupted", "in_progress", "pending"}
            ]
            if not summaries:
                return
            chapter_ids = ", ".join(summary.chapter_id for summary in summaries[:5])
            suffix = "..." if len(summaries) > 5 else ""
            self.append_log(
                f"[Kurtarma]: {len(summaries)} yarım kalan bölüm bulundu ({chapter_ids}{suffix}). "
                "Kütüphane sekmesinden devam edebilirsiniz."
            )
        except Exception:
            self.services.get_logger().exception("Checkpoint recovery adayları gösterilemedi")

    def append_log(self, text: str):
        if not self._ui_alive:
            return
        clean_msg = _sanitize_ui_text(str(text), use_markup=False)
        if not clean_msg.strip():
            return

        with self._log_lock:
            self._pending_logs.append(clean_msg)
            if self._log_flush_scheduled:
                return
            self._log_flush_scheduled = True

        def _update(dt):
            if not self._ui_alive:
                return
            with self._log_lock:
                pending = list(self._pending_logs)
                self._pending_logs.clear()
                self._log_flush_scheduled = False

            # 1. Ayarlar Sekmesi: Tüm detaylı teknik logları tutar
            current_lines = self.log_label.text.splitlines()
            current_lines.extend(pending)
            if len(current_lines) > 220:
                current_lines = current_lines[-220:]
            self.log_label.text = "\n".join(current_lines) + "\n"
            self.log_scroll.scroll_y = 0

            # 2. Çeviri Sekmesi: Yalnızca filtrelenmiş, kısa ve sade özet satırlarını tutar
            mini_lines = self.mini_log_label.text.splitlines()
            added_simple = False
            for p_line in pending:
                simple = _format_simple_log(p_line)
                if simple:
                    # Ardışık birebir aynı mesaj tekrarını önle
                    if not mini_lines or mini_lines[-1] != simple:
                        mini_lines.append(simple)
                        added_simple = True

            if added_simple:
                if len(mini_lines) > 15:
                    mini_lines = mini_lines[-15:]
                self.mini_log_label.text = "\n".join(mini_lines) + "\n"
                self.mini_log_scroll.scroll_y = 0

        self._ui_jobs.schedule(_update)

    def _hide_global_status(self, dt=None):
        bar = getattr(self, "_global_status_bar", None)
        if bar is not None:
            bar.height = 0
            bar.opacity = 0
            if bar.parent is self:
                self.remove_widget(bar)

    def update_status(self, text: str, *, cancel_event=None, transient: bool = False):
        clean_text = _sanitize_ui_text(text)

        def _update(dt):
            if not self._ui_alive:
                return
            low = clean_text.lower()
            if "hata" in low or "başarısız" in low or "tükendi" in low:
                badge_txt, badge_col, banner_color = "UYARI / HATA", C_DANGER, C_DANGER_TEXT
            elif "kota" in low or "yoğunluk" in low or "bekle" in low or "durdur" in low or "emin misiniz" in low:
                badge_txt, badge_col, banner_color = "BEKLEMEDE", C_WARNING, C_WARNING_TEXT
            elif "tamamlandı" in low or "kaydedildi" in low or "aktarıldı" in low or "bitti" in low:
                badge_txt, badge_col, banner_color = "TAMAMLANDI", C_SUCCESS, C_SUCCESS_TEXT
            elif "çevriliyor" in low or "indiriliyor" in low or "yükleniyor" in low or "başlatıldı" in low:
                badge_txt, badge_col, banner_color = "ÇALIŞIYOR", C_PRIMARY, C_TEXT
            else:
                badge_txt, badge_col, banner_color = "HAZIR", C_SECONDARY, C_TEXT

            if not transient or self.sm.current == 'translate':
                self.status_label.text = _sanitize_ui_text(clean_text, use_markup=True)
                self.status_badge.text = badge_txt
                self.status_badge.badge_color = badge_col

            bar = getattr(self, "_global_status_bar", None)
            if bar is not None and (transient or self.sm.current != 'translate') and clean_text.strip():
                self._global_status_label.text = clean_text
                self._global_status_label.color = banner_color
                bar.height = dp(38)
                bar.opacity = 1
                if bar.parent is None and self.sm in self.children:
                    sm_idx = self.children.index(self.sm)
                    self.add_widget(bar, index=sm_idx + 1)
                self._ui_jobs.unschedule(self._hide_global_status)
                self._ui_jobs.schedule(self._hide_global_status, 4.0)

        self._ui_jobs.schedule_latest('status', _update, cancel_event=cancel_event)

    def update_range_progress(self, completed: int, total: int, info: str, *, cancel_event=None):
        clean_info = _sanitize_ui_text(info)

        def _update(dt):
            if not self._ui_alive:
                return
            self._current_range_info = f"[{completed + 1 if completed < total else completed}/{total} Blm]"
            self.progress_detail_label.text = f"{self._current_range_info} | {clean_info}"

        self._ui_jobs.schedule(_update, cancel_event=cancel_event)

    def update_chapter_progress(self, current: int, total: int, info: str, *, cancel_event=None):
        # Model adını dar ekranda taşmaması için kısalt (gemini-3.5-flash-lite -> 3.5-flash-lite)
        compact_info = _sanitize_ui_text(info).replace("gemini-", "")

        def _update(dt):
            if not self._ui_alive:
                return
            if total > 0:
                percent = int((current / total) * 100)
                self.progress_bar.max_val = total
                self.progress_bar.val = current
                if hasattr(self, "translate_screen") and hasattr(self.translate_screen, "progress_pct_label"):
                    self.progress_pct_label.text = f"%{percent}"
                if hasattr(self, "translate_screen") and hasattr(self.translate_screen, "active_model_badge"):
                    raw_info = _sanitize_ui_text(info).strip()
                    if "gemini-" in raw_info:
                        for part in raw_info.replace("(", " ").replace(")", " ").replace(",", " ").split():
                            if "gemini-" in part:
                                self.active_model_badge.text = part
                                break
                prefix = f"{self._current_range_info} " if self._current_range_info else ""
                self.progress_detail_label.text = f"{prefix}%{percent} ({compact_info})"

        self._ui_jobs.schedule_latest('chapter-progress', _update, cancel_event=cancel_event)

    def clear_selected_checkpoints(self, instance):
        if self.is_running:
            self.update_status("Hata: Çeviri çalışırken sıfırlama yapılamaz.")
            return
        try:
            arc_num = int(self.arc_input.text.strip())
            start_ch, end_ch = parse_range(self.range_input.text.strip())
            cfg = self.services.get_config()
            cp_mgr = self.services.checkpoint_manager(cfg.output.checkpoint_dir)
            deleted = 0
            from src.chapter_identity import chapter_in_range
            for st in cp_mgr.list_summaries():
                if st.arc_number == arc_num and st.chapter_key and st.source_type == self.selected_source:
                    if chapter_in_range(st.chapter_key, start_ch, end_ch):
                        if cp_mgr.delete(st.chapter_id):
                            deleted += 1
            self.progress_bar.val = 0
            self.progress_detail_label.text = "Henüz paragraf ilerlemesi yok."
            self.update_status(f"Sıfırlandı: Arc {arc_num} Bölüm {start_ch}-{end_ch} ({deleted} kayıt)")
            self.append_log(
                f"[Temizlik]: Arc {arc_num} Bölüm {start_ch}-{end_ch} için {deleted} kayıt silindi."
            )
            self.refresh_library_list()
        except Exception as e:
            self.update_status(f"Hata: Sıfırlama başarısız ({e})")

    def clear_all_checkpoints(self, instance):
        if self.is_running:
            self.update_status("Hata: Çeviri çalışırken sıfırlama yapılamaz.")
            return

        now = time.monotonic()
        if now > self._confirm_all_reset_until:
            self._confirm_all_reset_until = now + 4.0
            self.reset_all_btn.text = "Emin misiniz? (Tekrar Bas)"
            self.btn_lib_clear_all.text = "Emin misiniz?"
            self.update_status("Tüm önbelleği silmek için 4 sn içinde tekrar basın.")
            self.lib_summary_label.text = "Silmeyi onaylamak için tekrar 'Emin misiniz?' tuşuna basın."
            self._ui_jobs.schedule(self._reset_confirm_button_label, 4.1)
            return

        self._confirm_all_reset_until = 0.0
        self.reset_all_btn.text = "Tüm Bölümleri Sıfırla"
        self.btn_lib_clear_all.text = "Tümünü Sil"
        try:
            cfg = self.services.get_config()
            cp_mgr = self.services.checkpoint_manager(cfg.output.checkpoint_dir)
            deleted_count = cp_mgr.delete_all()
            self.progress_bar.val = 0
            self.progress_detail_label.text = "Henüz paragraf ilerlemesi yok."
            self.update_status(f"Tüm önbellek temizlendi ({deleted_count} bölüm silindi).")
            self.append_log(
                f"[Temizlik]: Tüm bölümlere ait toplam {deleted_count} kayıt sıfırlandı."
            )
            self.refresh_library_list()
        except Exception as e:
            self.update_status(f"Hata: Tümünü sıfırlama başarısız ({e})")

    def _reset_confirm_button_label(self, dt):
        if time.monotonic() >= self._confirm_all_reset_until:
            self.reset_all_btn.text = "Tüm Bölümleri Sıfırla"
            self.btn_lib_clear_all.text = "Tümünü Sil"
            if self.sm.current == "library":
                self.refresh_library_list()

    # ---------------- ÇEVİRİ İŞ PARÇACIĞI YÖNETİMİ ----------------

    def start_translation(self, instance):
        if self.is_running:
            self.stop_translation()
            return

        arc_text = self.arc_input.text.strip()
        range_text = self.range_input.text.strip()
        user_key = self.api_key_input.text.strip()
        selected_source = self.selected_source

        if not arc_text or not range_text:
            self.update_status("Hata: Arc ve Bölüm aralığı boş bırakılamaz.")
            return

        try:
            arc_num = int(arc_text)
            if arc_num <= 0:
                raise ValueError
            start_ch, end_ch = parse_range(range_text)
        except ValueError:
            self.update_status("Hata: Geçersiz aralık formatı (Örn: 1-5 veya 3).")
            return

        worker_user_key = ""
        if user_key:
            raw = getattr(self, "saved_api_keys", None)
            existing = list(raw) if isinstance(raw, (list, tuple)) else []
            merged = list(existing)
            for k in (part.strip() for part in user_key.split(",") if part.strip()):
                if k not in merged:
                    merged.append(k)
            if self.services.save_user_api_key(",".join(merged)):
                self.saved_api_keys = merged
                self.api_key_input.text = ""
                self.key_indicator_btn.text = f"API hazır ({len(merged)})"
                self.key_indicator_btn.btn_color = C_SUCCESS
                if hasattr(self, "_refresh_api_keys_list") and callable(self._refresh_api_keys_list):
                    self._refresh_api_keys_list()
                worker_user_key = ",".join(merged)
            else:
                self.update_status("Hata: API anahtarı kaydedilemedi; çeviri başlatılmadı.")
                return
        else:
            cfg = self.services.get_config()
            if not cfg.api_keys:
                self.update_status("Hata: Önce 'Ayarlar' sekmesinden API anahtarı girin!")
                self.switch_tab("settings")
                return

        if not self.services.translation_lock.acquire(blocking=False):
            self.update_status("Hata: Başka bir çeviri işi hâlâ çalışıyor.")
            return

        self.is_running = True
        self._cancel_event.clear()
        self._current_range_info = ""
        self.start_btn.disabled = False
        self.reset_cp_btn.disabled = True
        self.reset_all_btn.disabled = True
        self.btn_lib_clear_all.disabled = True
        self.start_btn.text = "Çeviriyi Durdur"
        self.start_btn.btn_color = C_DANGER
        self.progress_bar.val = 0
        if hasattr(self, "translate_screen") and hasattr(self.translate_screen, "progress_pct_label"):
            self.progress_pct_label.text = "%0"
        if hasattr(self, "tab_btn_settings") and hasattr(self.tab_btn_settings, "show_dot"):
            self.tab_btn_settings.show_dot = True

        active_models = list(self.user_models) if self.user_models else list(DEFAULT_GEMINI_MODELS)
        if active_models and hasattr(self, "translate_screen") and hasattr(self.translate_screen, "active_model_badge"):
            self.active_model_badge.text = active_models[0]

        guard = TranslationForegroundGuard(self._cancel_event, enabled=platform == 'android')
        worker_started = False
        try:
            guard.start()
            self._worker = threading.Thread(
                target=self._run_pipeline_worker,
                args=(worker_user_key, active_models, selected_source, arc_num, start_ch, end_ch, guard),
                daemon=True,
            )
            self._worker.start()
            worker_started = True
            self._ui_jobs.schedule(self.translate_screen.show_progress)
        except Exception:
            if not worker_started:
                try:
                    guard.close()
                finally:
                    self.services.translation_lock.release()
                self._worker = None
                self.is_running = False
                if hasattr(self, "tab_btn_settings") and hasattr(self.tab_btn_settings, "show_dot"):
                    self.tab_btn_settings.show_dot = False
                self.reset_cp_btn.disabled = False
                self.reset_all_btn.disabled = False
                self.btn_lib_clear_all.disabled = False
                self.start_btn.btn_color = C_PRIMARY
                self._update_start_button_summary()
                self.update_status('Hata: Çeviri işçisi veya arka plan servisi başlatılamadı.')

    def stop_translation(self, instance=None):
        if self.is_running:
            self._cancel_event.set()
            self.update_status("Durdurma istendi; mevcut ağ isteği tamamlanıyor...")
            self.start_btn.disabled = True

    def _run_pipeline_worker(self, user_key, active_models, source, arc_num, start_ch, end_ch, guard=None):
        self._translation_controller.run(user_key, active_models, source, arc_num, start_ch, end_ch, guard)

    def _on_translation_finished(self, dt):
        if not self._ui_alive:
            return
        self.is_running = False
        if hasattr(self, "tab_btn_settings") and hasattr(self.tab_btn_settings, "show_dot"):
            self.tab_btn_settings.show_dot = False
        self._worker = None
        self.start_btn.disabled = False
        self.reset_cp_btn.disabled = False
        self.reset_all_btn.disabled = False
        self.btn_lib_clear_all.disabled = False
        self.start_btn.btn_color = C_PRIMARY
        self._update_start_button_summary()
        self.refresh_library_list()
        self.refresh_glossary_list()
        self.refresh_smart_resume_banner(auto_fill_initial=True)

    def request_stop(self):
        if self.is_running:
            self._cancel_event.set()
            self.update_status("Uygulama kapanıyor; çeviri kontrollü olarak durduruluyor...")
            return True
        return False


class EMTTranslatorApp(App):
    """Kivy Uygulama Ana Sınıfı."""

    def __init__(self, *, services=None, **kwargs):
        super().__init__(**kwargs)
        self.services = services

    def build(self):
        self.title = "EMT Translator"
        _init_cjk_font_safe()
        return EMTAppLayout(services=self.services)

    def on_start(self):
        try:
            Window.clearcolor = C_BG
        except Exception:
            pass
        try:
            Window.bind(on_keyboard=self._on_keyboard)
            self._keyboard_back_bound = True
        except Exception:
            self._keyboard_back_bound = False
        self._ime_monitor = None
        self._ime_poll_ev = None
        self._ime_idle_since = None
        if platform == "android":
            self._ime_monitor = configure_android_keyboard(self.root.append_log)
            # SDL2 updates its size property before the surface/layout resize.
            Window.bind(on_resize=self._on_window_size)
            self._keyboard_resize_bound = True
            self._request_android_permissions()

    def _on_input_focus_changed(self, focused: bool):
        monitor = getattr(self, '_ime_monitor', None)
        if monitor is None or getattr(monitor, 'uses_insets', False) is not True:
            return
        if not self.root or not self.root._ui_alive:
            return
        if focused:
            self._ime_idle_since = None
            self._start_ime_polling()
        else:
            self._ime_idle_since = time.monotonic()
            if self._ime_poll_ev is not None or self.root._ime_height > 0:
                self._start_ime_polling()

    def _start_ime_polling(self):
        monitor = getattr(self, '_ime_monitor', None)
        if monitor is None or getattr(monitor, 'uses_insets', False) is not True:
            return
        monitor.request_refresh()
        if self._ime_poll_ev is None:
            self._ime_poll_ev = Clock.schedule_interval(self._poll_android_ime, 0.06)

    def _stop_ime_polling(self):
        ev = getattr(self, '_ime_poll_ev', None)
        if ev is not None:
            try:
                ev.cancel()
            except Exception:
                pass
            self._ime_poll_ev = None
        self._ime_idle_since = None

    def _poll_android_ime(self, dt):
        root = self.root
        monitor = getattr(self, '_ime_monitor', None)
        if not root or not root._ui_alive or monitor is None or getattr(monitor, 'uses_insets', False) is not True:
            self._ime_poll_ev = None
            return False
        height_px = monitor.ime_height
        if root.set_ime_height(height_px):
            self._on_window_size()
        has_focus = any(
            isinstance(widget, TextInput) and widget.focus
            for widget in root.sm.current_screen.walk()
        )
        if has_focus:
            self._ime_idle_since = None
            monitor.request_refresh()
            return True
        if self._ime_idle_since is None:
            self._ime_idle_since = time.monotonic()
        idle_elapsed = time.monotonic() - self._ime_idle_since
        if (root._ime_height <= 0 and idle_elapsed >= 0.6) or idle_elapsed >= 3.0:
            if root._ime_height > 0 and idle_elapsed >= 3.0:
                root.set_ime_height(0)
            self._ime_poll_ev = None
            return False
        monitor.request_refresh()
        return True

    def _on_keyboard(self, window, key, *args):
        if key != 27 or not self.root or not self.root._ui_alive:
            return False
        if getattr(self.root, "_reader_modal", None) is not None and self.root._reader_modal.is_open:
            self.root._reader_modal.dismiss()
            return True
        if getattr(self.root, "_app_update_popup", None) is not None:
            self.root._dismiss_app_update_popup()
            return True
        if getattr(self.root, "_battery_popup", None) is not None:
            self.root._dismiss_battery_popup()
            return True
        if getattr(self.root.toc_screen, "_popup", None) is not None:
            self.root.toc_screen.dismiss_actions()
            return True
        if getattr(self.root.gallery_screen, "_popup", None) is not None:
            self.root.gallery_screen.dismiss_actions()
            return True
        if getattr(self.root.models_screen, "_popup", None) is not None:
            self.root.models_screen.dismiss_actions()
            return True
        if getattr(self.root.settings_screen, "_popup", None) is not None:
            self.root.settings_screen.dismiss_actions()
            return True
        if getattr(self.root.library_screen, "_popup", None) is not None:
            self.root.library_screen.dismiss_actions()
            return True
        if self.root.sm.current == "settings":
            self.root.switch_tab(getattr(self.root, "_last_main_tab", "translate"))
            return True
        if self.root.sm.current != "translate":
            self.root.switch_tab("translate")
            return True
        if self.root.is_running:
            self.root.update_status("Çeviri sürüyor; durdurmak için Durdur düğmesini kullanın.")
            return True
        return False

    def _on_window_size(self, *args):
        if self.root and self.root._ui_alive:
            self.root._ui_jobs.schedule_latest('keyboard-focus', self._scroll_focused_input)

    def _scroll_focused_input(self, dt):
        root = self.root
        if not root or not root._ui_alive:
            return
        target = next((widget for widget in root.sm.current_screen.walk()
                       if isinstance(widget, TextInput) and widget.focus), None)
        ancestors = []
        parent = target.parent if target else None
        while parent is not None:
            ancestors.append(parent)
            if parent is root or parent.parent is parent:
                break
            parent = parent.parent
        for ancestor in ancestors:
            trigger = getattr(ancestor, '_trigger_layout', None)
            if trigger is not None and trigger.is_triggered:
                self._on_window_size()
                return
        for parent in ancestors:
            if isinstance(parent, ScrollView):
                # Wait through the resize/layout cascade using owned callbacks;
                # ScrollView.scroll_to otherwise schedules an unowned retry.
                trigger = getattr(getattr(parent, '_viewport', None), '_trigger_layout', None)
                if trigger is not None and trigger.is_triggered:
                    self._on_window_size()
                    return
                padding = min(8, max(0, (parent.height - target.height) / 2))
                parent.scroll_to(target, padding=padding, animate=False)
                return

    def _request_android_permissions(self):
        request_android_permissions(self.root.append_log)

    def on_pause(self):
        self._stop_ime_polling()
        if self.root:
            if getattr(self.root, "_reader_modal", None) is not None:
                self.root._reader_modal.save_current_position()
            self.root._flush_pending_ui_prefs()
            self.root._mask_api_key()
        if self.root and self.root.is_running:
            self.root.append_log(
                "[Arka Plan]: Uygulama arka plana alındı; çeviri bildirim ile sürüyor."
            )
        return True

    def on_resume(self):
        if self.root:
            self.root.refresh_library_list()
            self.root.refresh_battery_permission_ui()
            monitor = getattr(self, '_ime_monitor', None)
            if monitor is not None and getattr(monitor, 'uses_insets', False) is True:
                self._ime_idle_since = time.monotonic()
                self._start_ime_polling()

    def on_stop(self):
        self._stop_ime_polling()
        if getattr(self, '_keyboard_back_bound', False):
            Window.unbind(on_keyboard=self._on_keyboard)
            self._keyboard_back_bound = False
        if getattr(self, '_keyboard_resize_bound', False):
            Window.unbind(on_resize=self._on_window_size)
            self._keyboard_resize_bound = False
        if self.root:
            self.root._flush_pending_ui_prefs()
            self.root._ui_alive = False
            self.root._gallery_cancel.set()
            self.root._app_update_cancel.set()
            self.root._glossary_sync_cancel.set()
            self.root._dismiss_app_update_popup()
            self.root._dismiss_battery_popup()
            self.root.library_screen.dismiss_actions()
            self.root.toc_screen.dismiss_actions()
            self.root.gallery_screen.dismiss_actions()
            self.root.models_screen.dismiss_actions()
            try:
                from src.ui.widgets import clear_gallery_texture_cache
                clear_gallery_texture_cache()
            except Exception:
                pass
            self.root.settings_screen.dismiss_actions()
            if getattr(self.root, "_reader_modal", None) is not None:
                self.root._reader_modal.dismiss()
            self.root._mask_api_key()
            self.root.cancel_ui_animations()
            self.root.request_stop()
            self.root._ui_jobs.close(timeout=0)
            with self.root._log_lock:
                self.root._pending_logs.clear()
            self.root.services.unregister_ui_callback(self.root.append_log)
            worker = self.root._worker
            if worker and worker.is_alive():
                worker.join(timeout=2.0)
            self.root._ui_jobs.close(timeout=0.5)
            self.root.services.get_background_manager().release_locks()
            if self.root._owns_services:
                self.root.services.close()


if __name__ == "__main__":
    EMTTranslatorApp().run()

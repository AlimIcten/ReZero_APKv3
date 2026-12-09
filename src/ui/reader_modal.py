"""Lightweight virtualized dark-theme chapter reader modal backed by saved checkpoints.

Uses a Kivy ``RecycleView`` so only the ~6-10 paragraphs visible on screen are
allocated and textured at any time. Opening a long chapter, scrolling rapidly,
changing font size (``A-`` / ``A+``), and restoring the user's last reading
position all happen without rendering off-screen blocks.
"""

import math
from typing import Callable, Dict, List, Optional, Tuple

from kivy.clock import Clock
from kivy.core.window import Window
from kivy.uix.recycleboxlayout import RecycleBoxLayout
from kivy.uix.recycleview import RecycleView
from kivy.uix.recycleview.views import RecycleDataViewBehavior

from ..translator import is_separator_paragraph
from . import theme as _theme
from .widgets import (
    BoxLayout,
    CardBox,
    CrystalMark,
    FloatLayout,
    FlowLabel,
    Label,
    ModalView,
    ModernButton,
    SmoothProgressBar,
    Widget,
    dp,
    sp,
    style_scrollview,
    cancel_widget_animations,
    C_BG_DEEP,
    C_CARD,
    C_HAIRLINE,
    C_MUTED,
    C_PRIMARY,
    C_PRIMARY_CONTAINER,
    C_SURFACE_CONTAINER,
    C_SUCCESS,
    C_TEXT,
    C_TRANSPARENT,
)

_MAX_BLOCK_CHARS = 360
_MAX_BLOCK_PARAGRAPHS = 2
_LINE_HEIGHT = 1.48
_ROW_SPACING_DP = 12
_BODY_PAD_X_DP = 20
_POSITION_SAVE_DELAY_S = 0.6


def _chunk_reader_blocks(paragraphs) -> List[Tuple[str, str]]:
    """Group paragraphs into small GPU-friendly text blocks while isolating scene breaks."""
    blocks: List[Tuple[str, str]] = []
    buf: List[str] = []
    buf_chars = 0

    def flush():
        nonlocal buf, buf_chars
        if buf:
            blocks.append(("text", "\n\n".join(buf)))
            buf = []
            buf_chars = 0

    for raw in (paragraphs or []):
        clean = str(raw or "").strip()
        if not clean or clean == "[MERGED]":
            continue
        if is_separator_paragraph(clean):
            flush()
            blocks.append(("sep", clean))
            continue
        if buf and (len(buf) >= _MAX_BLOCK_PARAGRAPHS or buf_chars + len(clean) > _MAX_BLOCK_CHARS):
            flush()
        buf.append(clean)
        buf_chars += len(clean) + 2
    flush()
    if not blocks:
        blocks.append(("text", "Bu bölümde gösterilecek çevrilmiş paragraf bulunamadı."))
    return blocks


def _estimate_wrapped_lines(text: str, chars_per_line: float) -> int:
    """Fast word-boundary line count estimate without allocating GPU textures."""
    limit = max(8, int(chars_per_line))
    total_lines = 0
    for para in str(text or "").split("\n"):
        if not para:
            total_lines += 1
            continue
        cur = 0
        lines = 1
        for word in para.split(" "):
            wlen = len(word)
            if cur == 0:
                if wlen > limit:
                    extra = (wlen - 1) // limit
                    lines += extra
                    cur = wlen - extra * limit
                else:
                    cur = wlen
            elif cur + 1 + wlen <= limit:
                cur += 1 + wlen
            else:
                lines += 1
                if wlen > limit:
                    extra = (wlen - 1) // limit
                    lines += extra
                    cur = wlen - extra * limit
                else:
                    cur = wlen
        total_lines += lines
    return max(1, total_lines)


def _estimate_block_height(kind: str, text: str, content_width: float, font_size_sp: int) -> float:
    """Fast zero-texture analytical height estimate for RecycleView rows."""
    width = max(float(dp(180)), float(content_width))
    if kind == "header":
        title_px = float(sp(19))
        chars_per_line = max(10.0, width / max(1.0, title_px * 0.60))
        lines = _estimate_wrapped_lines(text, chars_per_line)
        return max(float(dp(48)), float(sp(18) + dp(8) + lines * title_px * 1.32 + dp(26)))

    font_px = float(sp(max(12, min(24, int(font_size_sp)))))
    line_px = font_px * (_LINE_HEIGHT + 0.08)
    if kind == "sep":
        return max(float(dp(28)), line_px + float(dp(12)))

    chars_per_line = max(10.0, width / max(1.0, font_px * 0.56))
    total_lines = _estimate_wrapped_lines(text, chars_per_line)
    return max(float(dp(28)), total_lines * line_px + float(dp(12)))


class ReaderBlockRow(RecycleDataViewBehavior, BoxLayout):
    """Virtualized row rendering either the chapter title header or a body/separator block."""

    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", size_hint_y=None, spacing=dp(6), **kwargs)
        self._row_index = -1
        self._kind = "text"
        self._on_measured: Optional[Callable[[int, float], None]] = None
        self._last_reported_h = 0.0
        self._applying = False

        self._sub_lbl = Label(
            text="",
            font_size="11sp",
            bold=True,
            color=C_PRIMARY,
            size_hint_y=None,
            height=0,
            opacity=0,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            markup=False,
        )
        self._sub_lbl.bind(size=lambda w, v: setattr(w, "text_size", v))

        self._body_lbl = FlowLabel(
            text="",
            font_size="15sp",
            color=C_TEXT,
        )
        self._body_lbl.line_height = _LINE_HEIGHT
        self._body_lbl.bind(texture_size=self._on_texture_size)

        self._sep_line = CardBox(
            bg_color=C_HAIRLINE,
            border_color=C_TRANSPARENT,
            radius_val=0,
            size_hint_y=None,
            height=0,
            opacity=0,
        )

        self.add_widget(self._sub_lbl)
        self.add_widget(self._body_lbl)
        self.add_widget(self._sep_line)

    def _compute_real_height(self) -> float:
        th = float(self._body_lbl.texture_size[1] or 0.0)
        if th <= 0.0:
            return 0.0
        body_h = th + float(dp(6))
        pad_y = float(self.padding[1]) + float(self.padding[3]) if len(self.padding) >= 4 else 0.0
        if self._kind == "header":
            return max(
                float(dp(48)),
                float(self._sub_lbl.height)
                + body_h
                + float(self._sep_line.height)
                + float(self.spacing) * 2.0
                + pad_y
                + float(dp(4)),
            )
        return max(float(dp(28)), body_h + pad_y + float(dp(2)))

    def measure_now(self) -> float:
        """Synchronously render texture for this visible row and return its exact height."""
        if self._body_lbl.text:
            self._body_lbl.texture_update()
            self._body_lbl._fit()
        real_h = self._compute_real_height()
        if real_h > 0.0:
            self.height = real_h
            self._last_reported_h = real_h
        return real_h

    def refresh_view_attrs(self, rv, index, data):
        self._applying = True
        try:
            self._row_index = int(index)
            self._kind = str(data.get("kind") or "text")
            self._on_measured = data.get("on_measured")
            target_w = max(float(dp(180)), float(data.get("content_width") or dp(280)))
            self._last_reported_h = float(data.get("height") or dp(32))

            if self._kind == "header":
                self._sub_lbl.text = str(data.get("subtitle") or "")
                self._sub_lbl.color = data.get("accent_color") or _theme.C_ACCENT
                self._sub_lbl.height = sp(18)
                self._sub_lbl.opacity = 1.0
                self._sep_line.bg_color = list(data.get("accent_color") or _theme.C_ACCENT)
                self._sep_line.height = dp(2)
                self._sep_line.opacity = 0.85
                self.spacing = dp(6)
                self.padding = [0, dp(4), 0, dp(8)]

                self._body_lbl.bold = True
                self._body_lbl.font_size = "19sp"
                self._body_lbl.color = data.get("text_color") or _theme.C_TEXT
                self._body_lbl.halign = "left"
                self._body_lbl.line_height = 1.25
                self._body_lbl.width = target_w
                self._body_lbl.text_size = (target_w, None)
                self._body_lbl.text = str(data.get("text") or "")
            else:
                self._sub_lbl.text = ""
                self._sub_lbl.height = 0
                self._sub_lbl.opacity = 0.0
                self._sep_line.height = 0
                self._sep_line.opacity = 0.0
                self.spacing = 0
                self.padding = [0, dp(2), 0, dp(2)]

                fs = f"{int(data.get('font_size') or 15)}sp"
                self._body_lbl.bold = False
                self._body_lbl.font_size = fs
                self._body_lbl.color = (
                    (data.get("muted_color") or _theme.C_MUTED)
                    if self._kind == "sep"
                    else (data.get("text_color") or _theme.C_TEXT)
                )
                self._body_lbl.halign = "center" if self._kind == "sep" else "left"
                self._body_lbl.line_height = _LINE_HEIGHT
                self._body_lbl.width = target_w
                self._body_lbl.text_size = (target_w, None)
                self._body_lbl.text = str(data.get("text") or "")
            result = super().refresh_view_attrs(rv, index, data)
        finally:
            self._applying = False

        if self._body_lbl.text:
            self._body_lbl.texture_update()
            self._body_lbl._fit()
        real_h = self._compute_real_height()
        if real_h > 0.0:
            self.height = real_h
            if abs(real_h - self._last_reported_h) >= 1.5 and callable(self._on_measured):
                self._last_reported_h = real_h
                self._on_measured(self._row_index, real_h)
        return result

    def _on_texture_size(self, widget, tex_size):
        if self._applying or self._row_index < 0:
            return
        real_h = self._compute_real_height()
        if real_h <= 0.0:
            return
        if abs(self.height - real_h) >= 1.0:
            self.height = real_h
        if abs(real_h - self._last_reported_h) >= 1.5 and callable(self._on_measured):
            self._last_reported_h = real_h
            self._on_measured(self._row_index, real_h)


class ChapterReaderModal:
    """Virtualized in-app dark-mode reader with instant font sizing and reading-position memory."""

    def __init__(
        self,
        *,
        on_open_external=None,
        on_toggle_read=None,
        on_next_chapter=None,
        on_font_size_changed=None,
        on_save_position=None,
        on_cycle_theme=None,
        initial_font_size: int = 15,
        initial_theme=None,
    ):
        self._popup = None
        self._font_size = max(12, min(24, int(initial_font_size)))
        self._theme_pal = dict(initial_theme) if initial_theme else dict(_theme.get_active_theme())
        self._state = None
        self._is_read = False
        self._is_loading = False
        self._on_open_external = on_open_external
        self._on_toggle_read = on_toggle_read
        self._on_next_chapter = on_next_chapter
        self._on_font_size_changed = on_font_size_changed
        self._on_save_position = on_save_position
        self._on_cycle_theme = on_cycle_theme

        self._root_card = None
        self._header_card = None
        self._footer_wrap = None
        self._footer_dock = None
        self._btn_close = None
        self._font_pill = None
        self._font_sep = None
        self._btn_dec = None
        self._btn_inc = None
        self._btn_theme = None
        self._loading_sub_lbl = None
        self._body_host = None
        self._rv: Optional[RecycleView] = None
        self._rv_layout: Optional[RecycleBoxLayout] = None
        self._blocks: List[Tuple[str, str]] = []
        self._header_title = ""
        self._header_subtitle = ""
        self._render_generation = 0
        self._batch_ev = None
        self._loading_anim_ev = None
        self._pos_save_ev = None
        self._measure_ev = None
        self._pending_height_updates: Dict[int, float] = {}
        self._restoring_scroll = False
        self._last_saved_key: Optional[Tuple[str, int, int]] = None

        self._loading_overlay = None
        self._loading_title_lbl = None
        self._loading_bar = None
        self._header_loc_lbl = None
        self._btn_read_mark = None
        self._btn_epub = None
        self._btn_next = None

    @property
    def is_open(self) -> bool:
        return self._popup is not None

    @property
    def _scroll(self):
        """Compatibility alias for tests and scroll helpers."""
        return self._rv

    @property
    def _body_lbl(self):
        """Compatibility reference returning an object with ``.text`` of the first body block."""
        if not self._blocks:
            return None
        for kind, text in self._blocks:
            if kind == "text":
                # Return live visible widget if present, else lightweight proxy with .text
                if self._rv_layout is not None:
                    for child in getattr(self._rv_layout, "children", ()):
                        if getattr(child, "_kind", None) == "text" and getattr(child, "_body_lbl", None) is not None:
                            if child._body_lbl.text == text:
                                return child._body_lbl
                return _BlockTextProxy(text)
        return None

    def _cancel_pending_jobs(self):
        self._render_generation += 1
        self._pending_height_updates.clear()
        for attr in ("_batch_ev", "_loading_anim_ev", "_pos_save_ev", "_measure_ev"):
            ev = getattr(self, attr, None)
            if ev is not None:
                ev.cancel()
                setattr(self, attr, None)

    def _reset_view_refs(self):
        self._is_loading = False
        self._restoring_scroll = False
        self._state = None
        self._blocks = []
        self._header_title = ""
        self._header_subtitle = ""
        self._body_host = None
        self._root_card = None
        self._header_card = None
        self._footer_wrap = None
        self._footer_dock = None
        self._btn_close = None
        self._font_pill = None
        self._font_sep = None
        self._btn_dec = None
        self._btn_inc = None
        self._btn_theme = None
        self._loading_sub_lbl = None
        self._rv = None
        self._rv_layout = None
        self._loading_overlay = None
        self._loading_title_lbl = None
        self._loading_bar = None
        self._header_loc_lbl = None
        self._btn_read_mark = None
        self._btn_epub = None
        self._btn_next = None

    def save_current_position(self) -> None:
        """Persist current chapter reading position immediately if a chapter is open."""
        if self._state is None or self._is_loading or not self._blocks:
            return
        if not callable(self._on_save_position):
            return
        block_idx, progress = self.get_reading_position()
        sig = (str(self._state.chapter_id), int(block_idx), int(round(progress * 1000)))
        if sig == self._last_saved_key:
            return
        self._last_saved_key = sig
        try:
            self._on_save_position(self._state, block_idx, progress)
        except Exception:
            pass

    def dismiss(self, *args):
        self.save_current_position()
        self._cancel_pending_jobs()
        popup, self._popup = self._popup, None
        if popup is not None:
            popup.dismiss(animation=False)
            cancel_widget_animations(popup)
        self._reset_view_refs()

    def _content_width(self) -> float:
        if self._rv is not None and self._rv.width > dp(120):
            return max(dp(180), float(self._rv.width) - dp(_BODY_PAD_X_DP * 2))
        win_w = float(getattr(Window, "width", 0) or 0)
        return max(dp(180), win_w - dp(_BODY_PAD_X_DP * 2))

    def _is_touch_active(self) -> bool:
        rv = self._rv
        if rv is None:
            return False
        if getattr(rv, "_touch", None) is not None:
            return True
        eff = getattr(rv, "effect_y", None)
        return bool(eff is not None and getattr(eff, "is_manual", False))

    def _set_loading_visible(self, visible: bool, *, title: str = "Bölüm yükleniyor…"):
        if self._loading_anim_ev is not None:
            self._loading_anim_ev.cancel()
            self._loading_anim_ev = None
        if visible:
            self._is_loading = True
            if self._loading_title_lbl is not None:
                self._loading_title_lbl.text = title
            if self._loading_bar is not None:
                self._loading_bar.val = 28.0
            if (
                self._loading_overlay is not None
                and self._body_host is not None
                and self._loading_overlay.parent is None
            ):
                self._body_host.add_widget(self._loading_overlay)
            if self._rv is not None:
                self._rv.opacity = 0.0
            gen = self._render_generation

            def _pulse(dt, expected_gen=gen):
                self._loading_anim_ev = None
                if expected_gen != self._render_generation or not self._is_loading or self._popup is None:
                    return
                if self._loading_bar is not None:
                    cur = float(self._loading_bar.val)
                    self._loading_bar.val = 28.0 if cur >= 92.0 else cur + 16.0
                self._loading_anim_ev = Clock.schedule_once(_pulse, 0.08)

            self._loading_anim_ev = Clock.schedule_once(_pulse, 0.08)
        else:
            self._is_loading = False
            if self._loading_overlay is not None and self._loading_overlay.parent is not None:
                self._loading_overlay.parent.remove_widget(self._loading_overlay)
            if self._rv is not None:
                self._rv.opacity = 1.0

    def _build_rv_data(self) -> List[Dict[str, object]]:
        width = self._content_width()
        fs = self._font_size
        pal = self._theme_pal
        items: List[Dict[str, object]] = [
            {
                "kind": "header",
                "subtitle": self._header_subtitle,
                "text": self._header_title,
                "font_size": fs,
                "content_width": width,
                "height": _estimate_block_height("header", self._header_title, width, fs),
                "on_measured": self._on_row_measured,
                "text_color": pal["text"],
                "muted_color": pal["text_sec"],
                "accent_color": pal["accent"],
            }
        ]
        for kind, text in self._blocks:
            items.append(
                {
                    "kind": kind,
                    "subtitle": "",
                    "text": text,
                    "font_size": fs,
                    "content_width": width,
                    "height": _estimate_block_height(kind, text, width, fs),
                    "on_measured": self._on_row_measured,
                    "text_color": pal["text"],
                    "muted_color": pal["text_sec"],
                    "accent_color": pal["accent"],
                }
            )
        return items

    def apply_theme(self, pal: Dict[str, object]):
        if not pal:
            return
        self._theme_pal = dict(pal)
        if self._popup is None:
            return
        bg_deep = list(pal["bg_deep"])
        surface = list(pal["surface"])
        elevated = list(pal["elevated"])
        border = list(pal["border"])
        accent_soft = list(pal["accent_soft"])
        text = list(pal["text"])
        text_sec = list(pal["text_sec"])
        if self._root_card is not None:
            self._root_card.bg_color = bg_deep
        if self._header_card is not None:
            self._header_card.bg_color = bg_deep
        if self._btn_close is not None:
            self._btn_close.btn_color = bg_deep
        if self._header_loc_lbl is not None:
            self._header_loc_lbl.color = text_sec
        if self._font_pill is not None:
            self._font_pill.bg_color = surface
            self._font_pill.border_color = border
        if self._font_sep is not None:
            self._font_sep.bg_color = border
        if self._btn_dec is not None:
            self._btn_dec.btn_color = surface
        if self._btn_inc is not None:
            self._btn_inc.btn_color = surface
        if self._btn_theme is not None:
            self._btn_theme.btn_color = surface
            self._btn_theme.border_color = border
        if self._loading_overlay is not None:
            self._loading_overlay.bg_color = bg_deep
        if self._loading_title_lbl is not None:
            self._loading_title_lbl.color = text
        if self._loading_sub_lbl is not None:
            self._loading_sub_lbl.color = text_sec
        if self._footer_wrap is not None:
            self._footer_wrap.bg_color = bg_deep
        if self._footer_dock is not None:
            self._footer_dock.bg_color = surface
            self._footer_dock.border_color = border
        if self._btn_epub is not None:
            self._btn_epub.btn_color = elevated
        if self._btn_next is not None:
            self._btn_next.btn_color = accent_soft
        self._sync_read_button()
        if self._rv is not None and self._rv.data:
            for item in self._rv.data:
                item["text_color"] = pal["text"]
                item["muted_color"] = pal["text_sec"]
                item["accent_color"] = pal["accent"]
            try:
                self._rv.refresh_from_data()
                self._rv.refresh_views()
            except Exception:
                pass

    def _total_content_height(self) -> float:
        if self._rv is None or not self._rv.data:
            return 0.0
        spacing = float(dp(_ROW_SPACING_DP))
        pad_y = float(dp(18) + dp(32))
        total = pad_y
        count = len(self._rv.data)
        for item in self._rv.data:
            total += float(item.get("height") or 0.0)
        if count > 1:
            total += spacing * (count - 1)
        return total

    def _row_top_offset(self, data_index: int) -> float:
        """Distance in pixels from the top of the list to the top of ``data_index``."""
        if self._rv is None or not self._rv.data:
            return 0.0
        idx = max(0, min(len(self._rv.data) - 1, int(data_index)))
        spacing = float(dp(_ROW_SPACING_DP))
        y = float(dp(18))
        for i in range(idx):
            y += float(self._rv.data[i].get("height") or 0.0) + spacing
        return y

    def _current_dist_from_top(self) -> Tuple[float, float]:
        """Return ``(dist_from_top, scrollable)`` for the current scroll position."""
        rv = self._rv
        if rv is None or rv.height <= 0:
            return 0.0, 0.0
        total_h = self._total_content_height()
        scrollable = max(0.0, total_h - float(rv.height))
        if scrollable <= 0.0:
            return 0.0, 0.0
        sy = max(0.0, min(1.0, float(rv.scroll_y)))
        return (1.0 - sy) * scrollable, scrollable

    def _current_anchor(self) -> Tuple[int, float]:
        """Return ``(block_index, intra_row_ratio)`` for the paragraph at the top of the viewport."""
        if self._rv is None or len(self._rv.data) <= 1:
            return 0, 0.0
        dist_from_top, scrollable = self._current_dist_from_top()
        if scrollable <= 0.0 or dist_from_top <= 1.0:
            return 0, 0.0
        spacing = float(dp(_ROW_SPACING_DP))
        cursor = float(dp(18))
        for i, item in enumerate(self._rv.data):
            row_h = max(1.0, float(item.get("height") or 1.0))
            if cursor + row_h + spacing > dist_from_top or i == len(self._rv.data) - 1:
                block_idx = max(0, i - 1)  # index 0 is header
                ratio = max(0.0, min(1.0, (dist_from_top - cursor) / row_h))
                return block_idx, ratio
            cursor += row_h + spacing
        return max(0, len(self._blocks) - 1), 0.0

    def get_reading_position(self) -> Tuple[int, float]:
        """Return ``(block_index, progress_0_to_1)`` representing the user's current position."""
        if self._rv is None or not self._blocks:
            return 0, 0.0
        dist_from_top, scrollable = self._current_dist_from_top()
        progress = 0.0 if scrollable <= 0.0 else max(0.0, min(1.0, dist_from_top / scrollable))
        block_idx, _ = self._current_anchor()
        return block_idx, progress

    def _set_scroll_dist_from_top(self, dist_from_top: float) -> None:
        rv = self._rv
        if rv is None or rv.height <= 0:
            return
        total_h = self._total_content_height()
        scrollable = max(0.0, total_h - float(rv.height))
        self._restoring_scroll = True
        try:
            if scrollable <= 0.0:
                new_y = 1.0
            else:
                clamped = max(0.0, min(scrollable, float(dist_from_top)))
                new_y = max(0.0, min(1.0, 1.0 - (clamped / scrollable)))
            eff = getattr(rv, "effect_y", None)
            if eff is not None:
                eff.velocity = 0.0
                eff.overscroll = 0.0
                if scrollable > 0.0:
                    eff.min = 0
                    eff.max = -scrollable
                    eff.value = -scrollable * new_y
            rv.scroll_y = new_y
            try:
                rv.update_from_scroll()
            except Exception:
                pass
        finally:
            self._restoring_scroll = False

    def _scroll_to_saved_position(self, saved_position: Optional[Dict[str, object]]) -> None:
        if not saved_position or self._rv is None or not self._rv.data:
            self._set_scroll_dist_from_top(0.0)
            return
        block_idx = max(0, int(saved_position.get("block_index") or 0))
        progress = max(0.0, min(1.0, float(saved_position.get("progress") or 0.0)))
        if block_idx <= 0 and progress <= 0.005:
            self._set_scroll_dist_from_top(0.0)
            return
        data_idx = min(len(self._rv.data) - 1, block_idx + 1)  # +1 for header row
        target_dist = self._row_top_offset(data_idx)
        if block_idx == 0 and progress > 0.005:
            total_h = self._total_content_height()
            scrollable = max(0.0, total_h - float(self._rv.height or 0.0))
            target_dist = progress * scrollable
        self._set_scroll_dist_from_top(target_dist)

    def _apply_height_to_view_opt(self, idx: int, new_h: float) -> None:
        lm = self._rv_layout
        view_opts = getattr(lm, "view_opts", None) if lm is not None else None
        if isinstance(view_opts, list) and 0 <= idx < len(view_opts):
            opt = view_opts[idx]
            if isinstance(opt, dict):
                cur_size = opt.get("size")
                w = cur_size[0] if (isinstance(cur_size, (list, tuple)) and len(cur_size) >= 2) else None
                opt["size"] = [w, float(new_h)]

    def _sync_visible_row_heights_now(self) -> bool:
        """Measure all currently visible ReaderBlockRow widgets and sync data + view_opts immediately."""
        rv = self._rv
        lm = self._rv_layout
        if rv is None or lm is None or not rv.data:
            return False
        changed = False
        for child in list(getattr(lm, "children", ())):
            if not isinstance(child, ReaderBlockRow):
                continue
            idx = getattr(child, "_row_index", -1)
            if idx < 0 or idx >= len(rv.data):
                continue
            real_h = child.measure_now()
            if real_h <= 0.0:
                continue
            old_h = float(rv.data[idx].get("height") or 0.0)
            if abs(real_h - old_h) >= 1.0:
                rv.data[idx]["height"] = real_h
                self._apply_height_to_view_opt(idx, real_h)
                changed = True
            else:
                self._apply_height_to_view_opt(idx, old_h)
                if abs(child.height - old_h) >= 1.0:
                    child.height = old_h
        if changed:
            self._pending_height_updates.clear()
            rv.refresh_from_layout()
            try:
                rv.refresh_views()
                rv.do_layout()
            except Exception:
                pass
        return changed

    def _on_row_measured(self, data_index: int, real_height: float) -> None:
        if self._rv is None or not self._rv.data:
            return
        if data_index < 0 or data_index >= len(self._rv.data):
            return
        self._pending_height_updates[data_index] = float(real_height)
        if self._measure_ev is None:
            gen = self._render_generation
            self._measure_ev = Clock.schedule_once(
                lambda dt, expected_gen=gen: self._flush_measured_heights(expected_gen),
                0,
            )

    def _flush_measured_heights(self, expected_gen: int) -> None:
        self._measure_ev = None
        if expected_gen != self._render_generation or self._rv is None or not self._pending_height_updates:
            self._pending_height_updates.clear()
            return
        if self._is_touch_active():
            self._measure_ev = Clock.schedule_once(
                lambda dt, g=expected_gen: self._flush_measured_heights(g),
                0.03,
            )
            return
        updates = dict(self._pending_height_updates)
        self._pending_height_updates.clear()

        rv = self._rv
        dist_before, scrollable_before = self._current_dist_from_top()
        delta_above = 0.0
        changed = False
        spacing = float(dp(_ROW_SPACING_DP))
        cursor = float(dp(18))

        for i, item in enumerate(rv.data):
            old_h = float(item.get("height") or 0.0)
            if i in updates:
                new_h = updates[i]
                if abs(new_h - old_h) >= 1.5:
                    if cursor + old_h <= dist_before + 1.0:
                        delta_above += (new_h - old_h)
                    item["height"] = new_h
                    self._apply_height_to_view_opt(i, new_h)
                    changed = True
            cursor += old_h + spacing

        if not changed:
            return

        eff = getattr(rv, "effect_y", None)
        old_vel = float(getattr(eff, "velocity", 0.0) or 0.0) if eff is not None else 0.0
        lm = self._rv_layout
        if lm is not None:
            for child in getattr(lm, "children", ()):
                idx = getattr(child, "_row_index", -1)
                if idx in updates:
                    child.height = float(updates[idx])
        rv.refresh_from_layout()
        if scrollable_before > 0.0 and abs(delta_above) > 0.5:
            new_dist = max(0.0, dist_before + delta_above)
            self._set_scroll_dist_from_top(new_dist)
            if eff is not None and abs(old_vel) > 0.5:
                eff.velocity = old_vel

    def _on_scroll_y(self, *args):
        if self._restoring_scroll or self._is_loading or self._state is None:
            return
        if self._pos_save_ev is not None:
            self._pos_save_ev.cancel()
        gen = self._render_generation
        self._pos_save_ev = Clock.schedule_once(
            lambda dt, expected_gen=gen: self._debounced_save_position(expected_gen),
            _POSITION_SAVE_DELAY_S,
        )

    def _debounced_save_position(self, expected_gen: int) -> None:
        self._pos_save_ev = None
        if expected_gen != self._render_generation or self._popup is None:
            return
        self.save_current_position()

    def _sync_read_button(self):
        if self._btn_read_mark is None:
            return
        pal = self._theme_pal
        self._btn_read_mark.text = "✓ Okundu" if self._is_read else "Okundu İşaretle"
        self._btn_read_mark.btn_color = list(pal["success_bg"] if self._is_read else pal["elevated"])

    def _step_font(self, delta: int):
        new_size = max(12, min(24, self._font_size + delta))
        if new_size == self._font_size:
            return
        self._font_size = new_size
        if callable(self._on_font_size_changed):
            self._on_font_size_changed(self._font_size)
        if self._rv is None or not self._rv.data:
            return

        anchor_block, intra_ratio = self._current_anchor()
        if self._measure_ev is not None:
            self._measure_ev.cancel()
            self._measure_ev = None
        self._pending_height_updates.clear()
        width = self._content_width()
        fs = self._font_size
        for item in self._rv.data:
            item["font_size"] = fs
            item["content_width"] = width
            item["height"] = _estimate_block_height(
                str(item.get("kind") or "text"),
                str(item.get("text") or ""),
                width,
                fs,
            )
        self._rv.refresh_from_data()
        try:
            self._rv.refresh_views()
        except Exception:
            pass
        data_idx = min(len(self._rv.data) - 1, anchor_block + 1)
        row_h = float(self._rv.data[data_idx].get("height") or 0.0)
        target_dist = self._row_top_offset(data_idx) + intra_ratio * row_h
        self._set_scroll_dist_from_top(target_dist)
        try:
            self._rv.refresh_views()
        except Exception:
            pass
        if self._sync_visible_row_heights_now():
            row_h = float(self._rv.data[data_idx].get("height") or 0.0)
            target_dist = self._row_top_offset(data_idx) + intra_ratio * row_h
            self._set_scroll_dist_from_top(target_dist)
            try:
                self._rv.refresh_views()
                self._sync_visible_row_heights_now()
            except Exception:
                pass

    def _on_rv_width(self, instance, width):
        if self._rv is None or not self._rv.data or width <= dp(120):
            return
        new_w = max(dp(180), float(width) - dp(_BODY_PAD_X_DP * 2))
        first_w = float(self._rv.data[0].get("content_width") or 0.0)
        if abs(new_w - first_w) < 4.0:
            return
        if self._measure_ev is not None:
            self._measure_ev.cancel()
            self._measure_ev = None
        self._pending_height_updates.clear()
        fs = self._font_size
        for item in self._rv.data:
            item["content_width"] = new_w
            item["height"] = _estimate_block_height(
                str(item.get("kind") or "text"),
                str(item.get("text") or ""),
                new_w,
                fs,
            )
        self._rv.refresh_from_data()
        try:
            self._rv.refresh_views()
            self._sync_visible_row_heights_now()
        except Exception:
            pass

    def _ensure_popup(self):
        if self._popup is not None:
            return

        pal = self._theme_pal
        popup = ModalView(
            size_hint=(1.0, 1.0),
            auto_dismiss=True,
            background="",
            background_color=(0.02, 0.03, 0.04, 0.99),
        )
        root = CardBox(
            orientation="vertical",
            bg_color=pal["bg_deep"],
            border_color=C_TRANSPARENT,
            padding=0,
            spacing=0,
            radius_val=0,
        )
        self._root_card = root

        header = CardBox(
            orientation="horizontal",
            bg_color=pal["bg_deep"],
            border_color=C_TRANSPARENT,
            radius_val=0,
            size_hint_y=None,
            height=dp(52),
            padding=[dp(8), dp(2), dp(12), dp(2)],
            spacing=dp(6),
        )
        self._header_card = header
        btn_close = ModernButton(
            text="‹", font_size="24sp", btn_color=pal["bg_deep"],
            size_hint=(None, None), size=(dp(48), dp(48)),
            radius_val=dp(24), visual_inset=dp(4),
        )
        btn_close.bind(on_release=self.dismiss)
        self._btn_close = btn_close
        self._header_loc_lbl = Label(
            text="",
            font_size="13sp",
            bold=True,
            color=pal["text_sec"],
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            markup=False,
        )
        self._header_loc_lbl.bind(size=lambda w, v: setattr(w, "text_size", v))

        font_pill = CardBox(
            orientation="horizontal",
            bg_color=pal["surface"],
            border_color=pal["border"],
            radius_val=dp(20),
            size_hint=(None, None),
            size=(dp(96), dp(48)),
            padding=[dp(4), dp(6)],
            spacing=dp(2),
            pos_hint={"center_y": 0.5},
        )
        self._font_pill = font_pill
        btn_dec = ModernButton(
            text="A−", font_size="12sp", btn_color=pal["surface"],
            size_hint=(1, 1), radius_val=dp(16),
        )
        btn_dec.bind(on_release=lambda *_: self._step_font(-1))
        self._btn_dec = btn_dec
        font_sep = CardBox(
            bg_color=pal["border"], border_color=C_TRANSPARENT,
            radius_val=0, size_hint=(None, 0.55), width=dp(1),
            pos_hint={"center_y": 0.5},
        )
        self._font_sep = font_sep
        btn_inc = ModernButton(
            text="A+", font_size="12sp", btn_color=pal["surface"],
            size_hint=(1, 1), radius_val=dp(16),
        )
        btn_inc.bind(on_release=lambda *_: self._step_font(1))
        self._btn_inc = btn_inc
        font_pill.add_widget(btn_dec)
        font_pill.add_widget(font_sep)
        font_pill.add_widget(btn_inc)

        btn_theme = ModernButton(
            text="Tema", font_size="11.5sp", btn_color=pal["surface"],
            border_color=pal["border"],
            size_hint=(None, None), size=(dp(56), dp(48)),
            radius_val=dp(20), visual_inset=dp(6),
            pos_hint={"center_y": 0.5},
        )
        btn_theme.bind(on_release=lambda *_: self._on_cycle_theme() if callable(self._on_cycle_theme) else None)
        self._btn_theme = btn_theme

        header.add_widget(btn_close)
        header.add_widget(self._header_loc_lbl)
        header.add_widget(font_pill)
        if callable(self._on_cycle_theme):
            header.add_widget(btn_theme)
        root.add_widget(header)

        body_host = FloatLayout(size_hint=(1, 1))
        rv = style_scrollview(RecycleView(
            do_scroll_x=False,
            scroll_type=["content", "bars"],
            size_hint=(1, 1),
            pos_hint={"x": 0, "y": 0},
        ))
        rv_layout = RecycleBoxLayout(
            orientation="vertical",
            size_hint_y=None,
            default_size=(None, None),
            default_size_hint=(1, None),
            spacing=dp(_ROW_SPACING_DP),
            padding=[dp(_BODY_PAD_X_DP), dp(14), dp(_BODY_PAD_X_DP), dp(28)],
        )
        rv_layout.bind(minimum_height=rv_layout.setter("height"))
        rv.add_widget(rv_layout)
        rv.viewclass = ReaderBlockRow
        rv.bind(scroll_y=self._on_scroll_y)
        rv.bind(width=self._on_rv_width)
        body_host.add_widget(rv)

        overlay = CardBox(
            orientation="vertical",
            bg_color=pal["bg_deep"],
            border_color=C_TRANSPARENT,
            radius_val=0,
            size_hint=(1, 1),
            pos_hint={"x": 0, "y": 0},
            padding=[dp(24), dp(24)],
            spacing=dp(12),
        )
        overlay.add_widget(Widget())
        center_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(12))
        center_box.bind(minimum_height=center_box.setter("height"))
        center_box.add_widget(CrystalMark(size_hint=(None, None), size=(dp(36), dp(36)), pos_hint={"center_x": 0.5}))
        loading_title = FlowLabel(
            text="Bölüm yükleniyor…",
            font_size="15sp",
            bold=True,
            color=pal["text"],
            width=dp(260),
        )
        loading_title.halign = "center"
        loading_sub = FlowLabel(
            text="Metin hazırlanıyor",
            font_size="12sp",
            color=pal["text_sec"],
            width=dp(260),
        )
        loading_sub.halign = "center"
        self._loading_sub_lbl = loading_sub
        loading_bar = SmoothProgressBar(
            max_val=100.0,
            val=28.0,
            size_hint=(None, None),
            size=(dp(200), dp(6)),
            pos_hint={"center_x": 0.5},
        )
        center_box.add_widget(loading_title)
        center_box.add_widget(loading_sub)
        center_box.add_widget(loading_bar)
        overlay.add_widget(center_box)
        overlay.add_widget(Widget())

        self._body_host = body_host
        self._rv = rv
        self._rv_layout = rv_layout
        self._loading_overlay = overlay
        self._loading_title_lbl = loading_title
        self._loading_bar = loading_bar
        root.add_widget(body_host)

        # Floating minimal reader dock (v3 Modern Minimal)
        footer_wrap = CardBox(
            orientation="vertical",
            bg_color=pal["bg_deep"],
            border_color=C_TRANSPARENT,
            radius_val=0,
            size_hint_y=None,
            height=dp(68),
            padding=[dp(14), dp(4), dp(14), dp(10)],
        )
        self._footer_wrap = footer_wrap
        footer = CardBox(
            orientation="horizontal",
            bg_color=pal["surface"],
            border_color=pal["border"],
            radius_val=dp(22),
            size_hint_y=None,
            height=dp(54),
            padding=[dp(8), dp(3)],
            spacing=dp(6),
        )
        self._footer_dock = footer
        self._btn_read_mark = ModernButton(
            text="Okundu İşaretle", font_size="12sp", btn_color=pal["elevated"],
            size_hint_y=None, height=dp(48), radius_val=dp(18), visual_inset=dp(5),
        )

        def _toggle(*_):
            if self._state is not None and callable(self._on_toggle_read):
                self._is_read = bool(self._on_toggle_read(self._state))
                self._sync_read_button()

        self._btn_read_mark.bind(on_release=_toggle)

        self._btn_epub = ModernButton(
            text="EPUB", font_size="12sp", btn_color=pal["elevated"],
            size_hint=(None, None), size=(dp(68), dp(48)),
            radius_val=dp(18), visual_inset=dp(5),
        )
        self._btn_epub.bind(on_release=lambda *_: (
            self._on_open_external(self._state)
            if (self._state is not None and callable(self._on_open_external)) else None
        ))

        self._btn_next = ModernButton(
            text="Sonraki ›", font_size="12sp", btn_color=pal["accent_soft"],
            size_hint_y=None, height=dp(48), radius_val=dp(18), visual_inset=dp(5),
        )

        def _next_pressed(*_):
            if self._state is not None and callable(self._on_next_chapter):
                self.save_current_position()
                self._on_next_chapter(self._state)

        self._btn_next.bind(on_release=_next_pressed)

        footer.add_widget(self._btn_read_mark)
        footer.add_widget(self._btn_epub)
        footer.add_widget(self._btn_next)
        footer_wrap.add_widget(footer)
        root.add_widget(footer_wrap)
        popup.add_widget(root)

        def closed(*args):
            self.save_current_position()
            self._cancel_pending_jobs()
            if self._popup is popup:
                self._popup = None
                self._reset_view_refs()
            cancel_widget_animations(rv)

        popup.bind(on_dismiss=closed)
        self._popup = popup
        popup.open(animation=False)
        if getattr(Window, "width", 0) > 0 and getattr(Window, "height", 0) > 0:
            try:
                popup.size = Window.size
                popup.do_layout()
            except Exception:
                pass

    def open_loading(self, *, header_loc: str = "", title: str = "", subtitle: str = "") -> int:
        """Open the reader shell immediately with a lightweight loading overlay."""
        self.save_current_position()
        self._cancel_pending_jobs()
        self._ensure_popup()
        self._state = None
        self._is_read = False
        self._blocks = []
        self._header_title = title or ""
        self._header_subtitle = subtitle or ""
        if self._header_loc_lbl is not None:
            self._header_loc_lbl.text = header_loc or ""
        if self._rv is not None:
            self._rv.data = []
        if self._btn_read_mark is not None:
            self._btn_read_mark.disabled = True
        if self._btn_epub is not None:
            self._btn_epub.disabled = True
        if self._btn_next is not None:
            self._btn_next.disabled = True
        self._set_loading_visible(True, title="Bölüm yükleniyor…")
        return self._render_generation

    def open(
        self,
        state,
        *,
        is_read: bool = False,
        has_next: bool = False,
        prechunked_blocks=None,
        expected_generation: Optional[int] = None,
        saved_position: Optional[Dict[str, object]] = None,
    ):
        if expected_generation is not None and expected_generation != self._render_generation:
            return
        if self._state is not None and self._state.chapter_id != state.chapter_id:
            self.save_current_position()
        was_loading = self._is_loading and self._popup is not None
        self._cancel_pending_jobs()
        gen = self._render_generation
        self._ensure_popup()

        self._state = state
        self._is_read = bool(is_read)
        self._last_saved_key = None
        src = "WCT" if state.source_type == "wct" else "Syosetu"
        key_txt = state.chapter_key or state.chapter_id
        title = state.translated_chapter_title or state.chapter_title or state.chapter_id
        self._header_title = title
        self._header_subtitle = f"BÖLÜM {key_txt} · {src.upper()} ÇEVİRİSİ"
        if self._header_loc_lbl is not None:
            self._header_loc_lbl.text = f"Arc {state.arc_number} · Bölüm {key_txt}"

        self._sync_read_button()
        if self._btn_read_mark is not None:
            self._btn_read_mark.disabled = False
        if self._btn_epub is not None:
            self._btn_epub.disabled = False
        if self._btn_next is not None:
            self._btn_next.disabled = not has_next

        self._blocks = list(prechunked_blocks) if prechunked_blocks is not None else _chunk_reader_blocks(state.translated_paragraphs)
        if self._rv is not None:
            self._rv.data = self._build_rv_data()

        if was_loading:
            if self._loading_bar is not None:
                self._loading_bar.val = 95.0

            def _reveal(_dt, g=gen, pos=saved_position):
                self._batch_ev = None
                if g != self._render_generation or self._popup is None:
                    return
                if self._rv is not None:
                    try:
                        self._rv.refresh_from_data()
                        self._rv.refresh_views()
                    except Exception:
                        pass
                self._scroll_to_saved_position(pos)
                if self._rv is not None:
                    try:
                        self._rv.refresh_views()
                        if self._sync_visible_row_heights_now() and pos:
                            self._scroll_to_saved_position(pos)
                            self._rv.refresh_views()
                            if self._sync_visible_row_heights_now():
                                self._scroll_to_saved_position(pos)
                    except Exception:
                        pass
                self._set_loading_visible(False)

            self._batch_ev = Clock.schedule_once(_reveal, 0)
            return

        if self._rv is not None:
            try:
                self._rv.refresh_from_data()
                self._rv.refresh_views()
                self._rv.do_layout()
            except Exception:
                pass
        self._scroll_to_saved_position(saved_position)
        if self._rv is not None:
            try:
                self._rv.refresh_views()
                if self._sync_visible_row_heights_now() and saved_position:
                    self._scroll_to_saved_position(saved_position)
            except Exception:
                pass
        if saved_position:
            def _reapply_saved(_dt, g=gen, pos=saved_position):
                if g != self._render_generation or self._popup is None:
                    return
                self._scroll_to_saved_position(pos)
                if self._rv is not None:
                    try:
                        self._rv.refresh_views()
                        if self._sync_visible_row_heights_now():
                            self._scroll_to_saved_position(pos)
                    except Exception:
                        pass

            Clock.schedule_once(_reapply_saved, 0)
        self._set_loading_visible(False)


class _BlockTextProxy:
    """Lightweight compatibility proxy exposing ``.text`` before RecycleView instantiates row views."""

    def __init__(self, text: str):
        self.text = text

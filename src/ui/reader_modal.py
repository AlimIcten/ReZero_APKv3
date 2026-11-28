"""Lightweight built-in dark-theme chapter reader modal backed by saved checkpoints.

Opens immediately with an in-modal loading overlay while checkpoint I/O runs off
the UI thread, creates bounded-height FlowLabel blocks directly at target width
(never generating narrow high-aspect-ratio textures), and lazily loads remaining
blocks as the user scrolls so long Re:Zero chapters never freeze the UI thread.
"""

from typing import Optional

from kivy.clock import Clock
from kivy.core.window import Window

from ..translator import is_separator_paragraph
from .widgets import (
    BoxLayout,
    CardBox,
    CrystalMark,
    FloatLayout,
    FlowLabel,
    Label,
    ModalView,
    ModernButton,
    ScrollView,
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

_MAX_BLOCK_CHARS = 650
_MAX_BLOCK_PARAGRAPHS = 4
_INITIAL_BLOCK_BATCH = 6
_INITIAL_FRAME_CHUNK = 3
_LAZY_BLOCK_BATCH = 4
_PREFETCH_VIEWPORT_MULTIPLIER = 3.0
_IDLE_TRICKLE_INTERVAL_S = 0.14
_FONT_STEP_SYNC_COUNT = 6


def _chunk_reader_blocks(paragraphs):
    """Group paragraphs into GPU-safe text blocks while isolating scene breaks."""
    blocks = []
    buf = []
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


class ChapterReaderModal:
    """In-app dark-mode reader with loading overlay, lazy scroll loading, font sizing, read marker, and next chapter."""

    def __init__(
        self,
        *,
        on_open_external=None,
        on_toggle_read=None,
        on_next_chapter=None,
        on_font_size_changed=None,
        initial_font_size: int = 15,
    ):
        self._popup = None
        self._font_size = max(12, min(24, int(initial_font_size)))
        self._state = None
        self._is_read = False
        self._is_loading = False
        self._on_open_external = on_open_external
        self._on_toggle_read = on_toggle_read
        self._on_next_chapter = on_next_chapter
        self._on_font_size_changed = on_font_size_changed
        self._body_host = None
        self._body_wrap = None
        self._body_labels = []
        self._body_lbl = None  # Compatibility reference to first text block
        self._pending_blocks = []
        self._render_generation = 0
        self._batch_ev = None
        self._scroll_load_ev = None
        self._idle_ev = None
        self._font_ev = None
        self._loading_anim_ev = None
        self._appending_blocks = False
        self._loading_overlay = None
        self._loading_title_lbl = None
        self._loading_bar = None
        self._loading_lbl = None
        self._title_lbl = None
        self._sub_lbl = None
        self._header_loc_lbl = None
        self._scroll = None
        self._btn_read_mark = None
        self._btn_epub = None
        self._btn_next = None

    @property
    def is_open(self) -> bool:
        return self._popup is not None

    def _cancel_pending_jobs(self):
        self._render_generation += 1
        self._pending_blocks = []
        for attr in ("_batch_ev", "_scroll_load_ev", "_idle_ev", "_font_ev", "_loading_anim_ev"):
            ev = getattr(self, attr, None)
            if ev is not None:
                ev.cancel()
                setattr(self, attr, None)

    def _reset_view_refs(self):
        self._is_loading = False
        self._appending_blocks = False
        self._state = None
        self._body_host = None
        self._body_wrap = None
        self._body_labels = []
        self._body_lbl = None
        self._loading_lbl = None
        self._loading_overlay = None
        self._loading_title_lbl = None
        self._loading_bar = None
        self._header_loc_lbl = None
        self._title_lbl = None
        self._sub_lbl = None
        self._scroll = None
        self._btn_read_mark = None
        self._btn_epub = None
        self._btn_next = None

    def dismiss(self, *args):
        self._cancel_pending_jobs()
        popup, self._popup = self._popup, None
        if popup is not None:
            popup.dismiss(animation=False)
            cancel_widget_animations(popup)
        self._reset_view_refs()

    def _content_width(self) -> float:
        if self._body_wrap is not None and self._body_wrap.width > dp(120):
            return float(self._body_wrap.width)
        if self._scroll is not None and self._scroll.width > dp(120):
            return max(dp(200), float(self._scroll.width) - dp(40))
        win_w = float(getattr(Window, "width", 0) or 0)
        return max(dp(200), win_w - dp(40))

    def _make_block_label(self, kind: str, text: str, *, width: Optional[float] = None):
        target_w = float(width) if (width and width > dp(120)) else self._content_width()
        lbl = FlowLabel(
            text=text,
            font_size=f"{self._font_size}sp",
            color=C_MUTED if kind == "sep" else C_TEXT,
            width=target_w,
            text_size=(target_w, None),
        )
        lbl.halign = "center" if kind == "sep" else "left"
        lbl.line_height = 1.48
        return lbl

    def _set_loading_visible(self, visible: bool, *, title: str = "Bölüm yükleniyor…"):
        if self._loading_anim_ev is not None:
            self._loading_anim_ev.cancel()
            self._loading_anim_ev = None
        if visible:
            self._is_loading = True
            if self._loading_title_lbl is not None:
                self._loading_title_lbl.text = title
            if self._loading_bar is not None:
                self._loading_bar.val = 22.0
            if (
                self._loading_overlay is not None
                and self._body_host is not None
                and self._loading_overlay.parent is None
            ):
                self._body_host.add_widget(self._loading_overlay)
            if self._scroll is not None:
                self._scroll.opacity = 0.0
            gen = self._render_generation

            def _pulse(dt, expected_gen=gen):
                self._loading_anim_ev = None
                if expected_gen != self._render_generation or not self._is_loading or self._popup is None:
                    return
                if self._loading_bar is not None:
                    cur = float(self._loading_bar.val)
                    self._loading_bar.val = 22.0 if cur >= 92.0 else cur + 14.0
                self._loading_anim_ev = Clock.schedule_once(_pulse, 0.08)

            self._loading_anim_ev = Clock.schedule_once(_pulse, 0.08)
        else:
            self._is_loading = False
            if self._loading_overlay is not None and self._loading_overlay.parent is not None:
                self._loading_overlay.parent.remove_widget(self._loading_overlay)
            if self._scroll is not None:
                self._scroll.opacity = 1.0

    def _is_touch_active(self) -> bool:
        scroll = self._scroll
        if scroll is None:
            return False
        if getattr(scroll, "_touch", None) is not None:
            return True
        eff = getattr(scroll, "effect_y", None)
        return bool(eff is not None and getattr(eff, "is_manual", False))

    def _append_blocks_preserve_scroll(
        self,
        chunk,
        *,
        preserve_scroll: bool = True,
        measure_now: bool = True,
    ):
        if self._body_wrap is None:
            return
        scroll = self._scroll
        scroll_content = scroll.children[0] if (scroll is not None and scroll.children) else self._body_wrap
        eff = getattr(scroll, "effect_y", None) if scroll is not None else None
        old_vel = float(getattr(eff, "velocity", 0.0) or 0.0) if eff is not None else 0.0
        dist_from_top = 0.0
        was_scrolled = False
        had_bottom_overscroll = False

        self._appending_blocks = True
        try:
            if (
                preserve_scroll
                and scroll is not None
                and scroll_content is not None
                and scroll_content.height > scroll.height > 0
            ):
                old_scrollable = float(scroll_content.height) - float(scroll.height)
                cur_sy = float(scroll.scroll_y)
                had_bottom_overscroll = (cur_sy < 0.0) or (
                    eff is not None and float(getattr(eff, "overscroll", 0.0) or 0.0) > 0.5
                )
                dist_from_top = max(0.0, (1.0 - cur_sy) * old_scrollable)
                if had_bottom_overscroll:
                    scroll.scroll_y = 0.0
                was_scrolled = dist_from_top > 1.0 or had_bottom_overscroll

            if self._loading_lbl is not None and self._loading_lbl.parent is self._body_wrap:
                self._body_wrap.remove_widget(self._loading_lbl)

            target_w = self._content_width()
            for kind, text in chunk:
                lbl = self._make_block_label(kind, text, width=target_w)
                if measure_now:
                    lbl.texture_update()
                    lbl._fit()
                self._body_wrap.add_widget(lbl)
                self._body_labels.append(lbl)
                if self._body_lbl is None and kind == "text":
                    self._body_lbl = lbl

            if self._pending_blocks:
                if self._loading_lbl is None:
                    self._loading_lbl = FlowLabel(
                        text="Devamı kaydırdıkça yüklenir…",
                        font_size="12sp",
                        color=C_MUTED,
                        width=target_w,
                        text_size=(target_w, None),
                    )
                    self._loading_lbl.halign = "center"
                if measure_now:
                    self._loading_lbl.texture_update()
                    self._loading_lbl._fit()
                self._body_wrap.add_widget(self._loading_lbl)
            else:
                self._loading_lbl = None

            if measure_now and self._body_wrap.width > dp(120):
                try:
                    self._body_wrap.do_layout()
                    if scroll_content is not None and scroll_content is not self._body_wrap:
                        scroll_content.do_layout()
                except Exception:
                    pass

            if preserve_scroll and scroll is not None and scroll_content is not None:
                new_scrollable = float(scroll_content.height) - float(scroll.height)
                if new_scrollable > 0:
                    clamped_dist = min(new_scrollable, dist_from_top)
                    new_y = 1.0 if not was_scrolled else max(
                        0.0, min(1.0, 1.0 - (clamped_dist / new_scrollable))
                    )
                    if eff is not None:
                        eff.min = 0
                        eff.max = -new_scrollable
                        eff.overscroll = 0
                        eff.value = -new_scrollable * new_y
                    scroll.scroll_y = new_y
                    if eff is not None:
                        new_vel = 0.0 if (had_bottom_overscroll and old_vel < 0.0) else old_vel
                        eff.velocity = new_vel
                        min_vel = float(getattr(eff, "min_velocity", 0.5) or 0.5)
                        if abs(new_vel) > min_vel and hasattr(eff, "trigger_velocity_update"):
                            eff.trigger_velocity_update()
                    try:
                        scroll.update_from_scroll()
                    except Exception:
                        pass
        finally:
            self._appending_blocks = False

    def _should_load_more(self) -> bool:
        if self._popup is None or self._is_loading or not self._pending_blocks or self._scroll is None:
            return False
        scroll = self._scroll
        if scroll.height <= 0:
            return False
        content = scroll.children[0] if scroll.children else self._body_wrap
        if content is None:
            return False
        scrollable = float(content.height) - float(scroll.height)
        if scrollable <= 0:
            return True
        remaining_below = max(0.0, float(scroll.scroll_y) * scrollable)
        threshold = max(float(dp(800)), float(scroll.height) * _PREFETCH_VIEWPORT_MULTIPLIER)
        return remaining_below < threshold

    def _on_scroll_y(self, *args):
        if self._appending_blocks:
            return
        if self._should_load_more():
            self._maybe_load_more()

    def _maybe_load_more(self):
        if self._scroll_load_ev is not None or not self._should_load_more():
            return
        gen = self._render_generation
        self._scroll_load_ev = Clock.schedule_once(
            lambda dt, expected_gen=gen: self._load_next_lazy_batch(expected_gen),
            0,
        )

    def _load_next_lazy_batch(self, expected_gen: int):
        self._scroll_load_ev = None
        if expected_gen != self._render_generation or self._popup is None or self._is_loading or not self._pending_blocks:
            return
        if self._is_touch_active():
            self._scroll_load_ev = Clock.schedule_once(
                lambda dt, g=expected_gen: self._load_next_lazy_batch(g),
                0.04,
            )
            return
        chunk = self._pending_blocks[:_LAZY_BLOCK_BATCH]
        self._pending_blocks = self._pending_blocks[_LAZY_BLOCK_BATCH:]
        self._append_blocks_preserve_scroll(chunk, preserve_scroll=True, measure_now=True)
        if self._should_load_more():
            self._scroll_load_ev = Clock.schedule_once(
                lambda dt, g=expected_gen: self._load_next_lazy_batch(g),
                0.016,
            )
        elif self._pending_blocks:
            self._schedule_idle_trickle(expected_gen)

    def _schedule_idle_trickle(self, expected_gen: int):
        if self._idle_ev is not None or not self._pending_blocks:
            return

        def _tick(dt, gen=expected_gen):
            self._idle_ev = None
            if gen != self._render_generation or self._popup is None or self._is_loading or not self._pending_blocks:
                return
            eff = getattr(self._scroll, "effect_y", None) if self._scroll is not None else None
            vel = abs(float(getattr(eff, "velocity", 0.0) or 0.0)) if eff is not None else 0.0
            if self._is_touch_active() or vel >= 50.0:
                self._schedule_idle_trickle(gen)
                return
            chunk = self._pending_blocks[:1]
            self._pending_blocks = self._pending_blocks[1:]
            self._append_blocks_preserve_scroll(chunk, preserve_scroll=True, measure_now=True)
            if self._pending_blocks:
                self._schedule_idle_trickle(gen)

        self._idle_ev = Clock.schedule_once(_tick, _IDLE_TRICKLE_INTERVAL_S)

    def _sync_read_button(self):
        if self._btn_read_mark is None:
            return
        self._btn_read_mark.text = "✓ Okundu" if self._is_read else "Okundu İşaretle"
        self._btn_read_mark.btn_color = C_SUCCESS if self._is_read else C_SURFACE_CONTAINER

    def _step_font(self, delta: int):
        self._font_size = max(12, min(24, self._font_size + delta))
        if callable(self._on_font_size_changed):
            self._on_font_size_changed(self._font_size)
        fs = f"{self._font_size}sp"
        if self._font_ev is not None:
            self._font_ev.cancel()
            self._font_ev = None
        labels = list(self._body_labels)
        for lbl in labels[:_FONT_STEP_SYNC_COUNT]:
            lbl.font_size = fs
        rest = labels[_FONT_STEP_SYNC_COUNT:]
        if not rest:
            return
        gen = self._render_generation

        def _update_rest(dt, idx=0):
            self._font_ev = None
            if gen != self._render_generation or self._popup is None:
                return
            end = min(idx + 4, len(rest))
            for lbl in rest[idx:end]:
                lbl.font_size = fs
            if end < len(rest):
                self._font_ev = Clock.schedule_once(lambda _dt, nxt=end: _update_rest(_dt, nxt), 0.015)

        self._font_ev = Clock.schedule_once(_update_rest, 0.015)

    def _ensure_popup(self):
        if self._popup is not None:
            return

        popup = ModalView(
            size_hint=(1.0, 1.0),
            auto_dismiss=True,
            background="",
            background_color=(0.02, 0.03, 0.04, 0.99),
        )
        root = CardBox(
            orientation="vertical",
            bg_color=C_BG_DEEP,
            border_color=C_TRANSPARENT,
            padding=0,
            spacing=0,
            radius_val=0,
        )

        header = CardBox(
            orientation="horizontal",
            bg_color=C_BG_DEEP,
            border_color=C_TRANSPARENT,
            radius_val=0,
            size_hint_y=None,
            height=dp(56),
            padding=[dp(8), dp(4), dp(12), dp(4)],
            spacing=dp(6),
        )
        btn_close = ModernButton(
            text="‹", font_size="24sp", btn_color=C_BG_DEEP,
            size_hint=(None, None), size=(dp(48), dp(48)),
            radius_val=dp(24), visual_inset=dp(4),
        )
        btn_close.bind(on_release=self.dismiss)
        self._header_loc_lbl = Label(
            text="",
            font_size="14sp",
            bold=True,
            color=C_TEXT,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            markup=False,
        )
        self._header_loc_lbl.bind(size=lambda w, v: setattr(w, "text_size", v))

        font_pill = CardBox(
            orientation="horizontal",
            bg_color=C_CARD,
            border_color=C_HAIRLINE,
            radius_val=dp(20),
            size_hint=(None, None),
            size=(dp(104), dp(48)),
            padding=[dp(4), dp(6)],
            spacing=dp(2),
            pos_hint={"center_y": 0.5},
        )
        btn_dec = ModernButton(
            text="A−", font_size="12sp", btn_color=C_CARD,
            size_hint=(1, 1), radius_val=dp(16),
        )
        btn_dec.bind(on_release=lambda *_: self._step_font(-1))
        font_sep = CardBox(
            bg_color=C_HAIRLINE, border_color=C_TRANSPARENT,
            radius_val=0, size_hint=(None, 0.6), width=dp(1),
            pos_hint={"center_y": 0.5},
        )
        btn_inc = ModernButton(
            text="A+", font_size="12sp", btn_color=C_CARD,
            size_hint=(1, 1), radius_val=dp(16),
        )
        btn_inc.bind(on_release=lambda *_: self._step_font(1))
        font_pill.add_widget(btn_dec)
        font_pill.add_widget(font_sep)
        font_pill.add_widget(btn_inc)

        header.add_widget(btn_close)
        header.add_widget(self._header_loc_lbl)
        header.add_widget(font_pill)
        root.add_widget(header)
        root.add_widget(CardBox(bg_color=C_HAIRLINE, border_color=C_TRANSPARENT, radius_val=0, size_hint_y=None, height=dp(1)))

        body_host = FloatLayout(size_hint=(1, 1))
        scroll = style_scrollview(ScrollView(
            do_scroll_x=False,
            scroll_type=["content", "bars"],
            size_hint=(1, 1),
            pos_hint={"x": 0, "y": 0},
        ))
        scroll_inner = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(14),
            padding=[dp(20), dp(18), dp(20), dp(32)],
        )
        scroll_inner.bind(minimum_height=scroll_inner.setter("height"))

        meta_hdr = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(6))
        meta_hdr.bind(minimum_height=meta_hdr.setter("height"))
        self._sub_lbl = Label(
            text="",
            font_size="11sp",
            bold=True,
            color=C_PRIMARY,
            size_hint_y=None,
            height=sp(18),
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            markup=False,
        )
        self._sub_lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
        self._title_lbl = FlowLabel(
            text="",
            font_size="19sp",
            bold=True,
            color=C_TEXT,
            width=max(dp(200), float(getattr(Window, "width", 0) or 0) - dp(40)),
        )
        meta_hdr.add_widget(self._sub_lbl)
        meta_hdr.add_widget(self._title_lbl)
        meta_hdr.add_widget(CardBox(bg_color=C_HAIRLINE, border_color=C_TRANSPARENT, radius_val=0, size_hint_y=None, height=dp(1)))
        scroll_inner.add_widget(meta_hdr)

        body_wrap = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(14),
        )
        body_wrap.bind(minimum_height=body_wrap.setter("height"))
        scroll_inner.add_widget(body_wrap)
        scroll.add_widget(scroll_inner)
        scroll.bind(scroll_y=self._on_scroll_y)
        body_host.add_widget(scroll)

        overlay = CardBox(
            orientation="vertical",
            bg_color=C_BG_DEEP,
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
            color=C_TEXT,
            width=dp(260),
        )
        loading_title.halign = "center"
        loading_sub = FlowLabel(
            text="Metin hazırlanıyor",
            font_size="12sp",
            color=C_MUTED,
            width=dp(260),
        )
        loading_sub.halign = "center"
        loading_bar = SmoothProgressBar(
            max_val=100.0,
            val=22.0,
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
        self._scroll = scroll
        self._body_wrap = body_wrap
        self._loading_overlay = overlay
        self._loading_title_lbl = loading_title
        self._loading_bar = loading_bar
        root.add_widget(body_host)

        root.add_widget(CardBox(bg_color=C_HAIRLINE, border_color=C_TRANSPARENT, radius_val=0, size_hint_y=None, height=dp(1)))
        footer = CardBox(
            orientation="horizontal",
            bg_color=C_CARD,
            border_color=C_TRANSPARENT,
            radius_val=0,
            size_hint_y=None,
            height=dp(60),
            padding=[dp(12), dp(6)],
            spacing=dp(8),
        )
        self._btn_read_mark = ModernButton(
            text="Okundu İşaretle", font_size="12sp", btn_color=C_SURFACE_CONTAINER,
            size_hint_y=None, height=dp(48), radius_val=dp(20), visual_inset=dp(4),
        )

        def _toggle(*_):
            if self._state is not None and callable(self._on_toggle_read):
                self._is_read = bool(self._on_toggle_read(self._state))
                self._sync_read_button()

        self._btn_read_mark.bind(on_release=_toggle)

        self._btn_epub = ModernButton(
            text="EPUB", font_size="12sp", btn_color=C_SURFACE_CONTAINER,
            size_hint=(None, None), size=(dp(72), dp(48)),
            radius_val=dp(20), visual_inset=dp(4),
        )
        self._btn_epub.bind(on_release=lambda *_: (
            self._on_open_external(self._state)
            if (self._state is not None and callable(self._on_open_external)) else None
        ))

        self._btn_next = ModernButton(
            text="Sonraki ›", font_size="12sp", btn_color=C_PRIMARY_CONTAINER,
            size_hint_y=None, height=dp(48), radius_val=dp(20), visual_inset=dp(4),
        )
        self._btn_next.bind(on_release=lambda *_: (
            self._on_next_chapter(self._state)
            if (self._state is not None and callable(self._on_next_chapter)) else None
        ))

        footer.add_widget(self._btn_read_mark)
        footer.add_widget(self._btn_epub)
        footer.add_widget(self._btn_next)
        root.add_widget(footer)
        popup.add_widget(root)

        def closed(*args):
            self._cancel_pending_jobs()
            if self._popup is popup:
                self._popup = None
                self._reset_view_refs()
            cancel_widget_animations(scroll)

        popup.bind(on_dismiss=closed)
        self._popup = popup
        popup.open(animation=False)
        if getattr(Window, "width", 0) > 0 and getattr(Window, "height", 0) > 0:
            try:
                popup.size = Window.size
                popup.do_layout()
                scroll.update_from_scroll()
                scroll_inner.do_layout()
            except Exception:
                pass

    def open_loading(self, *, header_loc: str = "", title: str = "", subtitle: str = "") -> int:
        """Open the reader shell immediately with a non-blocking loading overlay."""
        self._cancel_pending_jobs()
        self._ensure_popup()
        self._state = None
        self._is_read = False
        if self._header_loc_lbl is not None:
            self._header_loc_lbl.text = header_loc or ""
        if self._title_lbl is not None:
            self._title_lbl.text = title or ""
        if self._sub_lbl is not None:
            self._sub_lbl.text = subtitle or ""
        if self._body_wrap is not None:
            self._body_wrap.clear_widgets()
        self._body_labels = []
        self._body_lbl = None
        self._loading_lbl = None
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
    ):
        if expected_generation is not None and expected_generation != self._render_generation:
            return
        was_loading = self._is_loading and self._popup is not None
        self._cancel_pending_jobs()
        gen = self._render_generation
        self._ensure_popup()

        self._state = state
        self._is_read = bool(is_read)
        src = "WCT" if state.source_type == "wct" else "Syosetu"
        key_txt = state.chapter_key or state.chapter_id
        title = state.translated_chapter_title or state.chapter_title or state.chapter_id
        if self._header_loc_lbl is not None:
            self._header_loc_lbl.text = f"Arc {state.arc_number} · Bölüm {key_txt}"
        if self._title_lbl is not None:
            self._title_lbl.text = title
        if self._sub_lbl is not None:
            self._sub_lbl.text = f"BÖLÜM {key_txt} · {src.upper()} ÇEVİRİSİ"

        self._sync_read_button()
        if self._btn_read_mark is not None:
            self._btn_read_mark.disabled = False
        if self._btn_epub is not None:
            self._btn_epub.disabled = False
        if self._btn_next is not None:
            self._btn_next.disabled = not has_next

        if self._body_wrap is not None:
            self._body_wrap.clear_widgets()
        self._body_labels = []
        self._body_lbl = None
        self._loading_lbl = None

        blocks = list(prechunked_blocks) if prechunked_blocks is not None else _chunk_reader_blocks(state.translated_paragraphs)
        initial = blocks[:_INITIAL_BLOCK_BATCH]
        self._pending_blocks = blocks[_INITIAL_BLOCK_BATCH:]

        if was_loading:
            if self._loading_bar is not None:
                self._loading_bar.val = 75.0

            def _step_initial(dt, offset=0, expected_gen=gen):
                self._batch_ev = None
                if expected_gen != self._render_generation or self._popup is None:
                    return
                part = initial[offset:offset + _INITIAL_FRAME_CHUNK]
                if part:
                    self._append_blocks_preserve_scroll(part, preserve_scroll=False, measure_now=True)
                next_offset = offset + _INITIAL_FRAME_CHUNK
                if next_offset < len(initial):
                    if self._loading_bar is not None:
                        self._loading_bar.val = 90.0
                    self._batch_ev = Clock.schedule_once(
                        lambda _dt, nxt=next_offset, g=expected_gen: _step_initial(_dt, nxt, g),
                        0,
                    )
                    return

                def _reveal(_dt, g=expected_gen):
                    self._batch_ev = None
                    if g != self._render_generation or self._popup is None:
                        return
                    if self._scroll is not None:
                        self._scroll.scroll_y = 1.0
                        try:
                            self._scroll.update_from_scroll()
                        except Exception:
                            pass
                    self._set_loading_visible(False)
                    if self._should_load_more():
                        self._maybe_load_more()
                    elif self._pending_blocks:
                        self._schedule_idle_trickle(g)

                self._batch_ev = Clock.schedule_once(_reveal, 0)

            self._batch_ev = Clock.schedule_once(lambda dt: _step_initial(dt, 0, gen), 0)
            return

        self._append_blocks_preserve_scroll(initial, preserve_scroll=False, measure_now=True)
        if self._scroll is not None:
            self._scroll.scroll_y = 1.0
        self._set_loading_visible(False)
        if self._pending_blocks:
            def _initial_prefetch(dt, expected_gen=gen):
                self._scroll_load_ev = None
                if expected_gen != self._render_generation:
                    return
                if self._should_load_more():
                    self._maybe_load_more()
                elif self._pending_blocks:
                    self._schedule_idle_trickle(expected_gen)

            self._scroll_load_ev = Clock.schedule_once(_initial_prefetch, 0)

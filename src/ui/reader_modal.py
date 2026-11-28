"""Lightweight built-in dark-theme chapter reader modal backed by saved checkpoints.

Renders chapter text progressively in bounded-height FlowLabel blocks so long Re:Zero
chapters (300+ paragraphs) open immediately without freezing the UI thread and never
exceed Android OpenGL GL_MAX_TEXTURE_SIZE limits.
"""

from kivy.clock import Clock

from ..translator import is_separator_paragraph
from .widgets import (
    BoxLayout,
    CardBox,
    FlowLabel,
    Label,
    ModalView,
    ModernButton,
    ScrollView,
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

_MAX_BLOCK_CHARS = 900
_MAX_BLOCK_PARAGRAPHS = 5
_INITIAL_BLOCK_BATCH = 3
_PROGRESSIVE_BLOCK_BATCH = 2
_PROGRESSIVE_INTERVAL_S = 0.02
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
    """In-app dark-mode reader with font sizing, read marker, external EPUB, and next chapter."""

    def __init__(
        self,
        *,
        on_open_external=None,
        on_toggle_read=None,
        on_next_chapter=None,
    ):
        self._popup = None
        self._font_size = 15
        self._state = None
        self._is_read = False
        self._on_open_external = on_open_external
        self._on_toggle_read = on_toggle_read
        self._on_next_chapter = on_next_chapter
        self._body_wrap = None
        self._body_labels = []
        self._body_lbl = None  # Compatibility reference to first text block
        self._pending_blocks = []
        self._render_generation = 0
        self._batch_ev = None
        self._font_ev = None
        self._loading_lbl = None
        self._title_lbl = None
        self._sub_lbl = None
        self._header_loc_lbl = None
        self._scroll = None
        self._btn_read_mark = None
        self._btn_next = None

    @property
    def is_open(self) -> bool:
        return self._popup is not None

    def _cancel_pending_jobs(self):
        self._render_generation += 1
        self._pending_blocks = []
        if self._batch_ev is not None:
            self._batch_ev.cancel()
            self._batch_ev = None
        if self._font_ev is not None:
            self._font_ev.cancel()
            self._font_ev = None

    def dismiss(self, *args):
        self._cancel_pending_jobs()
        popup, self._popup = self._popup, None
        if popup is not None:
            popup.dismiss(animation=False)

    def _make_block_label(self, kind: str, text: str):
        lbl = FlowLabel(
            text=text,
            font_size=f"{self._font_size}sp",
            color=C_MUTED if kind == "sep" else C_TEXT,
        )
        lbl.halign = "center" if kind == "sep" else "left"
        lbl.line_height = 1.48
        return lbl

    def _append_blocks_preserve_scroll(self, chunk):
        if self._body_wrap is None:
            return
        scroll = self._scroll
        scroll_content = scroll.children[0] if (scroll is not None and scroll.children) else self._body_wrap
        dist_from_top = 0.0
        was_scrolled = False
        if scroll is not None and scroll_content is not None and scroll_content.height > scroll.height > 0:
            old_scrollable = scroll_content.height - scroll.height
            dist_from_top = max(0.0, (1.0 - float(scroll.scroll_y)) * old_scrollable)
            was_scrolled = dist_from_top > 1.0

        if self._loading_lbl is not None and self._loading_lbl.parent is self._body_wrap:
            self._body_wrap.remove_widget(self._loading_lbl)

        for kind, text in chunk:
            lbl = self._make_block_label(kind, text)
            self._body_wrap.add_widget(lbl)
            self._body_labels.append(lbl)
            if self._body_lbl is None and kind == "text":
                self._body_lbl = lbl

        if self._pending_blocks:
            if self._loading_lbl is None:
                self._loading_lbl = FlowLabel(
                    text="Bölümün devamı yükleniyor...",
                    font_size="12sp",
                    color=C_MUTED,
                )
                self._loading_lbl.halign = "center"
            self._body_wrap.add_widget(self._loading_lbl)
        else:
            self._loading_lbl = None

        if was_scrolled and scroll is not None and scroll_content is not None:
            def _restore_scroll(dt, target_dist=dist_from_top):
                if self._body_wrap is None or self._scroll is not scroll:
                    return
                content = scroll.children[0] if scroll.children else self._body_wrap
                new_scrollable = content.height - scroll.height
                if new_scrollable > 0:
                    scroll.scroll_y = max(0.0, min(1.0, 1.0 - (target_dist / new_scrollable)))
            Clock.schedule_once(_restore_scroll, 0)

    def _schedule_next_batch(self, gen: int):
        def _tick(dt, expected_gen=gen):
            self._batch_ev = None
            if expected_gen != self._render_generation or self._popup is None or not self._pending_blocks:
                return
            chunk = self._pending_blocks[:_PROGRESSIVE_BLOCK_BATCH]
            self._pending_blocks = self._pending_blocks[_PROGRESSIVE_BLOCK_BATCH:]
            self._append_blocks_preserve_scroll(chunk)
            if self._pending_blocks:
                self._schedule_next_batch(expected_gen)

        self._batch_ev = Clock.schedule_once(_tick, _PROGRESSIVE_INTERVAL_S)

    def _populate_blocks(self, state):
        if self._body_wrap is None:
            return
        self._cancel_pending_jobs()
        gen = self._render_generation
        self._body_wrap.clear_widgets()
        self._body_labels = []
        self._body_lbl = None
        self._loading_lbl = None
        blocks = _chunk_reader_blocks(state.translated_paragraphs)
        initial = blocks[:_INITIAL_BLOCK_BATCH]
        self._pending_blocks = blocks[_INITIAL_BLOCK_BATCH:]
        self._append_blocks_preserve_scroll(initial)
        if self._body_lbl is None and self._body_labels:
            self._body_lbl = self._body_labels[0]
        if self._pending_blocks:
            self._schedule_next_batch(gen)

    def _apply_state(self, state, *, is_read: bool = False, has_next: bool = False):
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
        self._populate_blocks(state)
        if self._scroll is not None:
            self._scroll.scroll_y = 1.0
        self._sync_read_button()
        if self._btn_next is not None:
            self._btn_next.disabled = not has_next

    def _sync_read_button(self):
        if self._btn_read_mark is None:
            return
        self._btn_read_mark.text = "✓ Okundu" if self._is_read else "Okundu İşaretle"
        self._btn_read_mark.btn_color = C_SUCCESS if self._is_read else C_SURFACE_CONTAINER

    def _step_font(self, delta: int):
        self._font_size = max(12, min(24, self._font_size + delta))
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

    def open(self, state, *, is_read: bool = False, has_next: bool = False):
        if self._popup is not None:
            self._apply_state(state, is_read=is_read, has_next=has_next)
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

        scroll = style_scrollview(ScrollView(do_scroll_x=False, scroll_type=["content", "bars"]))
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
        self._scroll = scroll
        self._body_wrap = body_wrap
        root.add_widget(scroll)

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

        btn_epub = ModernButton(
            text="EPUB", font_size="12sp", btn_color=C_SURFACE_CONTAINER,
            size_hint=(None, None), size=(dp(72), dp(48)),
            radius_val=dp(20), visual_inset=dp(4),
        )
        btn_epub.bind(on_release=lambda *_: (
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
        footer.add_widget(btn_epub)
        footer.add_widget(self._btn_next)
        root.add_widget(footer)
        popup.add_widget(root)

        def closed(*args):
            self._cancel_pending_jobs()
            if self._popup is popup:
                self._popup = None
                self._state = None
                self._body_labels = []
                self._body_lbl = None
                self._loading_lbl = None
                self._header_loc_lbl = None
            cancel_widget_animations(scroll)

        popup.bind(on_dismiss=closed)
        self._popup = popup
        self._apply_state(state, is_read=is_read, has_next=has_next)
        popup.open(animation=False)

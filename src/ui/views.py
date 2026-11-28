"""Six screen views. Widgets belong to each screen; actions target its controller."""
import math
import time
from kivy.clock import Clock
from kivy.uix.recyclegridlayout import RecycleGridLayout
from kivy.uix.stencilview import StencilView
from .widgets import (
    BoxLayout, Image, Label, GridLayout, ScrollView, ModalView, Screen, ScreenManager, NoTransition, Window,
    RecycleView, RecycleBoxLayout, dp, sp, CardBox, ModernButton, SelectorButton, ModernInput,
    SmoothProgressBar, StatusBadge, FlowLabel, Disclosure, cancel_widget_animations, style_scrollview,
    C_DANGER, C_MUTED, C_PRIMARY, C_SECONDARY, C_SUCCESS, C_SUCCESS_TEXT, C_TEXT, C_WARNING,
    C_CARD, C_SURFACE_LOW, C_INPUT_BG, C_HAIRLINE, C_TRANSPARENT,
)


class ViewAttribute:
    """Compatibility access for the layout's existing widget-facing handlers."""
    def __init__(self, screen, name, prepare=None):
        self.screen, self.name, self.prepare = screen, name, prepare

    def __get__(self, owner, owner_type=None):
        if owner is None:
            return self
        screen = getattr(owner, self.screen)
        if self.prepare:
            getattr(screen, self.prepare)()
        return getattr(screen, self.name)

    def __set__(self, owner, value):
        screen = getattr(owner, self.screen)
        if self.prepare:
            getattr(screen, self.prepare)()
        setattr(screen, self.name, value)


class ControllerScreen(Screen):
    def __init__(self, controller, **kwargs):
        super().__init__(**kwargs)
        self.controller = controller

    def on_leave(self, *args):
        cancel_widget_animations(self)


class TranslationView(ControllerScreen):
    def build_content(self):
        root = BoxLayout(orientation="vertical", spacing=dp(10), size_hint_y=None,
                         padding=[0, dp(4), 0, dp(16)])
        root.bind(minimum_height=root.setter('height'))

        def stack(card=True):
            cls = CardBox if card else BoxLayout
            box = cls(orientation='vertical', padding=[dp(14), dp(12)] if card else 0,
                      spacing=dp(8), size_hint_y=None)
            box.bind(minimum_height=box.setter('height'))
            return box

        def action(text, callback, color=C_SECONDARY, **extra):
            button = ModernButton(text=text, font_size='13sp', btn_color=color,
                                  size_hint_y=None, height=dp(48), **extra)
            button.bind(on_press=callback)
            return button

        self.resume_card = stack()
        self.resume_card.spacing = dp(4)
        self.resume_card.add_widget(FlowLabel(text='Kaldığın yer', font_size='12sp', color=C_MUTED))
        self.resume_info_lbl = FlowLabel(text='Kayıtlı ilerleme yok', font_size='13.5sp', color=C_MUTED)
        self.resume_card.add_widget(self.resume_info_lbl)
        self.btn_load_next = action('Sonrakini Seç (1)', self.controller._on_apply_smart_next_chapter,
                                    visual_inset=dp(4), radius_val=dp(12))
        self.resume_card.add_widget(self.btn_load_next)
        root.add_widget(self.resume_card)

        config_card = stack()
        config_card.add_widget(FlowLabel(text='Çeviri kaynağı', font_size='12sp', color=C_MUTED))
        src_btn_h = dp(8) + sp(40)
        src_row = CardBox(orientation='horizontal', bg_color=C_INPUT_BG, border_color=C_HAIRLINE,
                          radius_val=dp(14), padding=dp(4), spacing=dp(4),
                          size_hint_y=None, height=src_btn_h + dp(8))
        self.btn_src_wct = action('WCT\nİngilizce', lambda _: self.controller.set_source('wct'),
                                  C_PRIMARY, radius_val=dp(10))
        self.btn_src_syo = action('Syosetu\nJaponca', lambda _: self.controller.set_source('syosetu'),
                                  C_INPUT_BG, radius_val=dp(10))
        for button in (self.btn_src_wct, self.btn_src_syo):
            button.height = src_btn_h
            button.font_size = '12sp'
            button.halign = 'center'
            button.valign = 'middle'
            button.bind(size=lambda w, s: setattr(w, 'text_size', (max(1, s[0] - dp(8)), s[1])))
            src_row.add_widget(button)
        config_card.add_widget(src_row)

        # Full-width rows keep the stepper targets and exact chapter keys usable
        # at 360 dp and large system text, without shrinking the type.
        config_card.add_widget(FlowLabel(text='Hedef Arc', font_size='12sp', color=C_MUTED))
        arc_row = BoxLayout(spacing=dp(8), size_hint_y=None, height=dp(50))
        self.btn_arc_minus = action('−', lambda _: self.controller._step_arc(-1), radius_val=dp(12))
        self.btn_arc_plus = action('+', lambda _: self.controller._step_arc(1), radius_val=dp(12))
        for button in (self.btn_arc_minus, self.btn_arc_plus):
            button.size_hint_x = None
            button.width = dp(50)
            button.height = dp(50)
            button.font_size = '17sp'
        self.arc_input = ModernInput(text='7', input_filter='int', halign='center')
        self.arc_input.ti.bind(text=lambda *_: (
            self.controller.queue_resume_refresh(),
            self.controller._update_start_button_summary(),
        ))
        arc_row.add_widget(self.btn_arc_minus)
        arc_row.add_widget(self.arc_input)
        arc_row.add_widget(self.btn_arc_plus)
        config_card.add_widget(arc_row)
        config_card.add_widget(FlowLabel(text='Bölüm veya aralık · 0, 11.5, 75B, 1-5',
                                        color=C_MUTED, font_size='12sp'))
        self.range_input = ModernInput(text='1', hint_text='Bölüm veya aralık',
                                      clearable=True, size_hint_y=None, height=dp(50))
        self.range_input.ti.bind(text=lambda *_: self.controller._update_start_button_summary())
        config_card.add_widget(self.range_input)
        root.add_widget(config_card)

        self.start_btn = action('Çeviriyi Başlat', self.controller.start_translation, C_PRIMARY,
                                radius_val=dp(16))
        self.start_btn.font_size = '14.5sp'
        self.start_btn.height = dp(54)

        self.progress_card = progress_card = stack()
        progress_card.padding = [dp(14), dp(10)]
        progress_card.spacing = dp(6)
        self.status_badge = StatusBadge(text='HAZIR', size_hint=(None, None),
                                       size=(max(dp(104), sp(92)), max(dp(26), sp(24))),
                                       badge_color=C_SECONDARY)
        self.status_badge.font_size = '10.5sp'
        progress_card.add_widget(self.status_badge)
        self.status_label = FlowLabel(text='Kaynak ve bölüm seçip başlayabilirsiniz.', font_size='13.5sp')
        progress_card.add_widget(self.status_label)
        self.progress_bar = SmoothProgressBar(size_hint_y=None, height=dp(6))
        progress_card.add_widget(self.progress_bar)
        self.progress_detail_label = FlowLabel(text='Henüz paragraf ilerlemesi yok.',
                                              font_size='11.5sp', color=C_MUTED)
        progress_card.add_widget(self.progress_detail_label)
        root.add_widget(progress_card)

        self.mini_log_label = FlowLabel(text='> EMT Translator hazır.\n', color=C_MUTED, font_size='12sp')
        self.mini_log_scroll = _top_aligned_log_scroll(self.mini_log_label, dp(160))
        log_panel = stack(card=False)
        log_panel.add_widget(_row(
            _button('Kopyala', self.controller._copy_logs_to_clipboard),
            _button('Temizle', self.controller._clear_logs),
        ))
        log_panel.add_widget(self.mini_log_scroll)
        self.log_disclosure = Disclosure('İşlem ayrıntıları', log_panel)
        root.add_widget(self.log_disclosure)

        operations = stack(card=False)
        operations.add_widget(FlowLabel(text='Sıfırlama kayıtlı çevirileri siler. EPUB dosyaları korunur.',
                                       font_size='12sp', color=C_MUTED))
        self.reset_cp_btn = action('Seçili Aralığı Sıfırla', self.controller.clear_selected_checkpoints,
                                   C_WARNING)
        self.reset_all_btn = action('Tüm Bölümleri Sıfırla', self.controller.clear_all_checkpoints,
                                    C_DANGER)
        operations.add_widget(self.reset_cp_btn)
        operations.add_widget(self.reset_all_btn)
        self.operations_disclosure = Disclosure('Bölüm işlemleri', operations)
        root.add_widget(self.operations_disclosure)

        self.viewport = style_scrollview(ScrollView(do_scroll_x=False))
        self.viewport.add_widget(root)
        frame = BoxLayout(orientation='vertical', spacing=dp(8))
        frame.add_widget(self.viewport)
        frame.add_widget(self.start_btn)
        self.add_widget(frame)

    def show_progress(self, dt=0):
        self.viewport.scroll_to(self.progress_card, padding=dp(8), animate=False)


def _stack(*, card=False):
    box = (CardBox if card else BoxLayout)(orientation='vertical', size_hint_y=None,
        padding=[dp(14), dp(12)] if card else 0, spacing=dp(8))
    box.bind(minimum_height=box.setter('height'))
    return box


def _button(text, callback, color=C_SECONDARY, *, button_class=ModernButton, **kwargs):
    button = button_class(text=text, font_size='13sp', btn_color=color,halign='center',valign='middle',
                          size_hint_y=None, height=dp(16)+sp(32), **kwargs)
    padding = dp(30) if isinstance(button, SelectorButton) else dp(12)
    button.bind(size=lambda widget, size: setattr(widget, 'text_size', (max(1,size[0]-padding), size[1])))
    button.bind(on_press=callback)
    return button


def _row(*widgets):
    row = BoxLayout(spacing=dp(6), size_hint_y=None, height=dp(16)+sp(32))
    for widget in widgets:
        row.add_widget(widget)
    return row


def _viewport(content):
    viewport = style_scrollview(ScrollView(do_scroll_x=False))
    viewport.add_widget(content)
    return viewport


def _top_aligned_log_scroll(label, height):
    """Wrap a FlowLabel inside a ScrollView so short text aligns to the top without clipping."""
    scroll = style_scrollview(ScrollView(size_hint_y=None, height=height, do_scroll_x=False))
    wrapper = BoxLayout(orientation='vertical', size_hint_y=None, padding=[dp(4), dp(6), dp(4), dp(8)])
    spacer = BoxLayout()
    wrapper.add_widget(label)
    wrapper.add_widget(spacer)

    def sync_height(*args):
        content_h = label.height + dp(14)
        wrapper.height = max(scroll.height, content_h)
        spacer.size_hint_y = 1 if content_h < scroll.height else None
        if content_h >= scroll.height:
            spacer.height = 0

    label.bind(height=sync_height)
    scroll.bind(height=sync_height)
    sync_height()
    scroll.add_widget(wrapper)
    return scroll


def _fit_popup(popup, content, *fixed):
    """Size a modal to its contents including card padding/spacing so bottom buttons never clip."""
    popup.size_hint_y = None
    # CardBox padding(16*2=32) + spacing(10 * (fixed_count + 1)) + safe buffer(28)
    overhead = dp(32) + dp(10) * (len(fixed) + 1) + dp(28)

    def fit(*args):
        fixed_h = sum(w.height for w in fixed)
        needed = content.height + fixed_h + overhead
        popup.height = min(Window.height * .84, max(dp(180), needed))

    content.bind(height=fit)
    for widget in fixed:
        widget.bind(height=fit)
    Window.bind(size=fit)
    ev = Clock.schedule_once(fit, 0)

    def cleanup(*args):
        ev.cancel()
        Window.unbind(size=fit)
        content.unbind(height=fit)
        for widget in fixed:
            widget.unbind(height=fit)

    popup.bind(on_dismiss=cleanup)
    fit()


def _format_arc_choice_label(arc: int, title: str) -> str:
    clean = str(title or '').strip()
    prefix = f'Arc {arc}'
    if not clean:
        return prefix
    if clean.lower().startswith(prefix.lower()):
        return clean
    return f'{prefix}: {clean}'


class TOCView(ControllerScreen):
    def build_content(self):
        self._popup = None
        self._filter = 'all'
        root = BoxLayout(orientation='vertical', spacing=dp(6))
        self.btn_toc_wct = _button('WCT · İngilizce', lambda _: self.controller._set_toc_source('wct'), C_PRIMARY)
        self.btn_toc_syo = _button('Syosetu · Japonca', lambda _: self.controller._set_toc_source('syosetu'))
        self.source_select = _button('WCT', lambda _: self.show_sources(), button_class=SelectorButton)
        self.source_select.size_hint_x = .45
        self.toc_arc_lbl = _button('Arc 7', lambda _: self.show_arcs(), button_class=SelectorButton)
        self.toc_arc_lbl.size_hint_x = .55
        selectors = _row(self.source_select, self.toc_arc_lbl)
        root.add_widget(selectors)
        self.toc_arc_title_lbl = FlowLabel(text='', color=C_MUTED, font_size='11sp')
        root.add_widget(self.toc_arc_title_lbl)
        heading = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(4))
        title = Label(text='Bölüm Listesi', font_size='16sp', bold=True, color=C_TEXT,
                      halign='left', valign='middle', markup=False)
        title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        self.total_label = Label(text='0 bölüm', font_size='11sp', color=C_MUTED,
                                 size_hint_x=None, width=dp(70), markup=False)
        self.total_label.bind(texture_size=lambda widget, size: setattr(
            widget, 'width', max(dp(70), size[0] + dp(8))))
        menu = ModernButton(text='⋮', font_size='22sp', btn_color=C_CARD,
                             size_hint_x=None, width=dp(48), visual_inset=dp(6))
        menu.bind(on_release=lambda *_: self.show_operations())
        heading.add_widget(title)
        heading.add_widget(self.total_label)
        heading.add_widget(menu)
        root.add_widget(heading)

        self._toc_tools_box = BoxLayout(orientation='horizontal', spacing=dp(6), size_hint_y=None, height=dp(48))
        self.toc_search_input = ModernInput(
            hint_text='Bölüm no veya başlık ara',
            clearable=True,
            size_hint_y=None,
            height=dp(48),
        )
        self.toc_search_input.ti.bind(text=lambda *_: self.controller.queue_toc_filter())
        self.btn_toc_filter = ModernButton(
            text='Tümü',
            font_size='11.5sp',
            btn_color=C_SECONDARY,
            size_hint=(None, None),
            size=(dp(82), dp(48)),
            radius_val=dp(12),
            visual_inset=dp(6),
        )
        self.btn_toc_filter.bind(on_release=lambda *_: self.cycle_filter())
        self.btn_toc_jump = ModernButton(
            text='Sona', font_size='11.5sp', btn_color=C_SECONDARY,
            size_hint=(None, None), size=(dp(56), dp(48)), radius_val=dp(12), visual_inset=dp(6),
        )
        self.btn_toc_jump.bind(on_release=lambda *_: self.controller._on_toc_jump_latest())
        self._toc_tools_box.add_widget(self.toc_search_input)
        self._toc_tools_box.add_widget(self.btn_toc_filter)
        self._toc_tools_box.add_widget(self.btn_toc_jump)
        root.add_widget(self._toc_tools_box)

        self._toc_root = root
        self._empty_box = CardBox(orientation='vertical', padding=dp(16), spacing=dp(10), size_hint_y=None)
        self._empty_box.bind(minimum_height=self._empty_box.setter('height'))
        self._empty_box.add_widget(FlowLabel(
            text='Bu Arc için kayıtlı bölüm listesi yok.',
            font_size='13.5sp', color=C_TEXT))
        self._empty_box.add_widget(FlowLabel(
            text='Kaynaktan güncel listeyi çekerek bölümleri görüntüleyebilirsiniz.',
            font_size='12sp', color=C_MUTED))
        self.btn_toc_empty_fetch = _button('Listeyi Çek', self.controller._on_fetch_toc_pressed, C_PRIMARY)
        self._empty_box.add_widget(self.btn_toc_empty_fetch)
        self.toc_rv = style_scrollview(RecycleView(do_scroll_x=False, scroll_type=['content', 'bars']))
        self.toc_layout = RecycleBoxLayout(default_size=(None,dp(20)+sp(48)),
            default_size_hint=(1,None),size_hint_y=None,orientation='vertical',spacing=dp(6),
            padding=[0, dp(2), 0, dp(12)])
        self.toc_layout.bind(minimum_height=self.toc_layout.setter('height'))
        self.toc_rv.add_widget(self.toc_layout)
        self.toc_rv.viewclass='TOCRecycleRow'
        root.add_widget(self.toc_rv)
        self.operations = Disclosure('Liste işlemleri', self._build_operations)
        # The list is the only vertical viewport. Operations live in a modal.
        self.viewport = self.toc_rv
        self.add_widget(root)
        self.bind(height=self._fit_toc_space)
        self._fit_toc_space()

    def _fit_toc_space(self, *args):
        """Compact height viewports prioritize visible chapter rows over filter controls."""
        compact = self.height > 0 and self.height < dp(560)
        if compact and self._toc_tools_box.parent is self._toc_root:
            self._toc_root.remove_widget(self._toc_tools_box)
        elif not compact and self._toc_tools_box.parent is None:
            # Place directly above toc_rv (or empty_box)
            insert_idx = 1 if self._empty_box.parent is None else 2
            self._toc_root.add_widget(self._toc_tools_box, index=min(insert_idx, len(self._toc_root.children)))

    def cycle_filter(self):
        order = ('all', 'done', 'pending')
        nxt = order[(order.index(self._filter) + 1) % len(order)] if self._filter in order else 'all'
        self.set_filter(nxt)

    def set_filter(self, name: str):
        self._filter = name
        labels = {'all': 'Tümü', 'done': 'Çevrildi', 'pending': 'Bekliyor'}
        self.btn_toc_filter.text = labels.get(name, 'Tümü')
        self.btn_toc_filter.btn_color = C_PRIMARY if name != 'all' else C_SECONDARY
        self.controller.queue_toc_filter()

    def update_catalog_summary(self, arc_title, total, untranslated, *, done_count=None):
        self.source_select.text = 'WCT' if self.controller.toc_selected_source == 'wct' else 'Syosetu'
        self.toc_arc_lbl.text = f'Arc {self.controller.toc_selected_arc}'
        self.toc_arc_title_lbl.text = arc_title
        self.total_label.text = f'{total} bölüm'
        if total == 0 and self._empty_box.parent is None:
            self._toc_root.add_widget(self._empty_box, index=1)
        elif total > 0 and self._empty_box.parent is self._toc_root:
            self._toc_root.remove_widget(self._empty_box)

    def dismiss_actions(self, *args):
        popup, self._popup = self._popup, None
        if popup is not None:
            popup.dismiss(animation=False)

    def on_leave(self, *args):
        self.dismiss_actions()
        super().on_leave(*args)

    def _show_panel(self, title, content):
        self.dismiss_actions()
        popup = ModalView(size_hint=(.92, .78), auto_dismiss=True,
                          background='', background_color=(0, 0, 0, 0.65))
        card = CardBox(orientation='vertical', padding=dp(16), spacing=dp(10), radius_val=dp(20))
        title_label = FlowLabel(text=title, font_size='17sp', bold=True)
        card.add_widget(title_label)
        scroll = style_scrollview(ScrollView(do_scroll_x=False))
        if content.parent is not None:
            content.parent.remove_widget(content)
        scroll.add_widget(content)
        card.add_widget(scroll)
        close = _button('Kapat', self.dismiss_actions)
        card.add_widget(close)
        popup.add_widget(card)
        _fit_popup(popup, content, title_label, close)
        def closed(*args):
            if self._popup is popup:
                self._popup = None
            cancel_widget_animations(scroll)
            if content.parent is scroll:
                scroll.remove_widget(content)
        popup.bind(on_dismiss=closed)
        self._popup = popup
        popup.open(animation=False)

    def show_sources(self):
        content = _stack()
        for button in (self.btn_toc_wct, self.btn_toc_syo):
            if button.parent is not None:
                button.parent.remove_widget(button)
            content.add_widget(button)
        self._show_panel('Kaynak seç', content)

    def show_arcs(self):
        content = _stack()
        manager = self.controller.services.get_toc_manager()
        arcs = manager.get_available_arcs(self.controller.toc_selected_source)
        for arc in arcs:
            text = _format_arc_choice_label(arc, manager.get_arc_title_tr(arc))
            color = C_PRIMARY if arc == self.controller.toc_selected_arc else C_SECONDARY
            def choose(_, arc=arc):
                self.controller._step_toc_arc(arc - self.controller.toc_selected_arc)
                self.dismiss_actions()
            content.add_widget(_button(text, choose, color))
        self._show_panel('Arc seç', content)

    def show_operations(self):
        self._show_panel('Liste işlemleri', self.ensure_operations_content())

    def show_chapter_actions(self, key, done, title, original, callback, *, context=None):
        # Snapshot everything before opening: the row may be recycled meanwhile.
        content = _stack()
        arc, source_id = context or (self.controller.toc_selected_arc, self.controller.toc_selected_source)
        source = 'WCT' if source_id == 'wct' else 'Syosetu'
        content.add_widget(FlowLabel(text=f'{source} · Arc {arc} · Bölüm {key}',
                                     font_size='12sp', color=C_MUTED))
        content.add_widget(FlowLabel(text=title, font_size='16sp', bold=True))
        content.add_widget(FlowLabel(text=original, font_size='12sp', color=C_MUTED))
        def perform(_):
            self.dismiss_actions()
            if callback is not None:
                callback(key, done)
        content.add_widget(_button('Oku' if done else 'Çeviri İçin Seç', perform, C_SUCCESS if done else C_PRIMARY))
        self._show_panel('Bölüm işlemleri', content)

    def ensure_operations_content(self):
        return self.operations.content

    def _build_operations(self):
        operations = _stack()
        self.btn_toc_fetch = _button('Listeyi Çek / Güncelle', self.controller._on_fetch_toc_pressed, C_PRIMARY)
        self.btn_toc_translate = _button('Başlıkları Türkçeye Çevir (API)', self.controller._on_translate_toc_titles_pressed, C_SECONDARY)
        operations.add_widget(FlowLabel(text='Listeyi çekmek ücretsizdir. Başlık çevirisi API kotası kullanır.', font_size='12sp', color=C_MUTED))
        operations.add_widget(self.btn_toc_fetch)
        operations.add_widget(self.btn_toc_translate)
        return operations


class LibraryView(ControllerScreen):
    def build_content(self):
        self._entries = []
        self._filter = 'all'
        self._popup = None
        self._built = False

    def _ensure_content(self):
        if self._built:
            return
        self._built = True
        root = BoxLayout(orientation='vertical', spacing=dp(8))
        heading = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        lib_title = Label(text='Kütüphane', font_size='18sp', bold=True, color=C_TEXT,
                          halign='left', valign='middle', markup=False)
        lib_title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        heading.add_widget(lib_title)
        self.tools_button = ModernButton(text='⋮', font_size='22sp', btn_color=C_CARD,
                                         size_hint_x=None, width=dp(48), visual_inset=dp(6))
        self.tools_button.bind(on_release=lambda *_: self.show_tools())
        heading.add_widget(self.tools_button)
        root.add_widget(heading)
        self._lib_summary_label = FlowLabel(text='Kütüphaneyi açarak kayıtları yükleyin.',
                                           font_size='11.5sp', color=C_MUTED)
        root.add_widget(self.lib_summary_label)
        self.search_input = ModernInput(hint_text='Başlık, Arc, bölüm veya kaynak ara',
                                         clearable=True,
                                         size_hint_y=None, height=dp(48))
        self.search_input.ti.bind(text=lambda *_: self.controller.queue_library_filter())
        root.add_widget(self.search_input)
        filters = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        self.filter_buttons = {}
        for name, title in (('all', 'Tümü'), ('completed', 'Tamam'), ('incomplete', 'Yarım')):
            button = ModernButton(text=title, font_size='12sp',
                                  btn_color=C_PRIMARY if name == 'all' else C_SECONDARY,
                                  radius_val=dp(18), visual_inset=dp(5))
            button.bind(on_press=lambda _, name=name: self.set_filter(name))
            filters.add_widget(button)
            self.filter_buttons[name] = button
        root.add_widget(filters)
        self.empty_label = FlowLabel(text='', color=C_MUTED)
        root.add_widget(self.empty_label)
        self._library_rv = style_scrollview(RecycleView(do_scroll_x=False))
        self.list_layout = RecycleBoxLayout(default_size=(None, dp(32) + sp(64)),
            default_size_hint=(1, None), size_hint_y=None, orientation='vertical',
            spacing=dp(6), padding=[0, dp(4), 0, dp(12)])
        self.list_layout.bind(minimum_height=self.list_layout.setter('height'))
        self.library_rv.add_widget(self.list_layout)
        self.library_rv.viewclass = 'LibraryRecycleRow'
        root.add_widget(self.library_rv)
        self._btn_lib_clear_all = ModernButton(text='Tümünü Sil', font_size='13sp',
            btn_color=C_DANGER, size_hint_y=None, height=dp(52))
        self.btn_lib_clear_all.bind(on_press=self.controller.clear_all_checkpoints)
        self._content_root = root
        self._heading = heading
        self.add_widget(root)
        self.bind(height=self._fit_search_space)
        self._fit_search_space()
        self.apply_filters(reset_scroll=False)

    def _fit_search_space(self, *args):
        """Keep search and filters reachable in a short keyboard viewport."""
        root = self._content_root
        compact = self.height < dp(240)
        if compact:
            for widget in (self._heading, self._lib_summary_label, self.empty_label):
                if widget.parent is root:
                    root.remove_widget(widget)
        else:
            if self.empty_label.parent is None:
                root.add_widget(self.empty_label, index=1)
            for widget in (self._lib_summary_label, self._heading):
                if widget.parent is None:
                    root.add_widget(widget, index=len(root.children))

    @property
    def lib_summary_label(self):
        self._ensure_content()
        return self._lib_summary_label

    @property
    def library_rv(self):
        self._ensure_content()
        return self._library_rv

    @property
    def btn_lib_clear_all(self):
        self._ensure_content()
        return self._btn_lib_clear_all

    def on_pre_enter(self, *args):
        self._ensure_content()

    def set_records(self, entries):
        self._entries = entries
        if self._built:
            self.apply_filters(reset_scroll=False)

    def set_filter(self, name):
        self._filter = name
        for key, button in self.filter_buttons.items():
            button.btn_color = C_PRIMARY if name == key else C_SECONDARY
        self.controller.queue_library_filter()

    def apply_filters(self, dt=0, *, reset_scroll=True):
        if not self._built:
            return
        from .library import filter_entries
        visible = filter_entries(self._entries, self.search_input.text, self._filter)
        total = len(self._entries)
        completed = sum(entry.complete for entry in self._entries)
        self.library_rv.data = [entry.data for entry in visible]
        self.filter_buttons['all'].text = f'Tümü ({total})'
        self.filter_buttons['completed'].text = f'Tamam ({completed})'
        self.filter_buttons['incomplete'].text = f'Yarım ({total - completed})'
        self.lib_summary_label.text = (
            f'Gösterilen {len(visible)} / {total} kayıt' if self.search_input.text.strip()
            else f'Toplam {total} kayıt · Tamam {completed} · Yarım {total - completed}'
        )
        self.empty_label.text = ('' if visible else 'Eşleşen bölüm yok.' if total
                                 else 'Henüz geçerli bir bölüm kaydı yok.')
        if reset_scroll:
            self.library_rv.scroll_y = 1

    def dismiss_actions(self, *args):
        popup, self._popup = self._popup, None
        if popup is not None:
            popup.dismiss(animation=False)

    def on_leave(self, *args):
        self.dismiss_actions()
        super().on_leave(*args)

    def _open_popup(self, text, buttons, *, on_dismiss=None, close_label='Kapat'):
        self.dismiss_actions()
        popup = ModalView(size_hint=(.92, .85), background='', background_color=(0, 0, 0, 0.65))
        card = CardBox(orientation='vertical', padding=dp(16), spacing=dp(10), radius_val=dp(20))
        scroll = style_scrollview(ScrollView(do_scroll_x=False))
        body = FlowLabel(text=text, font_size='14sp')
        scroll.add_widget(body)
        card.add_widget(scroll)
        actions = BoxLayout(orientation='vertical', size_hint_y=None, spacing=dp(8))
        actions.bind(minimum_height=actions.setter('height'))
        for button in buttons:
            if button.parent is not None: button.parent.remove_widget(button)
            actions.add_widget(button)
        cancel = ModernButton(text=close_label, font_size='13sp', btn_color=C_SECONDARY,
                              size_hint_y=None, height=dp(52))
        cancel.bind(on_press=self.dismiss_actions)
        actions.add_widget(cancel)
        card.add_widget(actions)
        popup.add_widget(card)
        _fit_popup(popup, body, actions)
        def closed(*args):
            if self._popup is popup: self._popup = None
            # ScrollView's delayed scrollbar fade can otherwise retain a closed
            # dialog. Cancel only this dialog's trigger and animations.
            cancel_widget_animations(scroll)
            for button in buttons:
                if button.parent is actions: actions.remove_widget(button)
            if on_dismiss is not None: on_dismiss()
        popup.bind(on_dismiss=closed)
        self._popup = popup
        popup.open(animation=False)
        return popup

    def _choice(self, title, callback, color=C_SECONDARY, disabled=False):
        button = ModernButton(text=title, btn_color=color, disabled=disabled,
                              font_size='13sp', size_hint_y=None, height=dp(52))
        def choose(*args):
            popup = self._popup
            if popup is None or button.parent is None: return
            self.dismiss_actions()
            callback()
        button.bind(on_press=choose)
        return button

    def show_actions(self, summary, choose, *, is_read: bool = False):
        src_lbl = 'WCT' if summary.source_type == 'wct' else 'Syosetu'
        identity = f'{src_lbl} · Arc {summary.arc_number} · Bölüm {summary.chapter_key}'
        text = identity + '\n\n' + (summary.translated_chapter_title or summary.chapter_title or summary.chapter_id)
        buttons = [
            self._choice('Hızlı Oku (Uygulama İçi)', lambda: choose('reader'), C_PRIMARY, not summary.is_complete),
            self._choice('Oku', lambda: choose('read'), C_SUCCESS, not summary.is_complete),
            self._choice('EPUB Paylaş', lambda: choose('share'), C_SECONDARY, not summary.is_complete),
            self._choice('Okunmadı Yap' if is_read else 'Okundu İşaretle', lambda: choose('toggle_read')),
            self._choice('Çeviri İçin Seç', lambda: choose('select')),
            self._choice('Kaydı Sil…', lambda: choose('delete'), C_DANGER),
        ]
        self._open_popup(text, buttons, close_label='Kapat')

    def show_delete_confirmation(self, summary, confirm):
        src_lbl = 'WCT' if summary.source_type == 'wct' else 'Syosetu'
        text = (f'{src_lbl} · Arc {summary.arc_number} · Bölüm {summary.chapter_key}\n\n'
                f'{summary.translated_chapter_title or summary.chapter_title or summary.chapter_id}\n\n'
                'Bu kaydın çevirisi ve yedekleri silinsin mi? EPUB dosyası korunur.')
        self._open_popup(text, [self._choice('Kaydı Sil', confirm, C_DANGER)], close_label='Vazgeç')

    def show_tools(self):
        omnibus = self._choice("Arc'ı Tek EPUB Yap (Omnibus)", self.controller._on_open_omnibus_picker, C_PRIMARY)
        refresh = self._choice('Listeyi Yenile', self.controller.refresh_library_list)
        self._open_popup('Kütüphane işlemleri\n\nTümünü Sil, iki kaynağın bütün Arc kayıtlarını kapsar. '
                         'Silme onayı için 4 saniye içinde yeniden basılır.',
                         [omnibus, refresh, self.btn_lib_clear_all],
                         on_dismiss=self.controller.cancel_all_reset_confirmation)

    def show_omnibus_groups(self, groups, on_select):
        if not groups:
            self._open_popup('Birleştirilecek tamamlanmış bölüm bulunamadı.', [])
            return
        buttons = []
        for src, arc, count in groups:
            src_lbl = 'WCT' if src == 'wct' else 'Syosetu'
            buttons.append(self._choice(
                f'{src_lbl} · Arc {arc} ({count} bölüm)',
                lambda s=src, a=arc: on_select(s, a),
                C_PRIMARY,
            ))
        self._open_popup(
            "Tek EPUB (Omnibus) oluşturmak istediğiniz Arc'ı seçin.\n"
            "Galeri önbelleğinde kapak varsa otomatik eklenir.",
            buttons,
        )

class ModelsGlossaryView(ControllerScreen):
    """Tam liste RecycleView tabanlı Sözlük sekmesi (Model Sıralaması Ayarlar'a taşındı)."""

    def on_leave(self, *args):
        self.dismiss_actions()
        super().on_leave(*args)

    def dismiss_actions(self, *args):
        popup, self._popup = getattr(self, '_popup', None), None
        if popup is not None:
            popup.dismiss(animation=False)

    def show_tools(self):
        self.dismiss_actions()
        popup = ModalView(size_hint=(.92, .78), auto_dismiss=True,
                          background='', background_color=(0, 0, 0, 0.65))
        card = CardBox(orientation='vertical', padding=dp(16), spacing=dp(10), radius_val=dp(20))
        title_label = FlowLabel(text='Sözlük yedekleme', font_size='16sp', bold=True)
        card.add_widget(title_label)
        scroll = style_scrollview(ScrollView(do_scroll_x=False))
        content = _stack()
        content.add_widget(FlowLabel(
            text='Özel terimlerinizi JSON dosyası olarak dışa aktarabilir veya başka cihazdan içe aktarabilirsiniz.',
            font_size='12sp', color=C_MUTED,
        ))

        def do_export(_):
            self.dismiss_actions()
            self.controller._on_export_glossary_backup()

        def do_import(_):
            self.dismiss_actions()
            self.controller._on_import_glossary_backup()

        content.add_widget(_button('Özel Terimleri Dışa Aktar (JSON)', do_export, C_PRIMARY))
        content.add_widget(_button('Yedekten İçe Aktar (Birleştir)', do_import, C_SECONDARY))
        scroll.add_widget(content)
        card.add_widget(scroll)
        close = _button('Kapat', self.dismiss_actions)
        card.add_widget(close)
        popup.add_widget(card)
        _fit_popup(popup, content, title_label, close)

        def closed(*args):
            if self._popup is popup:
                self._popup = None
            cancel_widget_animations(scroll)

        popup.bind(on_dismiss=closed)
        self._popup = popup
        popup.open(animation=False)

    def build_content(self):
        self._popup = None
        self._filter = 'all'
        root = BoxLayout(orientation='vertical', spacing=dp(6))
        heading = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        title = Label(text='Sözlük', font_size='18sp', bold=True, color=C_TEXT,
                      halign='left', valign='middle', markup=False)
        title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        btn_tools = ModernButton(text='⋮', font_size='22sp', btn_color=C_CARD,
                                 size_hint_x=None, width=dp(48), visual_inset=dp(6))
        btn_tools.bind(on_release=lambda *_: self.show_tools())
        heading.add_widget(title)
        heading.add_widget(btn_tools)
        root.add_widget(heading)

        self.gl_search_input = ModernInput(
            hint_text='JP/EN veya Türkçe terim ara',
            clearable=True,
            size_hint_y=None,
            height=dp(48),
            on_text_validate=lambda _: self.controller.refresh_glossary_list(),
        )
        self.gl_search_input.ti.bind(text=self.controller._on_glossary_search_typing)
        root.add_widget(self.gl_search_input)

        filters = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
        self.gl_filter_buttons = {}
        for name, label_txt in (('all', 'Tümü'), ('custom', 'Özel'), ('base', 'Yerleşik')):
            btn = ModernButton(
                text=label_txt,
                font_size='12sp',
                btn_color=C_PRIMARY if name == 'all' else C_SECONDARY,
                radius_val=dp(16),
                visual_inset=dp(6),
            )
            btn.bind(on_release=lambda _, n=name: self.set_filter(n))
            filters.add_widget(btn)
            self.gl_filter_buttons[name] = btn
        root.add_widget(filters)

        self.gl_status_lbl = FlowLabel(text='Sözlük hazır.', font_size='12sp', color=C_MUTED)
        root.add_widget(self.gl_status_lbl)

        self.add_term = Disclosure('Özel terim ekle', self._build_add_term)
        root.add_widget(self.add_term)

        self.gl_rv = style_scrollview(RecycleView(do_scroll_x=False, scroll_type=['content', 'bars']))
        self.gl_layout = RecycleBoxLayout(
            default_size=(None, dp(60)),
            default_size_hint=(1, None),
            size_hint_y=None,
            orientation='vertical',
            spacing=dp(6),
            padding=[0, dp(2), 0, dp(12)],
        )
        self.gl_layout.bind(minimum_height=self.gl_layout.setter('height'))
        self.gl_rv.add_widget(self.gl_layout)
        self.gl_rv.viewclass = 'GlossaryRecycleRow'
        root.add_widget(self.gl_rv)
        self._glossary_root = root
        self._glossary_heading = heading
        self._glossary_filters = filters
        self.viewport = self.gl_rv
        self.add_widget(root)
        self.bind(height=self._fit_search_space)
        self._fit_search_space()

    def _fit_search_space(self, *args):
        """Keep search input reachable inside short keyboard viewports."""
        root = self._glossary_root
        compact = self.height > 0 and self.height < dp(260)
        if compact:
            for widget in (self._glossary_heading, self._glossary_filters, self.gl_status_lbl):
                if widget.parent is root:
                    root.remove_widget(widget)
            if not self.add_term.expanded and self.add_term.parent is root:
                root.remove_widget(self.add_term)
        else:
            ordered = (self._glossary_heading, self.gl_search_input, self._glossary_filters,
                       self.gl_status_lbl, self.add_term, self.gl_rv)
            missing = any(w.parent is not root for w in ordered)
            if missing:
                root.clear_widgets()
                for w in ordered:
                    root.add_widget(w)

    def set_filter(self, name: str):
        self._filter = name
        for key, button in self.gl_filter_buttons.items():
            button.btn_color = C_PRIMARY if name == key else C_SECONDARY
        self.controller.refresh_glossary_list()

    def ensure_term_content(self):
        return self.add_term.content

    def _build_add_term(self):
        add = _stack()
        add.add_widget(FlowLabel(text='Özel terimler çevirilerde öncelikli kullanılır. Mevcut bir terimi düzenlemek için aynı kaynak adı girin.', font_size='12sp', color=C_MUTED))
        self.gl_src_input = ModernInput(hint_text='Kaynak terim (JP/EN)', clearable=True, size_hint_y=None, height=dp(50))
        self.gl_tr_input = ModernInput(hint_text='Türkçe karşılığı', clearable=True, size_hint_y=None, height=dp(50))
        add.add_widget(self.gl_src_input)
        add.add_widget(self.gl_tr_input)
        self.btn_gl_save_term = _button('Terimi Kaydet', self.controller._on_add_glossary_term, C_SUCCESS)
        add.add_widget(self.btn_gl_save_term)
        return add


class SettingsView(ControllerScreen):
    def on_leave(self, *args):
        self.dismiss_actions()
        self.controller._mask_api_key()
        super().on_leave(*args)

    def dismiss_actions(self, *args):
        popup, self._popup = getattr(self, '_popup', None), None
        if popup is not None:
            popup.dismiss(animation=False)

    def show_api_key_help(self):
        self.dismiss_actions()
        popup = ModalView(size_hint=(.92, .78), auto_dismiss=True,
                          background='', background_color=(0, 0, 0, 0.65))
        card = CardBox(orientation='vertical', padding=dp(16), spacing=dp(10), radius_val=dp(20))
        title_label = FlowLabel(text='Gemini API Anahtarı Nasıl Alınır?', font_size='16sp', bold=True)
        card.add_widget(title_label)
        scroll = style_scrollview(ScrollView(do_scroll_x=False))
        content = _stack()
        content.add_widget(FlowLabel(
            text=(
                '1. Tarayıcıdan Google AI Studio (aistudio.google.com/apikey) sayfasını açın.\n\n'
                '2. Google hesabınızla giriş yapıp "Create API key" düğmesine dokunun.\n\n'
                '3. Oluşan AIza... anahtarını kopyalayıp Ayarlar ekranındaki "Yeni API anahtarı" kutusuna yapıştırın ve "Anahtar Ekle"ye basın.\n\n'
                '4. Birden fazla ücretsiz anahtar ekleyerek günlük çeviri kapasitenizi artırabilirsiniz.'
            ),
            font_size='13sp',
            color=C_TEXT,
        ))
        scroll.add_widget(content)
        card.add_widget(scroll)
        close = _button('Kapat', self.dismiss_actions)
        card.add_widget(close)
        popup.add_widget(card)
        _fit_popup(popup, content, title_label, close)

        def closed(*args):
            if self._popup is popup:
                self._popup = None
            cancel_widget_animations(scroll)

        popup.bind(on_dismiss=closed)
        self._popup = popup
        popup.open(animation=False)

    def build_content(self):
        self._popup = None
        self._models_built = False
        root = _stack()
        root.padding = [0, dp(4), 0, dp(24)]

        api = _stack(card=True)
        api_head = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        api_title = Label(text='Bağlantı ve anahtarlar', font_size='15sp', bold=True, color=C_TEXT,
                          halign='left', valign='middle', markup=False)
        api_title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        btn_help = ModernButton(text='Nasıl alınır?', font_size='11.5sp', btn_color=C_SECONDARY,
                                size_hint_x=None, width=dp(106), radius_val=dp(12), visual_inset=dp(6))
        btn_help.bind(on_release=lambda *_: self.show_api_key_help())
        api_head.add_widget(api_title)
        api_head.add_widget(btn_help)
        api.add_widget(api_head)
        api.add_widget(FlowLabel(text='Gemini API anahtarlarını tek tek ekleyin; kayıtlı anahtarlar aşağıda listelenir.', font_size='12sp', color=C_MUTED))
        self.api_key_input = ModernInput(password=True, hint_text='Yeni API anahtarı', clearable=True, size_hint_y=None, height=dp(50))
        api.add_widget(self.api_key_input)
        self.btn_toggle_pw = _button('Anahtarı Göster', self.controller._toggle_api_visibility)
        self.btn_save_key = _button('Anahtar Ekle', self.controller._save_api_key_from_ui, C_PRIMARY)
        api.add_widget(_row(self.btn_toggle_pw, self.btn_save_key))
        self.api_keys_list_box = _stack()
        api.add_widget(self.api_keys_list_box)
        root.add_widget(api)

        self.models_disclosure = Disclosure('Model sıralaması', self._build_models)
        self.models_disclosure.bind(expanded=lambda inst, val: self.controller.refresh_models_list() if val else None)
        root.add_widget(self.models_disclosure)

        speed = _stack(card=True)
        speed.add_widget(FlowLabel(text='Çeviri hızı', font_size='15sp', bold=True))
        speed.add_widget(FlowLabel(text='Dakikadaki istek sınırı (ücretsiz anahtarlar için 10–14 RPM önerilir).', font_size='12sp', color=C_MUTED))
        minus = _button('−', lambda _: self.controller._step_rpm(-2), size_hint_x=None, width=dp(52))
        plus = _button('+', lambda _: self.controller._step_rpm(2), size_hint_x=None, width=dp(52))
        self.rpm_val_label = Label(text='12 RPM', font_size='15sp', bold=True, color=C_TEXT)
        speed.add_widget(_row(minus, self.rpm_val_label, plus))
        root.add_widget(speed)

        follow = _stack(card=True)
        follow.add_widget(FlowLabel(text='Takip ve arka plan', font_size='15sp', bold=True))
        self.bg_status_lbl = FlowLabel(text='Pil kısıtlaması kontrol ediliyor.', font_size='12sp', color=C_MUTED)
        follow.add_widget(self.bg_status_lbl)
        self.btn_battery = _button('Pil İzni Ver', self.controller._on_request_battery_permission, C_PRIMARY)
        self._follow_card = follow
        follow.add_widget(self.btn_battery)
        follow.add_widget(FlowLabel(text='Yeni bölüm takibi', font_size='13sp', bold=True))
        self.btn_interval_cycle = _button('Kapalı', self.controller._cycle_update_check_interval, button_class=SelectorButton)
        self.btn_check_now = _button('Şimdi Kontrol', self.controller._on_check_new_chapters_now, C_PRIMARY)
        follow.add_widget(_row(self.btn_interval_cycle, self.btn_check_now))
        root.add_widget(follow)

        self.log_label = FlowLabel(text='[Sistem] EMT Translator başlatıldı.\n', font_size='12sp')
        self.log_scroll = _top_aligned_log_scroll(self.log_label, dp(220))
        self._detached_widgets = (self.log_scroll,)
        self.advanced = Disclosure('Gelişmiş işlemler ve loglar', self._build_advanced)
        root.add_widget(self.advanced)

        about = _stack(card=True)
        about.add_widget(FlowLabel(text='Uygulama bilgileri', font_size='14sp', bold=True))
        from .. import __version__
        self.about_info_lbl = FlowLabel(
            text=f'EMT Translator v{__version__}\nEPUB kayıt klasörü: Downloads/EMT_Translator',
            font_size='12sp',
            color=C_MUTED,
        )
        about.add_widget(self.about_info_lbl)
        root.add_widget(about)

        self.viewport = _viewport(root)
        self.add_widget(self.viewport)

    def ensure_models_content(self):
        return self.models_disclosure.content

    def _build_models(self):
        self._models_built = True
        m = _stack()
        m.add_widget(FlowLabel(text='İlk sıradaki model ana modeldir; kota veya hata durumunda sıradaki yedeğe geçilir.', color=C_MUTED, font_size='12sp'))
        self.models_status_lbl = FlowLabel(text='Değişiklikler otomatik kaydedilir.', color=C_SUCCESS_TEXT, font_size='12sp')
        m.add_widget(self.models_status_lbl)
        self.models_list_box = GridLayout(cols=1, spacing=dp(6), size_hint_y=None)
        self.models_list_box.bind(minimum_height=self.models_list_box.setter('height'))
        m.add_widget(self.models_list_box)
        edit = _stack()
        self.new_model_input = ModernInput(hint_text='Model adı (ör. gemini-2.5-flash)', clearable=True, size_hint_y=None, height=dp(50))
        edit.add_widget(self.new_model_input)
        edit.add_widget(_button('Model Ekle', self.controller._on_add_model, C_PRIMARY))
        edit.add_widget(_button('Varsayılanlara Dön', self.controller._on_reset_default_models))
        self.model_edit = Disclosure('Model ekle / sıfırla', edit)
        m.add_widget(self.model_edit)
        return m

    def ensure_advanced_content(self):
        return self.advanced.content

    def _build_advanced(self):
        advanced = _stack()
        advanced.add_widget(FlowLabel(text='API ve tanılama', font_size='15sp', bold=True))
        advanced.add_widget(_button('Kayıtlı API Engellerini Yeniden Dene', self.controller._reenable_api_from_ui))
        advanced.add_widget(FlowLabel(text='Günlük tüketim ve bekleme süreleri korunur.', font_size='12sp', color=C_MUTED))
        advanced.add_widget(FlowLabel(text='Sistem logları', font_size='15sp', bold=True))
        self.btn_copy_log = _button('Kopyala', self.controller._copy_logs_to_clipboard)
        clear = _button('Temizle', self.controller._clear_logs)
        advanced.add_widget(_row(self.btn_copy_log, clear))
        advanced.add_widget(self.log_scroll)
        bench_box = _stack()
        bench_box.add_widget(FlowLabel(text='Geliştirici tanılama aracı: geçici klasörde 100–5000 sahte bölümle disk hızı ölçer; API harcamaz.', font_size='11.5sp', color=C_MUTED))
        self.btn_benchmark = _button('Yerel Hız Testi', self.controller._on_checkpoint_benchmark)
        self.btn_copy_benchmark = _button('Raporu Kopyala', self.controller._copy_benchmark_report, disabled=True)
        bench_box.add_widget(_row(self.btn_benchmark, self.btn_copy_benchmark))
        self.benchmark_disclosure = Disclosure('Geliştirici hız testi', bench_box)
        advanced.add_widget(self.benchmark_disclosure)
        return advanced


class _ZoomableGalleryStage(StencilView):
    """Fullscreen image stage supporting pinch-to-zoom, reliable double-tap, pan, and swipe."""

    _MIN_ZOOM = 1.0
    _MAX_ZOOM = 4.0
    _DOUBLE_TAP_ZOOM = 2.5
    _DOUBLE_TAP_WINDOW_S = 0.42

    def __init__(self, image_widget, on_swipe=None, on_zoom_change=None, **kwargs):
        super().__init__(**kwargs)
        self.img = image_widget
        self.img.size_hint = (None, None)
        self.add_widget(self.img)
        self._on_swipe = on_swipe
        self._on_zoom_change = on_zoom_change
        self.zoom_scale = 1.0
        self._active_touches = []
        self._did_pinch = False
        self._pinch_prev_dist = 0.0
        self._pinch_prev_mid = (0.0, 0.0)
        self._single_start_pos = None
        self._single_prev_pos = None
        self._single_moved = False
        self._last_tap_time = 0.0
        self._last_tap_pos = (0.0, 0.0)
        self.bind(pos=self._sync_layout, size=self._sync_layout)

    def _sync_layout(self, *args):
        w = max(1.0, float(self.width))
        h = max(1.0, float(self.height))
        if self.zoom_scale <= 1.01:
            self.zoom_scale = 1.0
            self.img.size = (w, h)
            self.img.pos = (self.x, self.y)
        else:
            self.img.size = (w * self.zoom_scale, h * self.zoom_scale)
            self._clamp_image_pos()

    def _clamp_image_pos(self):
        w = max(1.0, float(self.width))
        h = max(1.0, float(self.height))
        iw, ih = self.img.size
        if iw <= w:
            nx = self.x + (w - iw) * 0.5
        else:
            min_x = self.x + w - iw
            max_x = self.x
            nx = max(min_x, min(max_x, self.img.x))
        if ih <= h:
            ny = self.y + (h - ih) * 0.5
        else:
            min_y = self.y + h - ih
            max_y = self.y
            ny = max(min_y, min(max_y, self.img.y))
        self.img.pos = (nx, ny)

    def set_zoom(self, target_scale: float, anchor=None):
        old_scale = self.zoom_scale
        new_scale = max(self._MIN_ZOOM, min(self._MAX_ZOOM, float(target_scale)))
        w = max(1.0, float(self.width))
        h = max(1.0, float(self.height))
        if new_scale <= 1.01:
            self.zoom_scale = 1.0
            self.img.size = (w, h)
            self.img.pos = (self.x, self.y)
        else:
            ax, ay = anchor if anchor is not None else (self.center_x, self.center_y)
            ratio = new_scale / max(0.01, old_scale)
            nx = ax - (ax - self.img.x) * ratio
            ny = ay - (ay - self.img.y) * ratio
            self.zoom_scale = new_scale
            self.img.size = (w * new_scale, h * new_scale)
            self.img.pos = (nx, ny)
            self._clamp_image_pos()
        if callable(self._on_zoom_change):
            self._on_zoom_change(self.zoom_scale)

    def reset_zoom(self):
        self._active_touches.clear()
        self._did_pinch = False
        self._single_start_pos = None
        self._single_prev_pos = None
        self._last_tap_time = 0.0
        self.set_zoom(1.0)

    def toggle_zoom(self, anchor=None):
        if self.zoom_scale <= 1.1:
            self.set_zoom(self._DOUBLE_TAP_ZOOM, anchor=anchor)
        else:
            self.set_zoom(1.0)

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos):
            return False
        touch.grab(self)
        if touch not in self._active_touches:
            self._active_touches.append(touch)

        if len(self._active_touches) == 1:
            self._did_pinch = False
            self._single_start_pos = (touch.x, touch.y)
            self._single_prev_pos = (touch.x, touch.y)
            self._single_moved = False
            now = time.monotonic()
            tap_dist = math.hypot(touch.x - self._last_tap_pos[0], touch.y - self._last_tap_pos[1])
            manual_dtap = (
                self._last_tap_time > 0.0
                and (now - self._last_tap_time) <= self._DOUBLE_TAP_WINDOW_S
                and tap_dist <= dp(48)
            )
            if getattr(touch, 'is_double_tap', False) or manual_dtap:
                self._last_tap_time = 0.0
                touch.ud['_gallery_double_tapped'] = True
                self.toggle_zoom(anchor=(touch.x, touch.y))
                return True
        elif len(self._active_touches) >= 2:
            self._did_pinch = True
            self._last_tap_time = 0.0
            t1, t2 = self._active_touches[0], self._active_touches[1]
            self._pinch_prev_dist = max(1.0, math.hypot(t2.x - t1.x, t2.y - t1.y))
            self._pinch_prev_mid = ((t1.x + t2.x) * 0.5, (t1.y + t2.y) * 0.5)
        return True

    def on_touch_move(self, touch):
        if touch.grab_current is not self:
            return False
        if len(self._active_touches) >= 2:
            t1, t2 = self._active_touches[0], self._active_touches[1]
            dist = max(1.0, math.hypot(t2.x - t1.x, t2.y - t1.y))
            mid = ((t1.x + t2.x) * 0.5, (t1.y + t2.y) * 0.5)
            if self._pinch_prev_dist > 1.0:
                factor = dist / self._pinch_prev_dist
                old_scale = self.zoom_scale
                new_scale = max(self._MIN_ZOOM, min(self._MAX_ZOOM, old_scale * factor))
                w = max(1.0, float(self.width))
                h = max(1.0, float(self.height))
                if new_scale <= 1.01:
                    self.zoom_scale = 1.0
                    self.img.size = (w, h)
                    self.img.pos = (self.x, self.y)
                else:
                    ratio = new_scale / max(0.01, old_scale)
                    dx_mid = mid[0] - self._pinch_prev_mid[0]
                    dy_mid = mid[1] - self._pinch_prev_mid[1]
                    nx = mid[0] - (mid[0] - self.img.x) * ratio + dx_mid
                    ny = mid[1] - (mid[1] - self.img.y) * ratio + dy_mid
                    self.zoom_scale = new_scale
                    self.img.size = (w * new_scale, h * new_scale)
                    self.img.pos = (nx, ny)
                    self._clamp_image_pos()
                if callable(self._on_zoom_change):
                    self._on_zoom_change(self.zoom_scale)
            self._pinch_prev_dist = dist
            self._pinch_prev_mid = mid
            return True

        if len(self._active_touches) == 1 and not self._did_pinch:
            if touch.ud.get('_gallery_double_tapped'):
                return True
            if self._single_start_pos is not None:
                if math.hypot(touch.x - self._single_start_pos[0], touch.y - self._single_start_pos[1]) > dp(12):
                    self._single_moved = True
            if self.zoom_scale > 1.02 and self._single_prev_pos is not None:
                dx = touch.x - self._single_prev_pos[0]
                dy = touch.y - self._single_prev_pos[1]
                self.img.pos = (self.img.x + dx, self.img.y + dy)
                self._clamp_image_pos()
            self._single_prev_pos = (touch.x, touch.y)
        return True

    def on_touch_up(self, touch):
        if touch.grab_current is not self:
            return False
        touch.ungrab(self)
        if touch in self._active_touches:
            self._active_touches.remove(touch)

        was_dtap = bool(touch.ud.pop('_gallery_double_tapped', False))
        if len(self._active_touches) == 1:
            # Transition smoothly from 2-finger pinch back to 1-finger pan
            rem = self._active_touches[0]
            self._single_prev_pos = (rem.x, rem.y)
            self._pinch_prev_dist = 0.0
            return True

        if not self._active_touches:
            start = self._single_start_pos
            moved = self._single_moved
            did_pinch = self._did_pinch
            self._single_start_pos = None
            self._single_prev_pos = None
            self._single_moved = False
            self._did_pinch = False
            self._pinch_prev_dist = 0.0

            if not did_pinch and not was_dtap:
                if not moved and start is not None:
                    self._last_tap_time = time.monotonic()
                    self._last_tap_pos = (touch.x, touch.y)
                elif start is not None and self.zoom_scale <= 1.05:
                    dx = touch.x - start[0]
                    dy = touch.y - start[1]
                    if abs(dx) >= dp(48) and abs(dx) > abs(dy) * 1.3:
                        if callable(self._on_swipe):
                            self._on_swipe(-1 if dx > 0 else 1)
        return True


class IllustrationView(ControllerScreen):
    """Arc-grouped Light Novel illustration gallery backed by Re:Zero Wiki + local cache."""

    def build_content(self):
        self._popup = None
        self._fullscreen_index = -1
        self._fullscreen_img = None
        self._fullscreen_title = None
        self._fullscreen_meta = None
        self._fullscreen_items = []
        self._available_volumes = []

        root = BoxLayout(orientation='vertical', spacing=dp(6))
        self.arc_select = _button('Arc 7', lambda _: self.show_arcs(), button_class=SelectorButton)
        self.arc_select.size_hint_x = .48
        self.vol_select = _button('Tüm Ciltler', lambda _: self.show_volumes(), button_class=SelectorButton)
        self.vol_select.size_hint_x = .52
        root.add_widget(_row(self.arc_select, self.vol_select))

        self.gallery_subtitle_lbl = FlowLabel(text='', color=C_MUTED, font_size='11sp')
        root.add_widget(self.gallery_subtitle_lbl)

        heading = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(4))
        title = Label(text='İllüstrasyonlar', font_size='16sp', bold=True, color=C_TEXT,
                      halign='left', valign='middle', markup=False)
        title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        self.total_label = Label(text='0 görsel', font_size='11sp', color=C_MUTED,
                                 size_hint_x=None, width=dp(70), markup=False)
        self.total_label.bind(texture_size=lambda widget, size: setattr(
            widget, 'width', max(dp(70), size[0] + dp(8))))
        menu = ModernButton(text='⋮', font_size='22sp', btn_color=C_CARD,
                            size_hint_x=None, width=dp(48), visual_inset=dp(6))
        menu.bind(on_release=lambda *_: self.show_operations())
        heading.add_widget(title)
        heading.add_widget(self.total_label)
        heading.add_widget(menu)
        root.add_widget(heading)

        self._gallery_root = root
        self._empty_box = CardBox(orientation='vertical', padding=dp(16), spacing=dp(10), size_hint_y=None)
        self._empty_box.bind(minimum_height=self._empty_box.setter('height'))
        self._empty_box.add_widget(FlowLabel(
            text='Bu Arc için kayıtlı illüstrasyon listesi yok.',
            font_size='13.5sp', color=C_TEXT))
        self._empty_box.add_widget(FlowLabel(
            text='Re:Zero Wiki üzerinden ilgili Light Novel ciltlerinin çizimlerini çekebilirsiniz.',
            font_size='12sp', color=C_MUTED))
        self.btn_gallery_empty_fetch = _button(
            "Wiki'den Çek",
            self.controller._on_fetch_illustrations_pressed,
            C_PRIMARY,
        )
        self._empty_box.add_widget(self.btn_gallery_empty_fetch)

        self.gallery_rv = style_scrollview(RecycleView(do_scroll_x=False, scroll_type=['content', 'bars']))
        self.gallery_layout = RecycleGridLayout(
            cols=2,
            default_size=(None, dp(210)),
            default_size_hint=(1, None),
            size_hint_y=None,
            spacing=dp(8),
            padding=[0, dp(4)],
        )
        self.gallery_layout.bind(minimum_height=self.gallery_layout.setter('height'))
        self.gallery_rv.add_widget(self.gallery_layout)
        self.gallery_rv.viewclass = 'IllustrationRecycleCard'
        root.add_widget(self.gallery_rv)

        self.viewport = self.gallery_rv
        self.add_widget(root)

    def update_summary(self, arc: int, volumes, selected_volume, total: int, subtitle: str = ''):
        self._available_volumes = list(volumes or [])
        self.arc_select.text = f'Arc {arc}'
        self.vol_select.text = 'Tüm Ciltler' if selected_volume is None else f'Cilt {selected_volume}'
        self.gallery_subtitle_lbl.text = subtitle
        self.total_label.text = f'{total} görsel'
        if total == 0 and self._empty_box.parent is None:
            self._gallery_root.add_widget(self._empty_box, index=1)
        elif total > 0 and self._empty_box.parent is self._gallery_root:
            self._gallery_root.remove_widget(self._empty_box)

    def set_busy(self, busy: bool):
        self.btn_gallery_empty_fetch.disabled = bool(busy)
        self.btn_gallery_empty_fetch.text = "Wiki'den çekiliyor…" if busy else "Wiki'den Çek"

    def dismiss_actions(self, *args):
        popup, self._popup = self._popup, None
        self._fullscreen_index = -1
        self._fullscreen_img = None
        self._fullscreen_title = None
        self._fullscreen_meta = None
        self._fullscreen_prev_btn = None
        self._fullscreen_next_btn = None
        self._fullscreen_zoom = 1.0
        self._fullscreen_image_path = ''
        if popup is not None:
            popup.dismiss(animation=False)

    def on_leave(self, *args):
        self.dismiss_actions()
        super().on_leave(*args)

    def _show_panel(self, title, content):
        self.dismiss_actions()
        popup = ModalView(size_hint=(.92, .78), auto_dismiss=True,
                          background='', background_color=(0, 0, 0, 0.65))
        card = CardBox(orientation='vertical', padding=dp(16), spacing=dp(10), radius_val=dp(20))
        title_label = FlowLabel(text=title, font_size='17sp', bold=True)
        card.add_widget(title_label)
        scroll = style_scrollview(ScrollView(do_scroll_x=False))
        if content.parent is not None:
            content.parent.remove_widget(content)
        scroll.add_widget(content)
        card.add_widget(scroll)
        close = _button('Kapat', self.dismiss_actions)
        card.add_widget(close)
        popup.add_widget(card)
        _fit_popup(popup, content, title_label, close)

        def closed(*args):
            if self._popup is popup:
                self._popup = None
            cancel_widget_animations(scroll)
            if content.parent is scroll:
                scroll.remove_widget(content)

        popup.bind(on_dismiss=closed)
        self._popup = popup
        popup.open(animation=False)

    def show_arcs(self):
        content = _stack()
        repo = self.controller.services.get_illustration_repository()
        for arc in repo.get_available_arcs():
            vols = repo.get_known_volumes(arc)
            if len(vols) == 1:
                vol_text = f'Cilt {vols[0]}'
            elif vols:
                vol_text = f'Cilt {vols[0]}–{vols[-1]}'
            else:
                vol_text = 'Dinamik'
            text = f'Arc {arc} · {vol_text}'
            color = C_PRIMARY if arc == self.controller.gallery_selected_arc else C_SECONDARY

            def choose(_, arc=arc):
                self.dismiss_actions()
                self.controller._set_gallery_arc(arc)

            content.add_widget(_button(text, choose, color))
        self._show_panel('Arc seç (LN Ciltleri)', content)

    def show_volumes(self):
        content = _stack()
        selected = self.controller.gallery_selected_volume

        def choose_all(_):
            self.dismiss_actions()
            self.controller._set_gallery_volume(None)

        content.add_widget(_button(
            'Tüm Ciltler',
            choose_all,
            C_PRIMARY if selected is None else C_SECONDARY,
        ))
        for vol in self._available_volumes:
            def choose_vol(_, vol=vol):
                self.dismiss_actions()
                self.controller._set_gallery_volume(vol)

            content.add_widget(_button(
                f'Light Novel Cilt {vol}',
                choose_vol,
                C_PRIMARY if selected == vol else C_SECONDARY,
            ))
        self._show_panel('Cilt filtrele', content)

    def show_operations(self):
        content = _stack()
        cache = self.controller.services.get_illustration_cache()
        stats = cache.stats()
        mb = stats.total_bytes / (1024 * 1024)
        content.add_widget(FlowLabel(
            text=f'Yerel görsel önbelleği: {stats.file_count} dosya ({mb:.1f} MB)',
            font_size='12sp', color=C_MUTED,
        ))

        def do_refresh(_):
            self.dismiss_actions()
            self.controller._on_fetch_illustrations_pressed(force=True)

        def do_clear(_):
            self.dismiss_actions()
            self.controller._on_clear_illustration_cache()

        content.add_widget(_button("Wiki'den Yenile", do_refresh, C_PRIMARY))
        content.add_widget(_button('Görsel Önbelleğini Temizle', do_clear, C_DANGER))
        self._show_panel('Galeri işlemleri', content)

    def _format_fullscreen_meta(self, item, image_path: str) -> str:
        if not image_path:
            return 'Yüksek çözünürlük yükleniyor…'
        kind_map = {'cover': 'Kapak', 'color': 'Renkli İllüstrasyon', 'illustration': 'Roman Çizimi'}
        return f"Light Novel Cilt {item.volume} · {kind_map.get(item.kind, 'Çizim')} · Çift dokunun veya iki parmakla büyütün"

    def _toggle_fullscreen_zoom(self, anchor=None):
        stage = getattr(self, '_fullscreen_stage', None)
        if stage is not None:
            stage.toggle_zoom(anchor=anchor)
            self._fullscreen_zoom = stage.zoom_scale
            return
        img = self._fullscreen_img
        if img is None:
            return
        self._fullscreen_zoom = 2.5 if getattr(self, '_fullscreen_zoom', 1.0) <= 1.1 else 1.0

    def show_fullscreen(self, index: int, items, image_path: str, on_navigate, *, on_save=None, on_share=None):
        if not items or index < 0 or index >= len(items):
            return
        self._fullscreen_items = list(items)
        self._fullscreen_index = index
        self._fullscreen_on_navigate = on_navigate
        self._fullscreen_on_save = on_save
        self._fullscreen_on_share = on_share
        self._fullscreen_image_path = image_path or ''
        item = items[index]

        # Already open in fullscreen? Update in place instead of rebuilding the ModalView tree.
        if self._popup is not None and self._fullscreen_img is not None:
            stage = getattr(self, '_fullscreen_stage', None)
            if stage is not None:
                stage.reset_zoom()
            self._fullscreen_zoom = 1.0
            self._fullscreen_img.source = image_path or ''
            self._fullscreen_img.opacity = 1.0 if image_path else 0.0
            if self._fullscreen_title is not None:
                self._fullscreen_title.text = f'{item.title}  ({index + 1}/{len(items)})'
            if self._fullscreen_meta is not None:
                self._fullscreen_meta.text = self._format_fullscreen_meta(item, image_path)
            if getattr(self, '_fullscreen_prev_btn', None) is not None:
                self._fullscreen_prev_btn.disabled = index <= 0
            if getattr(self, '_fullscreen_next_btn', None) is not None:
                self._fullscreen_next_btn.disabled = index >= len(items) - 1
            return

        self.dismiss_actions()
        self._fullscreen_items = list(items)
        self._fullscreen_index = index
        self._fullscreen_zoom = 1.0
        self._fullscreen_image_path = image_path or ''

        popup = ModalView(size_hint=(1.0, 1.0), auto_dismiss=True,
                          background='', background_color=(0.02, 0.02, 0.03, 0.98))
        card = CardBox(orientation='vertical', bg_color=(0.04, 0.04, 0.06, 1.0),
                       border_color=C_TRANSPARENT, padding=[dp(12), dp(14), dp(12), dp(16)],
                       spacing=dp(8), radius_val=0)

        header = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        title_lbl = Label(
            text=f'{item.title}  ({index + 1}/{len(items)})',
            font_size='14sp', bold=True, color=C_TEXT,
            halign='left', valign='middle', shorten=True, shorten_from='right', markup=False,
        )
        title_lbl.bind(size=lambda w, v: setattr(w, 'text_size', v))
        close_btn = ModernButton(text='Kapat', size_hint=(None, None), size=(dp(72), dp(48)),
                                 font_size='12sp', btn_color=C_SECONDARY, visual_inset=dp(4))
        close_btn.bind(on_release=self.dismiss_actions)
        header.add_widget(title_lbl)
        header.add_widget(close_btn)
        card.add_widget(header)

        def _handle_swipe(delta: int):
            cb = getattr(self, '_fullscreen_on_navigate', None)
            if callable(cb):
                target_idx = self._fullscreen_index + delta
                if 0 <= target_idx < len(self._fullscreen_items):
                    cb(target_idx)

        def _handle_zoom(scale: float):
            self._fullscreen_zoom = scale

        img = Image(source=image_path or '', allow_stretch=True, keep_ratio=True,
                    nocache=True, opacity=1.0 if image_path else 0.0)
        stage = _ZoomableGalleryStage(img, on_swipe=_handle_swipe, on_zoom_change=_handle_zoom)
        card.add_widget(stage)

        meta_lbl = FlowLabel(
            text=self._format_fullscreen_meta(item, image_path),
            font_size='11sp', color=C_MUTED,
        )
        card.add_widget(meta_lbl)

        action_row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        save_btn = _button('Kaydet', lambda _: (
            self._fullscreen_on_save(self._fullscreen_index)
            if callable(getattr(self, '_fullscreen_on_save', None)) else None
        ), C_SECONDARY)
        share_btn = _button('Paylaş', lambda _: (
            self._fullscreen_on_share(self._fullscreen_index)
            if callable(getattr(self, '_fullscreen_on_share', None)) else None
        ), C_SECONDARY)
        action_row.add_widget(save_btn)
        action_row.add_widget(share_btn)
        card.add_widget(action_row)

        nav_row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        prev_btn = _button('‹ Önceki', lambda _: (
            self._fullscreen_on_navigate(self._fullscreen_index - 1)
            if callable(getattr(self, '_fullscreen_on_navigate', None)) else None
        ), C_SECONDARY)
        next_btn = _button('Sonraki ›', lambda _: (
            self._fullscreen_on_navigate(self._fullscreen_index + 1)
            if callable(getattr(self, '_fullscreen_on_navigate', None)) else None
        ), C_PRIMARY)
        prev_btn.disabled = index <= 0
        next_btn.disabled = index >= len(items) - 1
        nav_row.add_widget(prev_btn)
        nav_row.add_widget(next_btn)
        card.add_widget(nav_row)

        popup.add_widget(card)

        def closed(*args):
            if self._popup is popup:
                self._popup = None
                self._fullscreen_index = -1
                self._fullscreen_img = None
                self._fullscreen_stage = None
                self._fullscreen_title = None
                self._fullscreen_meta = None
                self._fullscreen_prev_btn = None
                self._fullscreen_next_btn = None

        popup.bind(on_dismiss=closed)
        self._popup = popup
        self._fullscreen_img = img
        self._fullscreen_stage = stage
        self._fullscreen_title = title_lbl
        self._fullscreen_meta = meta_lbl
        self._fullscreen_prev_btn = prev_btn
        self._fullscreen_next_btn = next_btn
        popup.open(animation=False)

    def update_fullscreen_image(self, index: int, image_path: str, status_text: str = ''):
        if self._popup is None or self._fullscreen_index != index:
            return
        if self._fullscreen_img is not None and image_path:
            self._fullscreen_image_path = image_path
            if self._fullscreen_img.source != image_path:
                self._fullscreen_img.source = image_path
                try:
                    self._fullscreen_img.reload()
                except Exception:
                    pass
            self._fullscreen_img.opacity = 1.0
        if self._fullscreen_meta is not None:
            if status_text:
                self._fullscreen_meta.text = status_text
            elif 0 <= index < len(self._fullscreen_items):
                self._fullscreen_meta.text = self._format_fullscreen_meta(
                    self._fullscreen_items[index], self._fullscreen_image_path
                )

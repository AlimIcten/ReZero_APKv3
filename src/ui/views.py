"""Six screen views. Widgets belong to each screen; actions target its controller."""
import math
import time
from kivy.clock import Clock
from kivy.uix.recyclegridlayout import RecycleGridLayout
from kivy.uix.stencilview import StencilView
from ..update_checker import CHECK_INTERVAL_OPTIONS, get_interval_label
from . import theme as _theme
from .widgets import (
    BoxLayout, Image, Label, GridLayout, ScrollView, ModalView, Screen, ScreenManager, NoTransition, Window,
    RecycleView, RecycleBoxLayout, dp, sp, CardBox, DividerLine, ModernButton, SelectorButton, ModernInput,
    SmoothProgressBar, StatusBadge, FlowLabel, Disclosure, cancel_widget_animations, style_scrollview,
    C_BG, C_BG_DEEP, C_DANGER, C_MUTED, C_PRIMARY, C_PRIMARY_CONTAINER, C_ON_PRIMARY_CONTAINER,
    C_SECONDARY, C_SECONDARY_CONTAINER, C_ON_SECONDARY_CONTAINER, C_SURFACE_CONTAINER, C_SURFACE_HIGH,
    C_SUCCESS, C_SUCCESS_TEXT, C_TEXT, C_WARNING, C_ACCENT,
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
                         padding=[dp(4), dp(6), dp(4), dp(14)])
        root.bind(minimum_height=root.setter('height'))

        def stack(card=False, radius=20):
            cls = CardBox if card else BoxLayout
            kwargs = {'bg_color': _theme.C_CARD, 'radius_val': dp(radius)} if card else {}
            box = cls(orientation='vertical', padding=[dp(14), dp(12)] if card else [dp(2), dp(6)],
                      spacing=dp(8), size_hint_y=None, **kwargs)
            box.bind(minimum_height=box.setter('height'))
            return box

        def action(text, callback, color=None, **extra):
            btn_col = _theme.C_SURFACE_CONTAINER if color is None else color
            button = ModernButton(text=text, font_size='13sp', btn_color=btn_col,
                                  size_hint_y=None, height=dp(48), **extra)
            button.bind(on_press=callback)
            return button

        # 1. "Kaldığın Yer" Frameless Hero (v3 Modern Minimal)
        self.resume_card = stack(card=False)
        self.resume_card.spacing = dp(6)
        resume_top = BoxLayout(orientation='horizontal', size_hint_y=None, height=sp(24), spacing=dp(8))
        self.resume_source_badge = StatusBadge(
            text='WCT · İngilizce',
            size_hint=(None, None),
            size=(dp(120), sp(24)),
            badge_color=_theme.C_SECONDARY_CONTAINER,
        )
        self.resume_source_badge.font_size = '10.5sp'
        resume_kicker = Label(
            text='SIRADAKİ', font_size='11sp', bold=True, color=_theme.C_MUTED,
            halign='right', valign='middle', markup=False,
        )
        resume_kicker.bind(size=lambda w, v: setattr(w, 'text_size', v))
        resume_top.add_widget(self.resume_source_badge)
        resume_top.add_widget(resume_kicker)
        self.resume_card.add_widget(resume_top)

        hero_row = BoxLayout(orientation='horizontal', size_hint_y=None, spacing=dp(10))
        hero_text = BoxLayout(orientation='vertical', size_hint_y=None, spacing=dp(3))
        hero_text.bind(minimum_height=hero_text.setter('height'))
        self.resume_title_lbl = FlowLabel(text='Arc 7 · Bölüm 1', font_size='21sp', bold=True, color=_theme.C_TEXT)
        self.resume_info_lbl = FlowLabel(text='Kayıtlı ilerleme yok', font_size='12sp', color=_theme.C_MUTED)
        hero_text.add_widget(self.resume_title_lbl)
        hero_text.add_widget(self.resume_info_lbl)
        self.btn_load_next = action(
            'Seç',
            self.controller._on_apply_smart_next_chapter,
            _theme.C_PRIMARY_CONTAINER,
            size_hint_x=None,
            width=dp(118),
            visual_inset=dp(5),
            radius_val=dp(20),
        )
        self.btn_load_next.pos_hint = {'center_y': 0.5}
        self.btn_load_next.font_size = '12sp'
        self.btn_load_next.shorten = True
        self.btn_load_next.shorten_from = 'right'
        self.btn_load_next.bind(size=lambda w, s: setattr(w, 'text_size', (max(1, s[0] - dp(12)), s[1])))
        hero_text.bind(height=lambda w, h: setattr(hero_row, 'height', max(dp(54), h)))
        hero_row.height = max(dp(54), hero_text.height)
        hero_row.add_widget(hero_text)
        hero_row.add_widget(self.btn_load_next)
        self.resume_card.add_widget(hero_row)
        root.add_widget(self.resume_card)
        root.add_widget(DividerLine())

        # 2. Çeviri Kurulum Bölümü (çerçevesiz)
        config_card = stack(card=False)
        config_card.spacing = dp(10)
        src_btn_h = dp(48)
        src_row = CardBox(
            orientation='horizontal', bg_color=C_SURFACE_CONTAINER, border_color=C_HAIRLINE,
            radius_val=dp(24), padding=dp(4), spacing=dp(4),
            size_hint_y=None, height=src_btn_h + dp(8),
        )
        self.btn_src_wct = action(
            'WCT (İngilizce)',
            lambda _: self.controller.set_source('wct'),
            C_PRIMARY_CONTAINER,
            radius_val=dp(20),
        )
        self.btn_src_syo = action(
            'Syosetu (Japonca)',
            lambda _: self.controller.set_source('syosetu'),
            C_SURFACE_CONTAINER,
            radius_val=dp(20),
        )
        for button in (self.btn_src_wct, self.btn_src_syo):
            button.height = src_btn_h
            button.font_size = '12.5sp'
            button.halign = 'center'
            button.valign = 'middle'
            button.bind(size=lambda w, s: setattr(w, 'text_size', (max(1, s[0] - dp(8)), s[1])))
            src_row.add_widget(button)
        config_card.add_widget(src_row)

        # Compact inline Hedef Arc row with >=48dp stepper touch targets
        arc_row = BoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(52))
        arc_lbl = Label(
            text='Hedef Arc', font_size='13.5sp', bold=True, color=C_TEXT,
            halign='left', valign='middle', markup=False,
        )
        arc_lbl.bind(size=lambda w, v: setattr(w, 'text_size', v))
        arc_capsule = CardBox(
            orientation='horizontal',
            bg_color=C_SURFACE_CONTAINER,
            border_color=C_HAIRLINE,
            radius_val=dp(26),
            padding=dp(2),
            spacing=dp(2),
            size_hint=(None, None),
            size=(dp(152), dp(52)),
        )
        self.btn_arc_minus = action('−', lambda _: self.controller._step_arc(-1), C_SURFACE_CONTAINER, radius_val=dp(24))
        self.btn_arc_plus = action('+', lambda _: self.controller._step_arc(1), C_SURFACE_CONTAINER, radius_val=dp(24))
        for button in (self.btn_arc_minus, self.btn_arc_plus):
            button.size_hint = (None, None)
            button.size = (dp(48), dp(48))
            button.font_size = '17sp'
        self.arc_input = ModernInput(
            text='7', input_filter='int', halign='center',
            size_hint=(None, None), size=(dp(48), dp(48)), radius_val=dp(16),
        )
        self.arc_input.ti.bind(text=lambda *_: (
            self.controller.queue_resume_refresh(),
            self.controller._update_start_button_summary(),
            self.controller._on_translate_arc_text_changed()
            if hasattr(self.controller, '_on_translate_arc_text_changed') else None,
        ))
        arc_capsule.add_widget(self.btn_arc_minus)
        arc_capsule.add_widget(self.arc_input)
        arc_capsule.add_widget(self.btn_arc_plus)
        arc_row.add_widget(arc_lbl)
        arc_row.add_widget(arc_capsule)
        config_card.add_widget(arc_row)

        config_card.add_widget(FlowLabel(
            text='Bölüm veya aralık · Örn: 0, 11.5, 75B, 1-5',
            color=C_MUTED, font_size='12sp',
        ))
        self.range_input = ModernInput(
            text='1', hint_text='Örn: 0, 11.5, 75B, 1-5',
            clearable=True, size_hint_y=None, height=dp(50), radius_val=dp(14),
        )
        self.range_input.ti.bind(text=lambda *_: self.controller._update_start_button_summary())
        config_card.add_widget(self.range_input)
        root.add_widget(config_card)
        root.add_widget(DividerLine())

        self.start_btn = action(
            'Çeviriyi Başlat', self.controller.start_translation, _theme.C_PRIMARY,
            radius_val=dp(20), visual_inset=dp(4),
        )
        self.start_btn.font_size = '14sp'
        self.start_btn.height = dp(48)

        # 3. Canlı İlerleme Bölümü (çerçevesiz)
        self.progress_card = progress_card = stack(card=False)
        progress_card.padding = [dp(2), dp(6)]
        progress_card.spacing = dp(8)

        prog_top = BoxLayout(orientation='horizontal', size_hint_y=None, height=max(dp(26), sp(24)), spacing=dp(8))
        self.status_badge = StatusBadge(
            text='HAZIR', size_hint=(None, None),
            size=(max(dp(104), sp(92)), max(dp(26), sp(24))),
            badge_color=C_SURFACE_CONTAINER,
        )
        self.status_badge.font_size = '10.5sp'
        self.active_model_badge = StatusBadge(
            text='gemini-2.5-flash', size_hint=(None, None),
            size=(dp(142), max(dp(26), sp(24))),
            badge_color=C_SURFACE_CONTAINER,
        )
        self.active_model_badge.font_size = '10sp'
        self.active_model_badge.shorten = True
        self.active_model_badge.shorten_from = 'right'
        prog_top.add_widget(self.status_badge)
        prog_top.add_widget(BoxLayout())
        prog_top.add_widget(self.active_model_badge)
        progress_card.add_widget(prog_top)

        status_row = BoxLayout(orientation='horizontal', size_hint_y=None, spacing=dp(8))
        self.status_label = FlowLabel(text='Kaynak ve bölüm seçip başlayabilirsiniz.', font_size='13.5sp', bold=True)
        self.progress_pct_label = Label(
            text='%0', font_size='17sp', bold=True, color=C_ACCENT,
            size_hint=(None, None), size=(dp(56), dp(26)),
            halign='right', valign='top', markup=False,
        )
        self.progress_pct_label.bind(size=lambda w, v: setattr(w, 'text_size', v))
        self.status_label.bind(height=lambda w, h: setattr(status_row, 'height', max(dp(26), h)))
        status_row.height = max(dp(26), self.status_label.height)
        status_row.add_widget(self.status_label)
        status_row.add_widget(self.progress_pct_label)
        progress_card.add_widget(status_row)

        self.progress_bar = SmoothProgressBar(size_hint_y=None, height=dp(5))
        progress_card.add_widget(self.progress_bar)
        self.progress_detail_label = FlowLabel(
            text='Henüz paragraf ilerlemesi yok.',
            font_size='12sp', color=C_MUTED,
        )
        progress_card.add_widget(self.progress_detail_label)
        progress_card.add_widget(CardBox(
            bg_color=C_HAIRLINE, border_color=C_TRANSPARENT, radius_val=0,
            size_hint_y=None, height=dp(1),
        ))

        self.mini_log_label = FlowLabel(text='> EMT Translator hazır.\n', color=C_MUTED, font_size='12sp')
        self.mini_log_scroll = _top_aligned_log_scroll(self.mini_log_label, dp(160))
        log_panel = stack(card=False)
        log_panel.add_widget(_row(
            _button('Kopyala', self.controller._copy_logs_to_clipboard, C_SURFACE_HIGH, radius_val=dp(14), visual_inset=dp(2)),
            _button('Temizle', self.controller._clear_logs, C_SURFACE_HIGH, radius_val=dp(14), visual_inset=dp(2)),
        ))
        log_panel.add_widget(self.mini_log_scroll)
        self.log_disclosure = Disclosure('İşlem ayrıntıları', log_panel, bg_color=C_SURFACE_CONTAINER, radius_val=dp(14))
        progress_card.add_widget(self.log_disclosure)

        operations = stack(card=False)
        operations.add_widget(FlowLabel(
            text='Sıfırlama kayıtlı çevirileri siler. EPUB dosyaları korunur.',
            font_size='12sp', color=C_MUTED,
        ))
        self.reset_cp_btn = action(
            'Seçili Aralığı Sıfırla', self.controller.clear_selected_checkpoints,
            C_WARNING, radius_val=dp(14),
        )
        self.reset_all_btn = action(
            'Tüm Bölümleri Sıfırla', self.controller.clear_all_checkpoints,
            C_DANGER, radius_val=dp(14),
        )
        operations.add_widget(self.reset_cp_btn)
        operations.add_widget(self.reset_all_btn)
        self.operations_disclosure = Disclosure('Bölüm işlemleri', operations, bg_color=C_SURFACE_CONTAINER, radius_val=dp(14))
        progress_card.add_widget(self.operations_disclosure)
        root.add_widget(progress_card)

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


def _button(text, callback, color=None, *, button_class=ModernButton, **kwargs):
    btn_col = _theme.C_SECONDARY if color is None else color
    button = button_class(text=text, font_size='13sp', btn_color=btn_col,halign='center',valign='middle',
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


def _sheet_handle():
    return CardBox(
        bg_color=C_SURFACE_HIGH,
        border_color=C_TRANSPARENT,
        radius_val=dp(2),
        size_hint=(None, None),
        size=(dp(40), dp(4)),
        pos_hint={'center_x': 0.5},
    )


class TOCView(ControllerScreen):
    def build_content(self):
        self._popup = None
        self._filter = 'all'
        root = BoxLayout(orientation='vertical', spacing=dp(6))
        self.btn_toc_wct = _button('WCT · İngilizce', lambda _: self.controller._set_toc_source('wct'), C_PRIMARY, radius_val=dp(18))
        self.btn_toc_syo = _button('Syosetu · Japonca', lambda _: self.controller._set_toc_source('syosetu'), C_SURFACE_CONTAINER, radius_val=dp(18))
        self.source_select = _button(
            'WCT', lambda _: self.show_sources(), C_CARD,
            button_class=SelectorButton, border_color=C_HAIRLINE, radius_val=dp(20), visual_inset=dp(2),
        )
        self.source_select.size_hint_x = .40
        self.toc_arc_lbl = _button(
            'Arc 7', lambda _: self.show_arcs(), C_PRIMARY_CONTAINER,
            button_class=SelectorButton, radius_val=dp(20), visual_inset=dp(2),
        )
        self.toc_arc_lbl.size_hint_x = .60
        selectors = _row(self.source_select, self.toc_arc_lbl)
        root.add_widget(selectors)
        self.toc_arc_title_lbl = FlowLabel(text='', color=C_MUTED, font_size='12sp')
        root.add_widget(self.toc_arc_title_lbl)
        heading = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(4))
        title = Label(text='Bölüm Listesi', font_size='17sp', bold=True, color=C_TEXT,
                      halign='left', valign='middle', markup=False)
        title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        self.total_label = Label(text='0 bölüm', font_size='11.5sp', color=C_MUTED,
                                 size_hint_x=None, width=dp(74), markup=False)
        self.total_label.bind(texture_size=lambda widget, size: setattr(
            widget, 'width', max(dp(74), size[0] + dp(8))))
        menu = ModernButton(text='⋮', font_size='22sp', btn_color=C_CARD,
                            size_hint_x=None, width=dp(48), radius_val=dp(16), visual_inset=dp(6))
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
            radius_val=dp(14),
        )
        self.toc_search_input.ti.bind(text=lambda *_: self.controller.queue_toc_filter())
        self.btn_toc_filter = ModernButton(
            text='Tümü',
            font_size='11.5sp',
            btn_color=C_CARD,
            border_color=C_HAIRLINE,
            size_hint=(None, None),
            size=(dp(82), dp(48)),
            radius_val=dp(14),
            visual_inset=dp(4),
        )
        self.btn_toc_filter.bind(on_release=lambda *_: self.cycle_filter())
        self.btn_toc_jump = ModernButton(
            text='Sona', font_size='11.5sp', btn_color=C_CARD, border_color=C_HAIRLINE,
            size_hint=(None, None), size=(dp(56), dp(48)), radius_val=dp(14), visual_inset=dp(4),
        )
        self.btn_toc_jump.bind(on_release=lambda *_: self.controller._on_toc_jump_latest())
        self._toc_tools_box.add_widget(self.toc_search_input)
        self._toc_tools_box.add_widget(self.btn_toc_filter)
        self._toc_tools_box.add_widget(self.btn_toc_jump)
        root.add_widget(self._toc_tools_box)

        self._toc_root = root
        self._empty_box = CardBox(orientation='vertical', bg_color=C_CARD, border_color=C_HAIRLINE,
                                  radius_val=dp(20), padding=dp(16), spacing=dp(10), size_hint_y=None)
        self._empty_box.bind(minimum_height=self._empty_box.setter('height'))
        self._empty_box.add_widget(FlowLabel(
            text='Bu Arc için kayıtlı bölüm listesi yok.',
            font_size='13.5sp', color=C_TEXT))
        self._empty_box.add_widget(FlowLabel(
            text='Kaynaktan güncel listeyi çekerek bölümleri görüntüleyebilirsiniz.',
            font_size='12sp', color=C_MUTED))
        self.btn_toc_empty_fetch = _button('Listeyi Çek', self.controller._on_fetch_toc_pressed, C_PRIMARY, radius_val=dp(22))
        self._empty_box.add_widget(self.btn_toc_empty_fetch)
        self.toc_rv = style_scrollview(RecycleView(do_scroll_x=False, scroll_type=['content', 'bars']))
        self.toc_layout = RecycleBoxLayout(
            default_size=(None, dp(22) + sp(48)),
            default_size_hint=(1, None), size_hint_y=None, orientation='vertical', spacing=dp(6),
            padding=[0, dp(2), 0, dp(12)],
        )
        self.toc_layout.bind(minimum_height=self.toc_layout.setter('height'))
        self.toc_rv.add_widget(self.toc_layout)
        self.toc_rv.viewclass = 'TOCRecycleRow'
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
        self.btn_toc_filter.btn_color = C_PRIMARY_CONTAINER if name != 'all' else C_CARD
        self.btn_toc_filter.border_color = C_TRANSPARENT if name != 'all' else C_HAIRLINE
        self.controller.queue_toc_filter()
        if hasattr(self.controller, '_save_ui_pref'):
            self.controller._save_ui_pref('ui_toc_filter', name)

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
        popup = ModalView(
            size_hint=(.96, .78), pos_hint={'center_x': 0.5, 'y': 0.01},
            auto_dismiss=True, background='', background_color=(0, 0, 0, 0.72),
        )
        card = CardBox(
            orientation='vertical', bg_color=C_CARD, border_color=C_HAIRLINE,
            padding=dp(16), spacing=dp(10), radius_val=dp(22),
        )
        handle = _sheet_handle()
        card.add_widget(handle)
        title_label = FlowLabel(text=title, font_size='17sp', bold=True)
        card.add_widget(title_label)
        scroll = style_scrollview(ScrollView(do_scroll_x=False))
        if content.parent is not None:
            content.parent.remove_widget(content)
        scroll.add_widget(content)
        card.add_widget(scroll)
        close = _button('Kapat', self.dismiss_actions, C_SURFACE_CONTAINER, radius_val=dp(20))
        card.add_widget(close)
        popup.add_widget(card)
        _fit_popup(popup, content, handle, title_label, close)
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
            color = C_PRIMARY_CONTAINER if arc == self.controller.toc_selected_arc else C_SURFACE_CONTAINER
            def choose(_, arc=arc):
                self.controller._step_toc_arc(arc - self.controller.toc_selected_arc)
                self.dismiss_actions()
            content.add_widget(_button(text, choose, color, radius_val=dp(18)))
        self._show_panel('Arc seç', content)

    def show_operations(self):
        self._show_panel('Liste işlemleri', self.ensure_operations_content())

    def show_chapter_actions(self, key, done, title, original, callback, *, context=None):
        # Snapshot everything before opening: the row may be recycled meanwhile.
        content = _stack()
        arc, source_id = context or (self.controller.toc_selected_arc, self.controller.toc_selected_source)
        source = 'WCT' if source_id == 'wct' else 'Syosetu'
        content.add_widget(FlowLabel(text=f'{source} · Arc {arc} · Bölüm {key}',
                                     font_size='12sp', color=C_ACCENT))
        content.add_widget(FlowLabel(text=title, font_size='16sp', bold=True))
        content.add_widget(FlowLabel(text=original, font_size='12sp', color=C_MUTED))
        def perform(_):
            self.dismiss_actions()
            if callback is not None:
                callback(key, done)
        content.add_widget(_button(
            'Oku' if done else 'Çeviri İçin Seç',
            perform,
            C_PRIMARY,
            radius_val=dp(22),
        ))
        self._show_panel('Bölüm işlemleri', content)

    def ensure_operations_content(self):
        return self.operations.content

    def _build_operations(self):
        operations = _stack()
        self.btn_toc_fetch = _button('Listeyi Çek / Güncelle', self.controller._on_fetch_toc_pressed, C_PRIMARY, radius_val=dp(20))
        self.btn_toc_translate = _button('Başlıkları Türkçeye Çevir (API)', self.controller._on_translate_toc_titles_pressed, C_SURFACE_CONTAINER, radius_val=dp(20))
        operations.add_widget(FlowLabel(text='Listeyi çekmek ücretsizdir. Başlık çevirisi API kotası kullanır.', font_size='12sp', color=C_MUTED))
        operations.add_widget(self.btn_toc_fetch)
        operations.add_widget(self.btn_toc_translate)
        return operations


class LibraryView(ControllerScreen):
    def build_content(self):
        self._entries = []
        self._omnibus_entries = []
        self._filter = 'all'
        self._popup = None
        self._built = False

    def _ensure_content(self):
        if self._built:
            return
        self._built = True
        root = BoxLayout(orientation='vertical', spacing=dp(8))
        heading = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        lib_title = Label(text='Kütüphane', font_size='20sp', bold=True, color=C_TEXT,
                          halign='left', valign='middle', markup=False)
        lib_title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        heading.add_widget(lib_title)
        self.tools_button = ModernButton(text='⋮', font_size='22sp', btn_color=C_CARD,
                                         size_hint_x=None, width=dp(48), radius_val=dp(16), visual_inset=dp(6))
        self.tools_button.bind(on_release=lambda *_: self.show_tools())
        heading.add_widget(self.tools_button)
        root.add_widget(heading)
        self._lib_summary_label = FlowLabel(text='Kütüphaneyi açarak kayıtları yükleyin.',
                                           font_size='12sp', color=C_MUTED)
        root.add_widget(self.lib_summary_label)
        self.search_input = ModernInput(hint_text='Başlık, Arc, bölüm veya kaynak ara',
                                         clearable=True,
                                         size_hint_y=None, height=dp(48), radius_val=dp(14))
        self.search_input.ti.bind(text=lambda *_: self.controller.queue_library_filter())
        root.add_widget(self.search_input)
        filters = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
        self.filter_buttons = {}
        for name, title in (('all', 'Tümü'), ('completed', 'Tamam'), ('incomplete', 'Yarım'), ('omnibus', 'Omnibus')):
            button = ModernButton(
                text=title, font_size='11sp',
                btn_color=C_PRIMARY_CONTAINER if name == self._filter else C_CARD,
                border_color=C_TRANSPARENT if name == self._filter else C_HAIRLINE,
                radius_val=dp(20), visual_inset=dp(5),
                shorten=True, shorten_from='right', max_lines=1,
            )
            button.bind(size=lambda w, v: setattr(w, 'text_size', (max(1, v[0] - dp(8)), v[1])))
            button.bind(on_press=lambda _, name=name: self.set_filter(name))
            filters.add_widget(button)
            self.filter_buttons[name] = button
        root.add_widget(filters)
        self.empty_label = FlowLabel(text='', color=C_MUTED)
        root.add_widget(self.empty_label)
        self._btn_create_omnibus = ModernButton(
            text="Yeni Omnibus Oluştur", font_size='13sp',
            btn_color=C_PRIMARY, size_hint_y=None, height=dp(48), radius_val=dp(20),
        )
        self._btn_create_omnibus.bind(on_release=lambda *_: self.controller._on_open_omnibus_picker())
        self._library_rv = style_scrollview(RecycleView(do_scroll_x=False))
        self.list_layout = RecycleBoxLayout(
            default_size=(None, dp(48) + sp(76)),
            default_size_hint=(1, None), size_hint_y=None, orientation='vertical',
            spacing=dp(8), padding=[0, dp(4), 0, dp(12)],
        )
        self.list_layout.bind(minimum_height=self.list_layout.setter('height'))
        self.library_rv.add_widget(self.list_layout)
        self.library_rv.viewclass = 'LibraryRecycleRow'
        root.add_widget(self.library_rv)
        self._btn_lib_clear_all = ModernButton(text='Tümünü Sil', font_size='13sp',
            btn_color=C_DANGER, size_hint_y=None, height=dp(52), radius_val=dp(20))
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
            for widget in (self._heading, self._lib_summary_label, self.empty_label, self._btn_create_omnibus):
                if widget.parent is root:
                    root.remove_widget(widget)
        else:
            if self.empty_label.parent is None:
                rv_idx = root.children.index(self._library_rv) if self._library_rv in root.children else 0
                root.add_widget(self.empty_label, index=rv_idx + 1)
            for widget in (self._lib_summary_label, self._heading):
                if widget.parent is None:
                    root.add_widget(widget, index=len(root.children))
            if self._filter == 'omnibus':
                self.apply_filters(reset_scroll=False)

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

    def set_records(self, entries, omnibus_entries=None):
        self._entries = entries
        if omnibus_entries is not None:
            self._omnibus_entries = list(omnibus_entries)
        if self._built:
            self.apply_filters(reset_scroll=False)

    def set_omnibus_records(self, omnibus_entries):
        self._omnibus_entries = list(omnibus_entries)
        if self._built:
            self.apply_filters(reset_scroll=False)

    def set_filter(self, name):
        self._filter = name
        if self._built:
            for key, button in self.filter_buttons.items():
                button.btn_color = C_PRIMARY_CONTAINER if name == key else C_CARD
                button.border_color = C_TRANSPARENT if name == key else C_HAIRLINE
        self.controller.queue_library_filter()
        if hasattr(self.controller, '_save_ui_pref'):
            self.controller._save_ui_pref('ui_library_filter', name)

    def apply_filters(self, dt=0, *, reset_scroll=True):
        if not self._built:
            return
        from .library import filter_entries, filter_omnibus_entries
        total = len(self._entries)
        completed = sum(entry.complete for entry in self._entries)
        omni_total = len(self._omnibus_entries)
        query = self.search_input.text
        self.filter_buttons['all'].text = f'Tümü ({total})'
        self.filter_buttons['completed'].text = f'Tamam ({completed})'
        self.filter_buttons['incomplete'].text = f'Yarım ({total - completed})'
        self.filter_buttons['omnibus'].text = f'Omnibus ({omni_total})'

        if self._filter == 'omnibus':
            visible = filter_omnibus_entries(self._omnibus_entries, query)
            new_data = [entry.data for entry in visible]
            if self.library_rv.data != new_data:
                self.library_rv.data = new_data
            self.lib_summary_label.text = (
                f'Gösterilen {len(visible)} / {omni_total} Omnibus kitap'
                if query.strip()
                else f'Toplam {omni_total} Omnibus kitap'
            )
            self.empty_label.text = (
                '' if visible
                else 'Eşleşen Omnibus bulunamadı.' if omni_total
                else 'Henüz oluşturulmuş Omnibus EPUB yok.'
            )
            show_create_btn = (not visible) and (not query.strip())
            if show_create_btn and self._btn_create_omnibus.parent is None and self.height >= dp(240):
                rv_idx = self._content_root.children.index(self.library_rv) if self.library_rv in self._content_root.children else 0
                self._content_root.add_widget(self._btn_create_omnibus, index=rv_idx + 1)
            elif (not show_create_btn) and self._btn_create_omnibus.parent is self._content_root:
                self._content_root.remove_widget(self._btn_create_omnibus)
        else:
            if self._btn_create_omnibus.parent is self._content_root:
                self._content_root.remove_widget(self._btn_create_omnibus)
            visible = filter_entries(self._entries, query, self._filter)
            new_data = [entry.data for entry in visible]
            if self.library_rv.data != new_data:
                self.library_rv.data = new_data
            self.lib_summary_label.text = (
                f'Gösterilen {len(visible)} / {total} kayıt' if query.strip()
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
        popup = ModalView(
            size_hint=(.96, .85), pos_hint={'center_x': 0.5, 'y': 0.01},
            background='', background_color=(0, 0, 0, 0.72),
        )
        card = CardBox(
            orientation='vertical', bg_color=C_CARD, border_color=C_HAIRLINE,
            padding=dp(16), spacing=dp(10), radius_val=dp(22),
        )
        handle = _sheet_handle()
        card.add_widget(handle)
        scroll = style_scrollview(ScrollView(do_scroll_x=False))
        body = FlowLabel(text=text, font_size='14sp')
        scroll.add_widget(body)
        card.add_widget(scroll)
        actions = BoxLayout(orientation='vertical', size_hint_y=None, spacing=dp(8))
        actions.bind(minimum_height=actions.setter('height'))
        for button in buttons:
            if button.parent is not None: button.parent.remove_widget(button)
            actions.add_widget(button)
        cancel = ModernButton(text=close_label, font_size='13sp', btn_color=C_SURFACE_CONTAINER,
                              size_hint_y=None, height=dp(52), radius_val=dp(20))
        cancel.bind(on_press=self.dismiss_actions)
        actions.add_widget(cancel)
        card.add_widget(actions)
        popup.add_widget(card)
        _fit_popup(popup, body, handle, actions)
        def closed(*args):
            if self._popup is popup: self._popup = None
            cancel_widget_animations(scroll)
            for button in buttons:
                if button.parent is actions: actions.remove_widget(button)
            if on_dismiss is not None: on_dismiss()
        popup.bind(on_dismiss=closed)
        self._popup = popup
        popup.open(animation=False)
        return popup

    def _choice(self, title, callback, color=C_SURFACE_CONTAINER, disabled=False):
        button = ModernButton(text=title, btn_color=color, disabled=disabled,
                              font_size='13sp', size_hint_y=None, height=dp(52), radius_val=dp(20))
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
            self._choice('Oku', lambda: choose('read'), C_PRIMARY_CONTAINER, not summary.is_complete),
            self._choice('EPUB Paylaş', lambda: choose('share'), C_SURFACE_CONTAINER, not summary.is_complete),
            self._choice('Okunmadı Yap' if is_read else 'Okundu İşaretle', lambda: choose('toggle_read')),
            self._choice('Çeviri İçin Seç', lambda: choose('select')),
            self._choice('Kaydı Sil…', lambda: choose('delete'), C_DANGER),
        ]
        self._open_popup(text, buttons, close_label='Kapat')

    def show_omnibus_actions(self, record, choose):
        src_lbl = 'WCT' if record.source_type == 'wct' else ('Syosetu' if record.source_type == 'syosetu' else 'EPUB')
        arc_part = f' · Arc {record.arc_number}' if record.arc_number > 0 else ''
        text = f'{src_lbl}{arc_part} · Omnibus EPUB\n\n{record.title}\n\n{record.filename}'
        can_rebuild = record.arc_number > 0 and record.source_type in ('wct', 'syosetu')
        buttons = [
            self._choice('Oku (Harici EPUB)', lambda: choose('read'), C_PRIMARY),
            self._choice('EPUB Paylaş', lambda: choose('share'), C_PRIMARY_CONTAINER),
            self._choice('Yeniden Oluştur (Güncelle)', lambda: choose('rebuild'), C_SURFACE_CONTAINER, not can_rebuild),
            self._choice('Omnibus Dosyasını Sil…', lambda: choose('delete'), C_DANGER),
        ]
        self._open_popup(text, buttons, close_label='Kapat')

    def show_omnibus_delete_confirmation(self, record, confirm):
        text = (
            f'{record.title}\n\n{record.filename}\n\n'
            'Bu Omnibus EPUB dosyası silinsin mi? Tekil bölüm çeviri kayıtları korunur.'
        )
        self._open_popup(text, [self._choice('Dosyayı Sil', confirm, C_DANGER)], close_label='Vazgeç')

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
                C_PRIMARY_CONTAINER,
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
        popup = ModalView(
            size_hint=(.96, .78), pos_hint={'center_x': 0.5, 'y': 0.01},
            auto_dismiss=True, background='', background_color=(0, 0, 0, 0.72),
        )
        card = CardBox(
            orientation='vertical', bg_color=C_CARD, border_color=C_HAIRLINE,
            padding=dp(16), spacing=dp(10), radius_val=dp(22),
        )
        handle = _sheet_handle()
        card.add_widget(handle)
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

        def do_sync(_):
            self.dismiss_actions()
            self.controller._on_sync_glossary_now()

        content.add_widget(_button('Sözlük ve Karakterleri Şimdi Tara', do_sync, C_PRIMARY_CONTAINER, radius_val=dp(20)))
        content.add_widget(_button('Özel Terimleri Dışa Aktar (JSON)', do_export, C_PRIMARY, radius_val=dp(20)))
        content.add_widget(_button('Yedekten İçe Aktar (Birleştir)', do_import, C_SURFACE_CONTAINER, radius_val=dp(20)))
        scroll.add_widget(content)
        card.add_widget(scroll)
        close = _button('Kapat', self.dismiss_actions, C_SURFACE_CONTAINER, radius_val=dp(20))
        card.add_widget(close)
        popup.add_widget(card)
        _fit_popup(popup, content, handle, title_label, close)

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
        heading = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
        title = Label(text='Sözlük', font_size='20sp', bold=True, color=C_TEXT,
                      halign='left', valign='middle', markup=False)
        title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        self.btn_quick_add_term = ModernButton(
            text='+ Ekle', font_size='12sp', btn_color=C_PRIMARY_CONTAINER,
            size_hint=(None, None), size=(dp(78), dp(48)),
            radius_val=dp(18), visual_inset=dp(6),
        )
        self.btn_quick_add_term.bind(
            on_release=lambda *_: setattr(self.add_term, 'expanded', not self.add_term.expanded)
        )
        btn_tools = ModernButton(text='⋮', font_size='22sp', btn_color=C_CARD,
                                 size_hint_x=None, width=dp(48), radius_val=dp(16), visual_inset=dp(6))
        btn_tools.bind(on_release=lambda *_: self.show_tools())
        heading.add_widget(title)
        heading.add_widget(self.btn_quick_add_term)
        heading.add_widget(btn_tools)
        root.add_widget(heading)

        self.gl_search_input = ModernInput(
            hint_text='JP/EN veya Türkçe terim ara',
            clearable=True,
            size_hint_y=None,
            height=dp(48),
            radius_val=dp(14),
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
                btn_color=C_PRIMARY_CONTAINER if name == 'all' else C_CARD,
                border_color=C_TRANSPARENT if name == 'all' else C_HAIRLINE,
                radius_val=dp(18),
                visual_inset=dp(5),
            )
            btn.bind(on_release=lambda _, n=name: self.set_filter(n))
            filters.add_widget(btn)
            self.gl_filter_buttons[name] = btn
        root.add_widget(filters)

        self.gl_sync_card = CardBox(
            orientation='vertical',
            bg_color=C_CARD,
            border_color=C_HAIRLINE,
            radius_val=dp(14),
            padding=[dp(10), dp(8)],
            spacing=dp(4),
            size_hint_y=None,
        )
        self.gl_sync_card.bind(minimum_height=self.gl_sync_card.setter('height'))
        sync_top = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(48), spacing=dp(8))
        self.gl_sync_countdown_lbl = FlowLabel(
            text='Oto tarama: İlk tarama bekliyor',
            font_size='12sp',
            bold=True,
            color=C_TEXT,
            pos_hint={'center_y': 0.5},
        )
        self.btn_sync_glossary_now = ModernButton(
            text='Şimdi Tara',
            font_size='12sp',
            btn_color=C_PRIMARY_CONTAINER,
            size_hint=(None, None),
            size=(dp(100), dp(48)),
            radius_val=dp(18),
            visual_inset=dp(6),
            pos_hint={'center_y': 0.5},
        )
        self.btn_sync_glossary_now.bind(on_release=self.controller._on_sync_glossary_now)
        sync_top.add_widget(self.gl_sync_countdown_lbl)
        sync_top.add_widget(self.btn_sync_glossary_now)
        self.gl_sync_card.add_widget(sync_top)
        self.gl_sync_detail_lbl = FlowLabel(
            text='WCT MoS + yeni EN/JP bölümleri haftalık taranır.',
            font_size='11sp',
            color=C_MUTED,
        )
        self.gl_sync_card.add_widget(self.gl_sync_detail_lbl)
        root.add_widget(self.gl_sync_card)

        self.gl_status_lbl = FlowLabel(text='Sözlük hazır.', font_size='12sp', color=C_MUTED)
        root.add_widget(self.gl_status_lbl)

        self.add_term = Disclosure('Özel terim ekle', self._build_add_term)
        root.add_widget(self.add_term)

        self.gl_rv = style_scrollview(RecycleView(do_scroll_x=False, scroll_type=['content', 'bars']))
        self.gl_layout = RecycleBoxLayout(
            default_size=(None, dp(66)),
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
            for widget in (self._glossary_heading, self._glossary_filters, self.gl_sync_card, self.gl_status_lbl):
                if widget.parent is root:
                    root.remove_widget(widget)
            if not self.add_term.expanded and self.add_term.parent is root:
                root.remove_widget(self.add_term)
        else:
            ordered = (self._glossary_heading, self.gl_search_input, self._glossary_filters,
                       self.gl_sync_card, self.gl_status_lbl, self.add_term, self.gl_rv)
            missing = any(w.parent is not root for w in ordered)
            if missing:
                root.clear_widgets()
                for w in ordered:
                    root.add_widget(w)

    def set_filter(self, name: str):
        self._filter = name
        for key, button in self.gl_filter_buttons.items():
            button.btn_color = C_PRIMARY_CONTAINER if name == key else C_CARD
            button.border_color = C_TRANSPARENT if name == key else C_HAIRLINE
        self.controller.refresh_glossary_list()
        if hasattr(self.controller, '_save_ui_pref'):
            self.controller._save_ui_pref('ui_glossary_filter', name)

    def ensure_term_content(self):
        return self.add_term.content

    def _build_add_term(self):
        add = _stack()
        add.add_widget(FlowLabel(text='Özel terimler çevirilerde öncelikli kullanılır. Mevcut bir terimi düzenlemek için aynı kaynak adı girin.', font_size='12sp', color=C_MUTED))
        self.gl_src_input = ModernInput(hint_text='Kaynak terim (JP/EN)', clearable=True, size_hint_y=None, height=dp(50), radius_val=dp(14))
        self.gl_tr_input = ModernInput(hint_text='Türkçe karşılığı', clearable=True, size_hint_y=None, height=dp(50), radius_val=dp(14))
        add.add_widget(self.gl_src_input)
        add.add_widget(self.gl_tr_input)
        self.btn_gl_save_term = _button('Terimi Kaydet', self.controller._on_add_glossary_term, C_PRIMARY, radius_val=dp(20))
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
        popup = ModalView(
            size_hint=(.96, .78), pos_hint={'center_x': 0.5, 'y': 0.01},
            auto_dismiss=True, background='', background_color=(0, 0, 0, 0.72),
        )
        card = CardBox(
            orientation='vertical', bg_color=C_CARD, border_color=C_HAIRLINE,
            padding=dp(16), spacing=dp(10), radius_val=dp(22),
        )
        handle = _sheet_handle()
        card.add_widget(handle)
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
        close = _button('Kapat', self.dismiss_actions, C_SURFACE_CONTAINER, radius_val=dp(20))
        card.add_widget(close)
        popup.add_widget(card)
        _fit_popup(popup, content, handle, title_label, close)

        def closed(*args):
            if self._popup is popup:
                self._popup = None
            cancel_widget_animations(scroll)

        popup.bind(on_dismiss=closed)
        self._popup = popup
        popup.open(animation=False)

    def _open_choice_sheet(self, title: str, options, current_value, on_select):
        self.dismiss_actions()
        pal = _theme.get_active_theme()
        popup = ModalView(size_hint=(.92, None), auto_dismiss=True, background='', background_color=(0, 0, 0, .62))
        card = CardBox(
            orientation='vertical', bg_color=pal['surface'], border_color=pal['border'],
            padding=dp(16), spacing=dp(8), radius_val=dp(24),
        )
        handle = CardBox(
            bg_color=pal['border'], border_color=C_TRANSPARENT, radius_val=dp(2),
            size_hint=(None, None), size=(dp(36), dp(4)), pos_hint={'center_x': .5},
        )
        title_label = FlowLabel(text=title, font_size='15sp', bold=True, color=pal['text'])
        card.add_widget(handle)
        card.add_widget(title_label)
        scroll = style_scrollview(ScrollView(do_scroll_x=False))
        content = _stack()
        content.spacing = dp(6)
        for value, label in options:
            active = (value == current_value)
            btn = ModernButton(
                text=f'✓ {label}' if active else label,
                font_size='13sp',
                btn_color=pal['accent_soft'] if active else pal['elevated'],
                border_color=pal['accent'] if active else C_TRANSPARENT,
                size_hint_y=None, height=dp(48), radius_val=dp(16), visual_inset=dp(3),
                halign='left', valign='middle', shorten=True, shorten_from='right',
            )
            btn.padding = (dp(14), 0, dp(14), 0)
            btn.bind(size=lambda w, s: setattr(w, 'text_size', (max(1, s[0] - dp(28)), s[1])))

            def _pick(_inst, chosen=value):
                self.dismiss_actions()
                on_select(chosen)

            btn.bind(on_release=_pick)
            content.add_widget(btn)
        scroll.add_widget(content)
        card.add_widget(scroll)
        close = _button('Kapat', self.dismiss_actions, pal['elevated'], radius_val=dp(20), visual_inset=dp(4))
        card.add_widget(close)
        popup.add_widget(card)
        _fit_popup(popup, content, handle, title_label, close)

        def closed(*args):
            if self._popup is popup:
                self._popup = None
            cancel_widget_animations(scroll)

        popup.bind(on_dismiss=closed)
        self._popup = popup
        popup.open(animation=False)

    def show_theme_picker(self, *args):
        options = [
            (tid, f"{_theme.THEMES[tid]['name']} · {_theme.THEMES[tid]['subtitle']} ({_theme.THEMES[tid]['mode']})")
            for tid in _theme.THEME_ORDER
        ]
        current = getattr(self.controller, '_active_theme_id', _theme.DEFAULT_THEME_ID)
        self._open_choice_sheet(
            'Karakter Teması',
            options,
            current,
            lambda tid: self.controller.apply_character_theme(tid, persist=True),
        )

    def show_reader_theme_picker(self, *args):
        options = [('same', 'Uygulama temasıyla aynı')] + [
            (tid, f"{_theme.THEMES[tid]['name']} · {_theme.THEMES[tid]['subtitle']} ({_theme.THEMES[tid]['mode']})")
            for tid in _theme.THEME_ORDER
        ]
        current = getattr(self.controller, '_reader_theme_pref', _theme.DEFAULT_READER_THEME_PREF)
        self._open_choice_sheet(
            'Okuyucu Teması',
            options,
            current,
            lambda pref: self.controller.apply_reader_theme_pref(pref, persist=True),
        )

    def show_interval_picker(self, *args):
        options = [(int(hours), str(label)) for hours, label in CHECK_INTERVAL_OPTIONS]
        current = int(getattr(self.controller, 'check_interval_hours', 0))
        self._open_choice_sheet(
            'Yeni Bölüm Kontrol Aralığı',
            options,
            current,
            lambda hours: self.controller.set_update_check_interval(hours),
        )

    def sync_theme_summary(self, app_theme_id: str, reader_theme_pref: str):
        app_pal = _theme.get_theme(app_theme_id)
        if getattr(self, 'btn_theme_select', None) is not None:
            self.btn_theme_select.text = f"Tema: {app_pal['name']} ({app_pal['mode']})"
        if getattr(self, 'btn_reader_theme_select', None) is not None:
            pref = str(reader_theme_pref or 'same').strip().lower()
            if pref == 'same' or pref not in _theme.THEMES:
                self.btn_reader_theme_select.text = 'Okuyucu: Uygulama ile aynı'
            else:
                rpal = _theme.THEMES[pref]
                self.btn_reader_theme_select.text = f"Okuyucu: {rpal['name']} ({rpal['mode']})"

    def build_content(self):
        self._popup = None
        self._models_built = False
        root = _stack()
        root.spacing = dp(12)
        root.padding = [0, dp(4), 0, dp(24)]

        def section_card():
            box = CardBox(
                orientation='vertical', bg_color=C_CARD, border_color=C_TRANSPARENT,
                radius_val=dp(20), padding=[dp(16), dp(14)], spacing=dp(10), size_hint_y=None,
            )
            box.bind(minimum_height=box.setter('height'))
            return box

        # Section 0: Görünüm ve Karakter Teması
        appearance = section_card()
        appearance.add_widget(FlowLabel(text='Görünüm ve Karakter Teması', font_size='15sp', bold=True))
        appearance.add_widget(FlowLabel(
            text='Re:Zero karakter paletleri (koyu & sepya) tüm ekranlara anında uygulanır.',
            font_size='12sp', color=C_MUTED,
        ))
        self.btn_theme_select = _button(
            'Tema: Emilia (Koyu)', self.show_theme_picker,
            C_SURFACE_CONTAINER, button_class=SelectorButton, radius_val=dp(18), visual_inset=dp(4),
        )
        self.btn_reader_theme_select = _button(
            'Okuyucu: Uygulama ile aynı', self.show_reader_theme_picker,
            C_SURFACE_CONTAINER, button_class=SelectorButton, radius_val=dp(18), visual_inset=dp(4),
        )
        appearance.add_widget(self.btn_theme_select)
        appearance.add_widget(self.btn_reader_theme_select)
        root.add_widget(appearance)
        self.sync_theme_summary(
            getattr(self.controller, '_active_theme_id', _theme.DEFAULT_THEME_ID),
            getattr(self.controller, '_reader_theme_pref', _theme.DEFAULT_READER_THEME_PREF),
        )

        # Section 1: Bağlantı ve API Anahtarları
        api = section_card()
        api_head = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        api_title = Label(text='Bağlantı ve API Anahtarları', font_size='15sp', bold=True, color=C_TEXT,
                          halign='left', valign='middle', markup=False)
        api_title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        btn_help = ModernButton(
            text='Nasıl alınır?', font_size='11.5sp', btn_color=C_SECONDARY_CONTAINER,
            size_hint=(None, None), size=(dp(108), dp(48)), radius_val=dp(18), visual_inset=dp(6),
        )
        btn_help.bind(on_release=lambda *_: self.show_api_key_help())
        api_head.add_widget(api_title)
        api_head.add_widget(btn_help)
        api.add_widget(api_head)
        api.add_widget(FlowLabel(text='Gemini API anahtarlarını tek tek ekleyin; kayıtlı anahtarlar aşağıda listelenir.', font_size='12sp', color=C_MUTED))
        self.api_key_input = ModernInput(password=True, hint_text='Yeni API anahtarı', clearable=True, size_hint_y=None, height=dp(50), radius_val=dp(14))
        api.add_widget(self.api_key_input)
        self.btn_toggle_pw = _button('Anahtarı Göster', self.controller._toggle_api_visibility, C_SURFACE_CONTAINER, radius_val=dp(20))
        self.btn_save_key = _button('Anahtar Ekle', self.controller._save_api_key_from_ui, C_PRIMARY, radius_val=dp(20))
        api.add_widget(_row(self.btn_toggle_pw, self.btn_save_key))
        self.api_keys_list_box = _stack()
        api.add_widget(self.api_keys_list_box)
        root.add_widget(api)

        # Section 2: Model Sıralaması
        self.models_disclosure = Disclosure('Model Sıralaması', self._build_models, bg_color=C_CARD, radius_val=dp(20))
        self.models_disclosure.bind(expanded=lambda inst, val: self.controller.refresh_models_list() if val else None)
        root.add_widget(self.models_disclosure)

        # Section 3: Çeviri Hızı (compact inline stepper)
        speed = section_card()
        speed_row = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(56), spacing=dp(10))
        speed_text = BoxLayout(orientation='vertical', spacing=dp(2))
        speed_title = Label(text='Çeviri Hızı', font_size='15sp', bold=True, color=C_TEXT,
                            halign='left', valign='bottom', markup=False)
        speed_title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        speed_sub = Label(text='10–14 RPM önerilir', font_size='11.5sp', color=C_MUTED,
                          halign='left', valign='top', markup=False, shorten=True, shorten_from='right')
        speed_sub.bind(size=lambda w, v: setattr(w, 'text_size', v))
        speed_text.add_widget(speed_title)
        speed_text.add_widget(speed_sub)
        speed_capsule = CardBox(
            orientation='horizontal', bg_color=C_SURFACE_CONTAINER, border_color=C_HAIRLINE,
            radius_val=dp(26), padding=dp(2), spacing=dp(2),
            size_hint=(None, None), size=(dp(168), dp(52)), pos_hint={'center_y': 0.5},
        )
        minus = ModernButton(
            text='−', font_size='17sp', btn_color=C_SURFACE_CONTAINER,
            size_hint=(None, None), size=(dp(48), dp(48)), radius_val=dp(24),
        )
        minus.bind(on_press=lambda _: self.controller._step_rpm(-2))
        plus = ModernButton(
            text='+', font_size='17sp', btn_color=C_SURFACE_CONTAINER,
            size_hint=(None, None), size=(dp(48), dp(48)), radius_val=dp(24),
        )
        plus.bind(on_press=lambda _: self.controller._step_rpm(2))
        self.rpm_val_label = Label(
            text='12 RPM', font_size='13.5sp', bold=True, color=C_TEXT,
            halign='center', valign='middle', markup=False,
        )
        self.rpm_val_label.bind(size=lambda w, v: setattr(w, 'text_size', v))
        speed_capsule.add_widget(minus)
        speed_capsule.add_widget(self.rpm_val_label)
        speed_capsule.add_widget(plus)
        speed_row.add_widget(speed_text)
        speed_row.add_widget(speed_capsule)
        speed.add_widget(speed_row)
        root.add_widget(speed)

        # Section 4: Takip ve Arka Plan
        follow = section_card()
        follow.add_widget(FlowLabel(text='Takip ve Arka Plan', font_size='15sp', bold=True))
        self.bg_status_lbl = FlowLabel(text='Pil kısıtlaması kontrol ediliyor.', font_size='12sp', color=C_MUTED)
        follow.add_widget(self.bg_status_lbl)
        self.btn_battery = _button('Pil İzni Ver', self.controller._on_request_battery_permission, C_PRIMARY_CONTAINER, radius_val=dp(20))
        self._follow_card = follow
        follow.add_widget(self.btn_battery)
        follow.add_widget(CardBox(bg_color=C_HAIRLINE, border_color=C_TRANSPARENT, radius_val=0, size_hint_y=None, height=dp(1)))
        follow.add_widget(FlowLabel(text='Yeni bölüm takibi', font_size='13sp', bold=True))
        self.btn_interval_cycle = _button(
            'Kapalı', self.show_interval_picker,
            C_SURFACE_CONTAINER, button_class=SelectorButton, radius_val=dp(20), visual_inset=dp(4),
        )
        self.btn_check_now = _button('Şimdi Kontrol', self.controller._on_check_new_chapters_now, C_PRIMARY_CONTAINER, radius_val=dp(20))
        follow.add_widget(_row(self.btn_interval_cycle, self.btn_check_now))
        root.add_widget(follow)

        # Section 5: Gelişmiş ve Loglar
        self.log_label = FlowLabel(text='[Sistem] EMT Translator başlatıldı.\n', font_size='12sp')
        self.log_scroll = _top_aligned_log_scroll(self.log_label, dp(220))
        self._detached_widgets = (self.log_scroll,)
        self.advanced = Disclosure('Gelişmiş işlemler ve loglar', self._build_advanced, bg_color=C_CARD, radius_val=dp(20))
        root.add_widget(self.advanced)

        # Footer About & App Updates
        about = section_card()
        from .. import __version__
        self.about_info_lbl = FlowLabel(
            text=f'EMT Translator v{__version__} · Downloads/EMT_Translator',
            font_size='12sp',
            color=C_MUTED,
        )
        self.about_info_lbl.halign = 'center'
        about.add_widget(self.about_info_lbl)
        self.app_update_status_lbl = FlowLabel(
            text='GitHub Releases üzerinden günde bir kez otomatik kontrol edilir.',
            font_size='11.5sp',
            color=C_MUTED,
        )
        self.app_update_status_lbl.halign = 'center'
        about.add_widget(self.app_update_status_lbl)
        self.btn_check_app_update = _button(
            'Güncellemeleri Kontrol Et',
            self.controller._on_check_app_update_now,
            C_SURFACE_CONTAINER,
            radius_val=dp(20),
        )
        about.add_widget(self.btn_check_app_update)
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
        self.new_model_input = ModernInput(hint_text='Model adı (ör. gemini-2.5-flash)', clearable=True, size_hint_y=None, height=dp(50), radius_val=dp(14))
        edit.add_widget(self.new_model_input)
        edit.add_widget(_button('Model Ekle', self.controller._on_add_model, C_PRIMARY, radius_val=dp(20)))
        edit.add_widget(_button('Varsayılanlara Dön', self.controller._on_reset_default_models, C_SURFACE_CONTAINER, radius_val=dp(20)))
        self.model_edit = Disclosure('Model ekle / sıfırla', edit, bg_color=C_SURFACE_CONTAINER, radius_val=dp(14))
        m.add_widget(self.model_edit)
        return m

    def ensure_advanced_content(self):
        return self.advanced.content

    def _build_advanced(self):
        advanced = _stack()
        advanced.add_widget(FlowLabel(text='API ve tanılama', font_size='15sp', bold=True))
        advanced.add_widget(_button('Kayıtlı API Engellerini Yeniden Dene', self.controller._reenable_api_from_ui, C_SURFACE_CONTAINER, radius_val=dp(20)))
        advanced.add_widget(FlowLabel(text='Günlük tüketim ve bekleme süreleri korunur.', font_size='12sp', color=C_MUTED))
        advanced.add_widget(FlowLabel(text='Sistem logları', font_size='15sp', bold=True))
        self.btn_copy_log = _button('Kopyala', self.controller._copy_logs_to_clipboard, C_SURFACE_CONTAINER, radius_val=dp(18))
        clear = _button('Temizle', self.controller._clear_logs, C_SURFACE_CONTAINER, radius_val=dp(18))
        advanced.add_widget(_row(self.btn_copy_log, clear))
        advanced.add_widget(self.log_scroll)
        bench_box = _stack()
        bench_box.add_widget(FlowLabel(text='Geliştirici tanılama aracı: geçici klasörde 100–5000 sahte bölümle disk hızı ölçer; API harcamaz.', font_size='11.5sp', color=C_MUTED))
        self.btn_benchmark = _button('Yerel Hız Testi', self.controller._on_checkpoint_benchmark, C_SURFACE_HIGH, radius_val=dp(18))
        self.btn_copy_benchmark = _button('Raporu Kopyala', self.controller._copy_benchmark_report, C_SURFACE_HIGH, disabled=True, radius_val=dp(18))
        bench_box.add_widget(_row(self.btn_benchmark, self.btn_copy_benchmark))
        self.benchmark_disclosure = Disclosure('Geliştirici hız testi', bench_box, bg_color=C_SURFACE_CONTAINER, radius_val=dp(14))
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
        self.arc_select = _button(
            'Arc 7', lambda _: self.show_arcs(), C_PRIMARY_CONTAINER,
            button_class=SelectorButton, radius_val=dp(20), visual_inset=dp(2),
        )
        self.arc_select.size_hint_x = .42
        self.vol_select = _button(
            'Tüm Ciltler', lambda _: self.show_volumes(), C_CARD,
            button_class=SelectorButton, border_color=C_HAIRLINE, radius_val=dp(20), visual_inset=dp(2),
        )
        self.vol_select.size_hint_x = .58
        root.add_widget(_row(self.arc_select, self.vol_select))

        self.gallery_subtitle_lbl = FlowLabel(text='', color=C_MUTED, font_size='11.5sp')
        root.add_widget(self.gallery_subtitle_lbl)

        heading = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(4))
        title = Label(text='İllüstrasyonlar', font_size='17sp', bold=True, color=C_TEXT,
                      halign='left', valign='middle', markup=False)
        title.bind(size=lambda w, v: setattr(w, 'text_size', v))
        self.total_label = Label(text='0 görsel', font_size='11.5sp', color=C_MUTED,
                                 size_hint_x=None, width=dp(74), markup=False)
        self.total_label.bind(texture_size=lambda widget, size: setattr(
            widget, 'width', max(dp(74), size[0] + dp(8))))
        menu = ModernButton(text='⋮', font_size='22sp', btn_color=C_CARD,
                            size_hint_x=None, width=dp(48), radius_val=dp(16), visual_inset=dp(6))
        menu.bind(on_release=lambda *_: self.show_operations())
        heading.add_widget(title)
        heading.add_widget(self.total_label)
        heading.add_widget(menu)
        root.add_widget(heading)

        self._gallery_root = root
        self._empty_box = CardBox(orientation='vertical', bg_color=C_CARD, border_color=C_HAIRLINE,
                                  radius_val=dp(20), padding=dp(16), spacing=dp(10), size_hint_y=None)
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
            radius_val=dp(22),
        )
        self._empty_box.add_widget(self.btn_gallery_empty_fetch)

        self.gallery_rv = style_scrollview(RecycleView(do_scroll_x=False, scroll_type=['content', 'bars']))
        self.gallery_layout = RecycleGridLayout(
            cols=2,
            default_size=(None, dp(245)),
            default_size_hint=(1, None),
            size_hint_y=None,
            spacing=dp(10),
            padding=[0, dp(4), 0, dp(12)],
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
        popup = ModalView(
            size_hint=(.96, .78), pos_hint={'center_x': 0.5, 'y': 0.01},
            auto_dismiss=True, background='', background_color=(0, 0, 0, 0.72),
        )
        card = CardBox(
            orientation='vertical', bg_color=C_CARD, border_color=C_HAIRLINE,
            padding=dp(16), spacing=dp(10), radius_val=dp(22),
        )
        handle = _sheet_handle()
        card.add_widget(handle)
        title_label = FlowLabel(text=title, font_size='17sp', bold=True)
        card.add_widget(title_label)
        scroll = style_scrollview(ScrollView(do_scroll_x=False))
        if content.parent is not None:
            content.parent.remove_widget(content)
        scroll.add_widget(content)
        card.add_widget(scroll)
        close = _button('Kapat', self.dismiss_actions, C_SURFACE_CONTAINER, radius_val=dp(20))
        card.add_widget(close)
        popup.add_widget(card)
        _fit_popup(popup, content, handle, title_label, close)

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
            color = C_PRIMARY_CONTAINER if arc == self.controller.gallery_selected_arc else C_SURFACE_CONTAINER

            def choose(_, arc=arc):
                self.dismiss_actions()
                self.controller._set_gallery_arc(arc)

            content.add_widget(_button(text, choose, color, radius_val=dp(18)))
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
            C_PRIMARY_CONTAINER if selected is None else C_SURFACE_CONTAINER,
            radius_val=dp(18),
        ))
        for vol in self._available_volumes:
            def choose_vol(_, vol=vol):
                self.dismiss_actions()
                self.controller._set_gallery_volume(vol)

            content.add_widget(_button(
                f'Light Novel Cilt {vol}',
                choose_vol,
                C_PRIMARY_CONTAINER if selected == vol else C_SURFACE_CONTAINER,
                radius_val=dp(18),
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

        content.add_widget(_button("Wiki'den Yenile", do_refresh, C_PRIMARY, radius_val=dp(20)))
        content.add_widget(_button('Görsel Önbelleğini Temizle', do_clear, C_DANGER, radius_val=dp(20)))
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
                          background='', background_color=(0.02, 0.03, 0.04, 0.99))
        card = CardBox(orientation='vertical', bg_color=C_BG_DEEP,
                       border_color=C_TRANSPARENT, padding=[dp(12), dp(12), dp(12), dp(14)],
                       spacing=dp(8), radius_val=0)

        header = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        title_lbl = Label(
            text=f'{item.title}  ({index + 1}/{len(items)})',
            font_size='14.5sp', bold=True, color=C_TEXT,
            halign='left', valign='middle', shorten=True, shorten_from='right', markup=False,
        )
        title_lbl.bind(size=lambda w, v: setattr(w, 'text_size', v))
        close_btn = ModernButton(text='×', size_hint=(None, None), size=(dp(48), dp(48)),
                                 font_size='20sp', btn_color=C_SURFACE_CONTAINER,
                                 radius_val=dp(24), visual_inset=dp(4))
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

        bottom_bar = CardBox(
            orientation='horizontal', bg_color=C_CARD, border_color=C_HAIRLINE,
            radius_val=dp(22), padding=[dp(8), dp(4)], size_hint_y=None, height=dp(56), spacing=dp(6),
        )
        save_btn = _button('Kaydet', lambda _: (
            self._fullscreen_on_save(self._fullscreen_index)
            if callable(getattr(self, '_fullscreen_on_save', None)) else None
        ), C_SURFACE_CONTAINER, radius_val=dp(18), visual_inset=dp(2))
        share_btn = _button('Paylaş', lambda _: (
            self._fullscreen_on_share(self._fullscreen_index)
            if callable(getattr(self, '_fullscreen_on_share', None)) else None
        ), C_SURFACE_CONTAINER, radius_val=dp(18), visual_inset=dp(2))
        prev_btn = ModernButton(
            text='‹', font_size='20sp', btn_color=C_SURFACE_CONTAINER,
            size_hint=(None, None), size=(dp(48), dp(48)), radius_val=dp(18), visual_inset=dp(2),
        )
        prev_btn.bind(on_release=lambda *_: (
            self._fullscreen_on_navigate(self._fullscreen_index - 1)
            if callable(getattr(self, '_fullscreen_on_navigate', None)) else None
        ))
        next_btn = ModernButton(
            text='›', font_size='20sp', btn_color=C_PRIMARY_CONTAINER,
            size_hint=(None, None), size=(dp(48), dp(48)), radius_val=dp(18), visual_inset=dp(2),
        )
        next_btn.bind(on_release=lambda *_: (
            self._fullscreen_on_navigate(self._fullscreen_index + 1)
            if callable(getattr(self, '_fullscreen_on_navigate', None)) else None
        ))
        prev_btn.disabled = index <= 0
        next_btn.disabled = index >= len(items) - 1
        bottom_bar.add_widget(save_btn)
        bottom_bar.add_widget(share_btn)
        bottom_bar.add_widget(prev_btn)
        bottom_bar.add_widget(next_btn)
        card.add_widget(bottom_bar)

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

    def set_fullscreen_status(self, message: str):
        if self._popup is not None and self._fullscreen_meta is not None:
            self._fullscreen_meta.text = str(message or '')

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

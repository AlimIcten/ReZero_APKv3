"""Presentation theme, text formatting and reusable Kivy widgets."""
import re
from collections import OrderedDict
from math import hypot
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from kivy.animation import Animation
from kivy.app import App
from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.core.image import Image as CoreImage
from kivy.core.window import Window
from kivy.graphics import Color, Line, Mesh, Rectangle, RoundedRectangle
from kivy.loader import Loader
from kivy.metrics import dp, sp
from kivy.properties import BooleanProperty, ListProperty, NumericProperty, OptionProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.properties import StringProperty, ObjectProperty
from kivy.uix.recycleboxlayout import RecycleBoxLayout
from kivy.uix.recycleview import RecycleView
from kivy.uix.recycleview.views import RecycleDataViewBehavior
from kivy.uix.screenmanager import NoTransition, Screen, ScreenManager
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget
from kivy.utils import platform

from . import theme as _theme
from .theme import (
    C_BG, C_BG_DEEP, C_SURFACE_LOW, C_CARD, C_SURFACE_CONTAINER, C_SURFACE_HIGH,
    C_CARD_BORDER, C_HAIRLINE, C_TRANSPARENT, C_INPUT_BG,
    C_PRIMARY, C_PRIMARY_CONTAINER, C_ON_PRIMARY_CONTAINER,
    C_SECONDARY_CONTAINER, C_ON_SECONDARY_CONTAINER,
    C_ACCENT, C_NAV_PILL, C_SECONDARY,
    C_SUCCESS, C_WARNING, C_DANGER, C_SUCCESS_TEXT, C_WARNING_TEXT, C_DANGER_TEXT,
    C_TEXT, C_MUTED, C_DARK_TEXT, C_DISABLED, TEXT_SIZE, foreground_for,
)

CJK_FONT_NAME = "Roboto"

_SYMBOL_REPLACEMENTS = {
    "🔒": "[Kilit]",
    "🔓": "[Kilit]",
    "⏳": "[Bekleme]",
    "⚡": "[Uyarı]",
    "✨": "[Yeni]",
    "✓": "[OK]",
    "✔": "[OK]",
    "✗": "[X]",
    "✘": "[X]",
    "•": "-",
}

_UNSUPPORTED_EMOJI_RE = re.compile(r"[\U00010000-\U0010ffff]")

_CJK_RUN_RE = re.compile(r"([　-ヿ㐀-䶿一-鿿＀-￯]+)")

CATEGORY_TR_MAP: Dict[str, Tuple[str, tuple]] = {
    "characters": ("KARAKTER", (0.20, 0.30, 0.45, 1)),
    "locations": ("MEKAN", (0.16, 0.36, 0.40, 1)),
    "abilities": ("YETENEK", (0.36, 0.24, 0.38, 1)),
    "terms": ("TERİM", C_SECONDARY),
    "honorifics": ("UNVAN", (0.38, 0.31, 0.19, 1)),
    "user": ("ÖZEL", C_SUCCESS),
    "özel": ("ÖZEL", C_SUCCESS),
}

def _sanitize_ui_text(text: str, use_markup: bool = False) -> str:
    """Desteklenmeyen renkli emojileri temizler, Türkçe ve Japonca karakterleri olduğu gibi korur."""
    if not text:
        return ""
    out = str(text)
    for sym, repl in _SYMBOL_REPLACEMENTS.items():
        if sym in out:
            out = out.replace(sym, repl)
    out = _UNSUPPORTED_EMOJI_RE.sub("", out)
    return out

def _format_simple_log(clean_line: str) -> Optional[str]:
    """
    Ana ekrandaki (Çeviri sekmesi) mini log kutusu için karmaşık teknik logları filtreler;
    yalnızca kullanıcı için anlamlı, kısa ve sade mesajları döndürür.
    (Detaylı teknik logların tamamı Ayarlar sekmesinde görünmeye devam eder).
    """
    s = clean_line.strip()
    if not s:
        return None
    low = s.lower()

    # Ana ekranda gizlenecek teknik detay satırları
    noisy_keywords = (
        "apikeymanager hazır",
        "fihristi taranıyor",
        "bölüm linki hafızaya alındı",
        "fihrist çekildi:",
        "syosetu bölüm fihristi yükleniyor",
        "wakelock",
        "mediastore",
        "kayıt konumu:",
        "kayıtlı api anahtarı yüklendi",
        "checkpoint [",
        "izin kontrolü",
        "sistem izinleri onaylandı",
    )
    if any(k in low for k in noisy_keywords):
        return None

    # Uzun mesajları ana ekran için sadeleştir
    if "bölüm indiriliyor:" in low:
        return f"> {s.split('(')[0].strip()}"
    if "bölüm" in low and "çekildi:" in low:
        # Örn: Bölüm 787 çekildi: 'Başlık' (354 paragraf)
        return f"> {s}"
    if "wct uyarısı" in low and "syosetu" in low:
        return "> WCT'de bulunamadı, Syosetu (JP) kaynağına geçiliyor..."
    if len(s) > 95:
        return s[:92] + "..."
    return s

def _init_cjk_font_safe():
    """
    Hem Türkçe (Roboto-Bold) hem Japonca karakterleri barındıran birleşik
    fonts/emt_merged.ttf fontunu Kivy varsayılan fontu olarak kaydeder.
    """
    global CJK_FONT_NAME
    try:
        from kivy.core.text import LabelBase
        base_dir = Path(__file__).resolve().parents[2]
        merged_fp = base_dir / "fonts" / "emt_merged.ttf"
        if merged_fp.exists():
            f_str = str(merged_fp)
            LabelBase.register(
                name="Roboto",
                fn_regular=f_str,
                fn_bold=f_str,
                fn_italic=f_str,
                fn_bolditalic=f_str,
            )
            CJK_FONT_NAME = "Roboto"
    except Exception:
        CJK_FONT_NAME = "Roboto"

class CrystalMark(Widget):
    """Small static geometric crystal drawn in local canvas; never consumes touches."""
    tint = ListProperty(C_ACCENT)

    def __init__(self, **kwargs):
        kwargs.setdefault('tint', list(_theme.C_ACCENT))
        super().__init__(**kwargs)
        with self.canvas:
            self._ink = Color(*self.tint)
            self._outline = Line(width=dp(1.25), close=True)
            self._middle = Line(width=dp(1.0))
            self._facets = Line(width=dp(1.0))
        self.bind(pos=self._redraw, size=self._redraw, tint=self._redraw)
        self._redraw()

    def apply_theme(self, pal):
        self.tint = list(pal['accent'])

    def _redraw(self, *args):
        inset = min(dp(2), max(0.0, self.width / 2.0), max(0.0, self.height / 2.0))
        left, right = self.x + inset, self.right - inset
        bottom, top = self.y + inset, self.top - inset
        center = self.center_x
        w = max(0.0, right - left)
        h = max(0.0, top - bottom)
        self._ink.rgba = self.tint
        self._outline.points = (
            center, top,
            right, bottom + h * 0.72,
            right, bottom + h * 0.28,
            center, bottom,
            left, bottom + h * 0.28,
            left, bottom + h * 0.72,
        )
        self._middle.points = (
            center, top - h * 0.14,
            left + w * 0.26, self.center_y,
            center, bottom + h * 0.14,
        )
        self._facets.points = (
            center, top - h * 0.14,
            left + w * 0.74, self.center_y,
            center, bottom + h * 0.14,
        )


_ICON_PATHS = {
    'translate': ((2, 5, 15, 5), (8, 2, 8, 5), (4, 7, 11, 15),
                  (12, 6, 7, 13, 2, 17), (13, 21, 18, 9, 23, 21), (15, 17, 21, 17)),
    'toc': ((7, 5, 22, 5), (7, 12, 22, 12), (7, 19, 22, 19),
            (2, 5, 3, 5), (2, 12, 3, 12), (2, 19, 3, 19)),
    'gallery': ((3, 4, 21, 4, 21, 20, 3, 20, 3, 4),
                (4, 8, 9, 14, 13, 10, 17, 15, 20, 8),
                (8, 17, 10, 17)),
    'library': ((2, 4, 7, 3, 12, 5, 17, 3, 22, 4, 22, 20, 17, 19, 12, 21,
                 7, 19, 2, 20, 2, 4), (12, 5, 12, 21)),
    'models': ((4, 2, 20, 2, 20, 22, 4, 22, 4, 2), (1, 7, 6, 7),
               (1, 12, 6, 12), (1, 17, 6, 17), (9, 8, 12, 16, 15, 8), (10, 11, 14, 11)),
    'settings': (
        (12, 5, 17, 7, 19, 12, 17, 17, 12, 19, 7, 17, 5, 12, 7, 7, 12, 5),
        (12, 9, 14.5, 12, 12, 15, 9.5, 12, 12, 9),
        (12, 2, 12, 5), (12, 19, 12, 22),
        (2, 12, 5, 12), (19, 12, 22, 12),
        (5, 5, 7.2, 7.2), (16.8, 16.8, 19, 19),
        (19, 5, 16.8, 7.2), (7.2, 16.8, 5, 19),
    ),
    'back': ((19, 12, 5, 12), (12, 19, 5, 12, 12, 5)),
}


@lru_cache(maxsize=32)
def _local_icon_mesh(kind, width, height, stroke):
    vertices, indices = [], []
    if width <= 0 or height <= 0:
        return (), ()
    for path in _ICON_PATHS[kind]:
        points = [(path[i] * width / 24, path[i + 1] * height / 24)
                  for i in range(0, len(path), 2)]
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            dx, dy = x2 - x1, y2 - y1
            length = hypot(dx, dy)
            if not length:
                continue
            nx, ny = -dy / length * stroke, dx / length * stroke
            start = len(vertices) // 4
            for x, y in ((x1 + nx, y1 + ny), (x1 - nx, y1 - ny),
                         (x2 + nx, y2 + ny), (x2 - nx, y2 - ny)):
                vertices.extend((x, y, 0, 0))
            indices.extend((start, start + 1, start + 2, start + 2, start + 1, start + 3))
    return tuple(vertices), tuple(indices)


def _icon_mesh(kind, x, y, width, height):
    local, indices = _local_icon_mesh(kind, width, height, dp(.72))
    vertices = []
    for index in range(0, len(local), 4):
        vertices.extend((x + local[index], y + local[index + 1], 0, 0))
    return vertices, list(indices)


class LineIcon(Widget):
    kind = OptionProperty('library', options=tuple(_ICON_PATHS))
    tint = ListProperty(C_MUTED)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        with self.canvas:
            self._ink = Color(*self.tint)
            self._mesh = Mesh(vertices=[], indices=[], mode='triangles')
        self.bind(pos=self._redraw, size=self._redraw, kind=self._redraw,
                  tint=lambda widget, color: setattr(self._ink, 'rgba', color))
        self._redraw()

    def _redraw(self, *args):
        self._mesh.vertices, self._mesh.indices = _icon_mesh(self.kind, self.x, self.y,
                                                           self.width, self.height)


class NavigationButton(ButtonBehavior, Widget):
    """One touch target and label; its parent batches all icon/background drawing."""
    active = BooleanProperty(False)

    def __init__(self, text, kind, **kwargs):
        super().__init__(**kwargs)
        self.kind = kind
        self.label = Label(text=text, font_size='10sp', color=(1, 1, 1, 1), halign='center',
                           valign='middle', size_hint=(None, None), markup=False,
                           shorten=True, shorten_from='right', max_lines=1)
        # Tint the existing white glyph texture on the canvas. Label.color
        # would rasterize and upload the same text again on every tab change.
        self._label_ink = next(item for item in self.label.canvas.children if isinstance(item, Color))
        self.add_widget(self.label)
        self.bind(pos=self._layout_label, size=self._layout_label,
                  active=self._paint, state=self._paint, parent=self._paint)
        self._layout_label()

    def _layout_label(self, *args):
        self.label.pos = (self.x + dp(2), self.y + dp(1))
        self.label.size = (max(0, self.width - dp(4)), sp(32))
        self.label.text_size = (self.label.width, self.label.height)
        self._paint()

    def _paint(self, *args):
        self._label_ink.rgba = _theme.C_ACCENT if self.active else _theme.C_MUTED
        if self.parent is not None and hasattr(self.parent, '_update_icons'):
            self.parent._update_icons()

    def apply_theme(self, pal):
        self._paint()


class HeaderIconButton(NavigationButton):
    """48dp header icon button preserving NavigationButton label/ink contracts."""
    show_dot = BooleanProperty(False)
    bg_color = ListProperty(C_TRANSPARENT)

    def __init__(self, text='Ayarlar', kind='settings', **kwargs):
        kwargs.setdefault('size_hint', (None, None))
        kwargs.setdefault('size', (dp(48), dp(48)))
        super().__init__(text, kind, **kwargs)
        self.label.opacity = 0.0
        with self.canvas.before:
            self._bg_c = Color(*C_TRANSPARENT)
            self._bg_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(20)])
            self._icon_c = Color(*C_MUTED)
            self._icon_mesh = Mesh(vertices=[], indices=[], mode='triangles')
            self._dot_c = Color(0, 0, 0, 0)
            self._dot_rect = RoundedRectangle(pos=self.pos, size=(dp(8), dp(8)), radius=[dp(4)])
        self.bind(pos=self._paint, size=self._paint, show_dot=self._paint,
                  bg_color=self._paint, active=self._paint, state=self._paint)
        self._paint()

    def _layout_label(self, *args):
        self.label.pos = (self.x + dp(2), self.y + dp(1))
        self.label.size = (max(0, self.width - dp(4)), sp(32))
        self.label.text_size = (self.label.width, self.label.height)
        self._paint()

    def _paint(self, *args):
        super()._paint(*args)
        if not hasattr(self, '_icon_mesh'):
            return
        self.label.opacity = 0.0
        inset = dp(4)
        bg_size = (max(2.0, self.width - 2 * inset), max(2.0, self.height - 2 * inset))
        self._bg_rect.pos = (self.x + inset, self.y + inset)
        self._bg_rect.size = bg_size
        self._bg_rect.radius = [max(1.0, min(bg_size) / 2.0)]
        if self.active:
            self._bg_c.rgba = _theme.C_PRIMARY_CONTAINER
            self._icon_c.rgba = _theme.C_ACCENT
        elif self.state == 'down':
            self._bg_c.rgba = _theme.C_SURFACE_CONTAINER
            self._icon_c.rgba = _theme.C_TEXT
        else:
            self._bg_c.rgba = self.bg_color
            self._icon_c.rgba = _theme.C_MUTED
        icon_size = dp(22)
        self._icon_mesh.vertices, self._icon_mesh.indices = _icon_mesh(
            self.kind,
            self.center_x - icon_size / 2.0,
            self.center_y - icon_size / 2.0,
            icon_size,
            icon_size,
        )
        dot_d = dp(8)
        self._dot_rect.pos = (self.right - dp(14), self.top - dp(14))
        self._dot_rect.size = (dot_d, dot_d)
        self._dot_c.rgba = _theme.C_PRIMARY if self.show_dot else C_TRANSPARENT

    def apply_theme(self, pal):
        self._paint()


class CardBox(BoxLayout):
    """Material 3 surface container; separates layers by tone rather than heavy borders."""
    bg_color = ListProperty(C_CARD)
    border_color = ListProperty(C_TRANSPARENT)
    radius_val = NumericProperty(dp(16))

    def __init__(self, **kwargs):
        kwargs.setdefault('bg_color', list(_theme.C_CARD))
        super().__init__(**kwargs)
        with self.canvas.before:
            self._bg_c = Color(*self.bg_color)
            self._bg_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[self.radius_val])
            self._bd_c = Color(*self.border_color)
            self._bd_line = Line(
                rounded_rectangle=(self.x, self.y, self.width, self.height, self.radius_val),
                width=dp(1),
            )
        self.bind(pos=self._update_canvas, size=self._update_canvas, radius_val=self._update_canvas)
        self.bind(bg_color=self._update_colors, border_color=self._update_colors)

    def _update_canvas(self, *args):
        r = max(1.0, float(self.radius_val))
        w = max(2.0, float(self.width))
        h = max(2.0, float(self.height))
        self._bg_rect.pos = self.pos
        self._bg_rect.size = (w, h)
        self._bg_rect.radius = [r]
        if self.border_color and len(self.border_color) >= 4 and self.border_color[3] > 0:
            self._bd_line.rounded_rectangle = (self.x, self.y, w, h, r)

    def _update_colors(self, *args):
        self._bg_c.rgba = self.bg_color
        self._bd_c.rgba = self.border_color
        if self.border_color and len(self.border_color) >= 4 and self.border_color[3] > 0:
            self._update_canvas()

class DividerLine(Widget):
    """Minimal 1dp horizontal hairline separator."""
    def __init__(self, color=None, **kwargs):
        kwargs.setdefault('size_hint_y', None)
        kwargs.setdefault('height', dp(1))
        super().__init__(**kwargs)
        with self.canvas:
            self._c = Color(*(color if color is not None else _theme.C_DIVIDER))
            self._rect = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *args):
        self._rect.pos = self.pos
        self._rect.size = (max(0.0, float(self.width)), max(0.0, float(self.height)))

    def apply_theme(self, pal):
        self._c.rgba = pal['divider']


class NavigationBar(CardBox):
    """v3 Modern Minimal floating pill navigation bar with sliding active pill."""
    compact = BooleanProperty(False)

    def __init__(self, **kwargs):
        kwargs.setdefault('bg_color', _theme.C_NAV_BG)
        kwargs.setdefault('border_color', _theme.C_HAIRLINE)
        kwargs.setdefault('radius_val', dp(24))
        super().__init__(**kwargs)
        self._last_active_child = None
        with self.canvas.before:
            self._sel_c = Color(*_theme.C_NAV_PILL)
            self._selection = RoundedRectangle(size=(0, 0), radius=[dp(16)])
            self._inactive_c = Color(*_theme.C_MUTED)
            self._inactive_icons = Mesh(vertices=[], indices=[], mode='triangles')
            self._active_c = Color(*_theme.C_ACCENT)
            self._active_icons = Mesh(vertices=[], indices=[], mode='triangles')
        self.bind(compact=self._update_icons, pos=self._update_icons, size=self._update_icons)

    def apply_theme(self, pal):
        self.bg_color = list(pal['nav_bg'])
        self.border_color = list(pal['border'])
        self._sel_c.rgba = pal['accent_soft']
        self._inactive_c.rgba = pal['text_muted']
        self._active_c.rgba = pal['accent']
        for child in self.children:
            if isinstance(child, NavigationButton):
                child.apply_theme(pal)
        self._update_icons(animate=False)

    def do_layout(self, *args):
        super().do_layout(*args)
        self._update_icons(animate=False)

    def _update_icons(self, *args, animate=True):
        if not hasattr(self, '_selection'):
            return
        groups = {False: ([], []), True: ([], [])}
        active = None
        active_icon_center_y = 0.0
        for child in self.children:
            if not isinstance(child, NavigationButton):
                continue
            child.label.opacity = 0 if self.compact else 1
            icon_size = dp(19)
            icon_y = child.center_y - icon_size / 2 if self.compact else child.top - dp(25)
            vertices, indices = _icon_mesh(child.kind, child.center_x - icon_size / 2,
                                          icon_y, icon_size, icon_size)
            target, elements = groups[bool(child.active)]
            offset = len(target) // 4
            target.extend(vertices)
            elements.extend(index + offset for index in indices)
            if child.active:
                active = child
                active_icon_center_y = icon_y + icon_size / 2
        self._inactive_icons.vertices, self._inactive_icons.indices = groups[False]
        self._active_icons.vertices, self._active_icons.indices = groups[True]
        if active is not None and self.height > 0:
            pill_w = min(dp(64), max(dp(38), active.width - dp(8)))
            pill_h = dp(30) if not self.compact else dp(32)
            target_pos = (active.center_x - pill_w / 2, active_icon_center_y - pill_h / 2)
            target_size = (pill_w, pill_h)
            self._selection.radius = [pill_h / 2]
            should_animate = (
                animate
                and self._last_active_child is not None
                and self._last_active_child is not active
                and self._selection.size[0] > 0
            )
            self._last_active_child = active
            Animation.cancel_all(self._selection)
            if should_animate:
                Animation(pos=target_pos, size=target_size, duration=0.18, t='out_quad').start(self._selection)
            else:
                self._selection.pos = target_pos
                self._selection.size = target_size
        else:
            Animation.cancel_all(self._selection)
            self._selection.pos = self.pos
            self._selection.size = (0, 0)


FloatingNavBar = NavigationBar


class ModernButton(ButtonBehavior, Label):
    """Köşeleri yuvarlatılmış, basılma efektli modern Kivy butonu."""
    btn_color = ListProperty(C_PRIMARY)
    border_color = ListProperty(C_TRANSPARENT)
    radius_val = NumericProperty(dp(12))
    visual_inset = NumericProperty(0)

    def __init__(self, **kwargs):
        kwargs.setdefault('btn_color', list(_theme.C_PRIMARY))
        kwargs.setdefault('font_size', f"{TEXT_SIZE['body']}sp")
        kwargs.setdefault('halign', 'center')
        kwargs.setdefault('valign', 'middle')
        kwargs['color'] = _theme.C_TEXT
        kwargs['bold'] = True
        super().__init__(**kwargs)

        with self.canvas.before:
            self._c = Color(*self.btn_color)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[self.radius_val])
            self._bd_c = Color(*self.border_color)
            self._bd_line = Line(
                rounded_rectangle=(self.x, self.y, max(2.0, self.width), max(2.0, self.height), self.radius_val),
                width=dp(1),
            )

        self.bind(
            pos=self._redraw,
            size=self._redraw,
            state=self._redraw,
            btn_color=self._redraw,
            border_color=self._redraw,
            disabled=self._redraw,
            radius_val=self._redraw,
            visual_inset=self._redraw,
        )
        self._redraw()

    def _redraw(self, *args):
        inset = min(self.visual_inset, max(0, (self.height - dp(16)) / 2))
        r = max(1.0, float(self.radius_val))
        rect_h = max(0, self.height - 2 * inset)
        self._rect.pos = (self.x, self.y + inset)
        self._rect.size = (self.width, rect_h)
        self._rect.radius = [r]
        self._bd_c.rgba = self.border_color if not self.disabled else C_TRANSPARENT
        if self.border_color and len(self.border_color) >= 4 and self.border_color[3] > 0:
            self._bd_line.rounded_rectangle = (
                self.x, self.y + inset, max(2.0, float(self.width)), max(2.0, float(rect_h)), r
            )
        if self.disabled:
            if tuple(self.btn_color) == _theme.C_SUCCESS:
                background = tuple(value * .75 for value in _theme.C_SUCCESS[:3]) + (1,)
            else:
                background = _theme.C_DISABLED
            self.color = _theme.C_MUTED
        elif self.state == "down":
            background = tuple(value * .85 for value in self.btn_color[:3]) + (1,)
            self.color = foreground_for(background)
        else:
            background = tuple(self.btn_color[:3]) + (1,)
            self.color = foreground_for(background)
        self.disabled_color = self.color
        self._c.rgba = background


class CompactPillButton(ModernButton):
    """48dp touch target with compact 40dp visual pill silhouette."""
    def __init__(self, **kwargs):
        kwargs.setdefault('font_size', '12.5sp')
        kwargs.setdefault('radius_val', dp(20))
        kwargs.setdefault('visual_inset', dp(4))
        kwargs.setdefault('size_hint_y', None)
        kwargs.setdefault('height', dp(48))
        super().__init__(**kwargs)


class SelectorButton(ModernButton):
    """A font-independent chevron for controls that open a real selection list/modal."""
    def __init__(self, **kwargs):
        kwargs.setdefault('halign', 'left')
        kwargs.setdefault('shorten', True)
        kwargs.setdefault('shorten_from', 'right')
        super().__init__(**kwargs)
        self.padding = (dp(12), 0, dp(24), 0)
        with self.canvas.after:
            self._chevron_c = Color(*_theme.C_ACCENT)
            self._chevron = Line(width=dp(1.4))
        self.bind(pos=self._layout_chevron, size=self._layout_chevron)
        self._layout_chevron()

    def apply_theme(self, pal):
        self._chevron_c.rgba = pal['accent']
        self._redraw()

    def _layout_chevron(self, *args):
        self.text_size = (max(0, self.width - dp(32)), self.height)
        x, y = self.x + self.width - dp(13), self.y + self.height / 2
        self._chevron.points = (x-dp(3), y+dp(2), x, y-dp(1), x+dp(3), y+dp(2))


class HeaderBanner(CardBox):
    """Clean v3 minimal top app bar without heavy divider clutter."""
    def __init__(self, **kwargs):
        kwargs.setdefault('bg_color', _theme.C_BG)
        kwargs.setdefault('border_color', C_TRANSPARENT)
        super().__init__(orientation='horizontal', size_hint_y=None,
                         height=dp(52), padding=[dp(10), 0, dp(6), 0],
                         spacing=dp(6), radius_val=dp(0), **kwargs)
        with self.canvas.after:
            self._bottom_div_c = Color(*_theme.C_DIVIDER)
            self._bottom_divider = Rectangle(pos=(self.x, self.y), size=(self.width, dp(1)))
        self.bind(pos=self._layout_divider, size=self._layout_divider)
        self._layout_divider()

    def apply_theme(self, pal):
        self.bg_color = list(pal['bg'])
        self._bottom_div_c.rgba = pal['divider']

    def _layout_divider(self, *args):
        self._bottom_divider.pos = (self.x, self.y)
        self._bottom_divider.size = (max(0, self.width), dp(1))

class FlowLabel(Label):
    """Plain, wrapped text whose height follows its actual scaled texture."""
    def __init__(self, **kwargs):
        kwargs.setdefault('font_size', '13sp')
        kwargs.setdefault('color', list(_theme.C_TEXT))
        super().__init__(size_hint_y=None, halign='left', valign='middle',
                         markup=False, **kwargs)
        self.bind(width=self._wrap, texture_size=self._fit)
        self._wrap()
        if not self.text:
            self._fit()

    def _wrap(self, *args):
        self.text_size = (max(1, self.width), None)

    def _fit(self, *args):
        self.height = 0 if not self.text else self.texture_size[1] + dp(6)


class Disclosure(CardBox):
    """Explicit details toggle; closed content has no touch or layout presence."""
    expanded = BooleanProperty(False)

    def __init__(self, title, content, **kwargs):
        kwargs.setdefault('bg_color', list(_theme.C_CARD))
        kwargs.setdefault('radius_val', dp(18))
        kwargs.setdefault('height', dp(20) + sp(32))
        super().__init__(orientation='vertical', size_hint_y=None,
                         padding=[dp(14), dp(2)], spacing=dp(6), **kwargs)
        self.title = title
        self._content_factory = content if callable(content) else None
        self._content = None if callable(content) else content
        self.toggle = ModernButton(text=title, btn_color=self.bg_color,
                                   size_hint_y=None, height=dp(16) + sp(32), font_size='13sp',
                                   halign='left', valign='middle', radius_val=dp(12))
        self.toggle.bind(size=lambda w, s: setattr(w, 'text_size', (max(1, s[0] - dp(28)), s[1])))
        with self.toggle.canvas.after:
            self._chevron_c = Color(*_theme.C_MUTED)
            self._chevron = Line(width=dp(1.4))
        self.toggle.bind(pos=self._layout_chevron, size=self._layout_chevron)
        self.toggle.bind(on_release=lambda *_: setattr(self, 'expanded', not self.expanded))
        self.add_widget(self.toggle)
        self.bind(minimum_height=self.setter('height'), expanded=self._sync_content)
        self._sync_content()

    def apply_theme(self, pal):
        self._chevron_c.rgba = pal['text_sec']
        self.toggle.btn_color = list(self.bg_color)
        self.toggle._redraw()

    def _layout_chevron(self, *args):
        x = self.toggle.x + self.toggle.width - dp(12)
        y = self.toggle.y + self.toggle.height / 2.0
        if self.expanded:
            self._chevron.points = (x - dp(4), y - dp(2), x, y + dp(2), x + dp(4), y - dp(2))
        else:
            self._chevron.points = (x - dp(4), y + dp(2), x, y - dp(2), x + dp(4), y + dp(2))

    @property
    def content(self):
        if self._content is None:
            self._content = self._content_factory()
            self._content_factory = None
        return self._content

    def _sync_content(self, *args):
        content = self.content if self.expanded else self._content
        if self.expanded and content.parent is None:
            self.add_widget(content)
        elif content is not None and not self.expanded and content.parent is self:
            self.remove_widget(content)
            cancel_widget_animations(content)
        self.padding = [dp(12), dp(6), dp(12), dp(12)] if self.expanded else [dp(12), dp(2)]
        self.toggle.text = self.title
        self._layout_chevron()
        if self.expanded:
            Clock.schedule_once(self._scroll_into_view, 0)

    def _scroll_into_view(self, dt=0):
        if not self.expanded:
            return
        parent = self.parent
        while parent is not None:
            if isinstance(parent, ScrollView):
                try:
                    parent.scroll_to(self, padding=dp(12), animate=False)
                except Exception:
                    pass
                break
            nxt = parent.parent
            if nxt is parent:
                break
            parent = nxt


def style_scrollview(view):
    """Apply subtle Material 3 dark scrollbar styling and smooth scroll physics consistently."""
    view.bar_width = dp(3)
    view.bar_margin = dp(2)
    view.bar_color = (*C_MUTED[:3], 0.38)
    view.bar_inactive_color = (*C_MUTED[:3], 0.08)
    view.scroll_distance = max(dp(8), 8.0)
    view.scroll_timeout = 180
    for attr in ('effect_y', 'effect_x'):
        eff = getattr(view, attr, None)
        if eff is not None and hasattr(eff, 'friction'):
            eff.friction = 0.032
            if hasattr(eff, 'edge_damping'):
                eff.edge_damping = 0.28
            if hasattr(eff, 'spring_constant'):
                eff.spring_constant = 2.8
            if hasattr(eff, 'min_velocity'):
                eff.min_velocity = 0.4
    return view


def cancel_widget_animations(widget):
    """Release only the owned tree, including detached disclosure/screens."""
    from kivy.animation import Animation
    pending, visited = [widget], set()
    while pending:
        item = pending.pop()
        if id(item) in visited:
            continue
        visited.add(id(item))
        pending.extend(item.children)
        pending.extend(getattr(item, '_detached_widgets', ()))
        if isinstance(item, ScreenManager):
            pending.extend(item.screens)
        if isinstance(item, Disclosure) and item._content is not None:
            pending.append(item._content)
        if isinstance(item, ScrollView):
            fade = getattr(item, '_bind_inactive_bar_color_ev', None)
            if fade is not None:
                fade.cancel()
        Animation.cancel_all(item)


class _ClearFieldButton(ButtonBehavior, Label):
    """Tek dokunuşla metin temizleme düğmesi."""
    def __init__(self, **kwargs):
        super().__init__(
            text="×",
            font_size="18sp",
            bold=True,
            color=C_MUTED,
            halign="center",
            valign="middle",
            size_hint=(None, 1),
            width=dp(0),
            opacity=0.0,
            disabled=True,
            markup=False,
            **kwargs,
        )
        self.bind(size=lambda w, s: setattr(w, "text_size", s))


class ModernInput(BoxLayout):
    """Yuvarlatılmış arka plan ve odak (focus) kenarlığına sahip modern TextInput."""
    focused = BooleanProperty(False)
    radius_val = NumericProperty(dp(14))

    def __init__(
        self,
        text: str = "",
        hint_text: str = "",
        password: bool = False,
        input_filter=None,
        halign: str = "left",
        on_text_validate=None,
        font_name: Optional[str] = None,
        clearable: bool = False,
        **kwargs,
    ):
        super().__init__(orientation="horizontal", padding=[dp(12), 0, dp(6) if clearable else dp(12), 0], **kwargs)
        self._clearable = bool(clearable)
        with self.canvas.before:
            self._bg_c = Color(*C_INPUT_BG)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[self.radius_val])
            self._bd_c = Color(*C_HAIRLINE)
            self._line = Line(
                rounded_rectangle=(self.x, self.y, self.width, self.height, self.radius_val),
                width=dp(1),
            )

        ti_kwargs = {
            "size": (max(1, self.width - dp(24)), self.height),
            "text": text,
            "hint_text": hint_text,
            "password": password,
            "input_filter": input_filter,
            "multiline": False,
            "background_normal": "",
            "background_active": "",
            "background_color": (0, 0, 0, 0),
            "foreground_color": C_TEXT,
            "hint_text_color": C_MUTED,
            "cursor_color": C_ACCENT,
            "font_size": f"{TEXT_SIZE['body']}sp",
            "halign": halign,
            "padding": [dp(2), 0],
        }
        if font_name:
            ti_kwargs["font_name"] = font_name

        self.ti = TextInput(**ti_kwargs)
        self.ti.bind(focus=self._on_focus)
        self.ti.bind(size=self._align_text, line_height=self._align_text)
        if on_text_validate:
            self.ti.bind(on_text_validate=on_text_validate)
        self.add_widget(self.ti)

        self.clear_btn = None
        if self._clearable:
            self.clear_btn = _ClearFieldButton()
            self.clear_btn.bind(on_release=self._on_clear_pressed)
            self.add_widget(self.clear_btn)
            self.ti.bind(text=self._sync_clear_button)
            self._sync_clear_button()

        self.bind(pos=self._update_canvas, size=self._update_canvas)

    def _sync_clear_button(self, *args):
        if self.clear_btn is None:
            return
        has_text = bool(self.ti.text)
        self.clear_btn.width = dp(34) if has_text else 0
        self.clear_btn.opacity = 1.0 if has_text else 0.0
        self.clear_btn.disabled = not has_text

    def _on_clear_pressed(self, *args):
        self.ti.text = ""

    def _align_text(self, *args):
        padding = max(0, (self.ti.height - self.ti.line_height) / 2)
        if self.ti.padding[1] != padding or self.ti.padding[3] != padding:
            self.ti.padding = [dp(2), padding, dp(2), padding]

    def _on_focus(self, instance, value):
        self.focused = value
        self._bd_c.rgba = C_ACCENT if value else C_HAIRLINE
        self._line.width = dp(1.5) if value else dp(1)
        app = App.get_running_app()
        handler = getattr(app, '_on_input_focus_changed', None) if app is not None else None
        if callable(handler):
            handler(bool(value))

    def _update_canvas(self, *args):
        w = max(2.0, float(self.width))
        h = max(2.0, float(self.height))
        r = max(1.0, float(self.radius_val))
        self._rect.pos = self.pos
        self._rect.size = (w, h)
        self._rect.radius = [r]
        self._line.rounded_rectangle = (self.x, self.y, w, h, r)

    @property
    def text(self) -> str:
        return self.ti.text

    @text.setter
    def text(self, val: str):
        self.ti.text = val

class SmoothProgressBar(Widget):
    """Özel çizilmiş yuvarlatılmış ilerleme çubuğu."""
    max_val = NumericProperty(100.0)
    val = NumericProperty(0.0)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        with self.canvas:
            self._track_c = Color(*_theme.C_SURFACE_CONTAINER)
            self._track = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(4)])
            self._fill_c = Color(*_theme.C_PRIMARY)
            self._fill = RoundedRectangle(pos=self.pos, size=(0, self.height), radius=[dp(4)])
        self.bind(pos=self._redraw, size=self._redraw, val=self._redraw, max_val=self._redraw)

    def apply_theme(self, pal):
        self._track_c.rgba = pal['elevated']
        self._fill_c.rgba = pal['accent']

    def _redraw(self, *args):
        r = max(1.0, float(self.height) / 2.0)
        self._track.pos = self.pos
        self._track.size = self.size
        self._track.radius = [r]
        ratio = 0.0
        if self.max_val > 0:
            ratio = max(0.0, min(1.0, float(self.val) / float(self.max_val)))
        fill_w = self.width * ratio
        self._fill.pos = self.pos
        self._fill.size = (fill_w, self.height)
        self._fill.radius = [r]

class StatusBadge(Label):
    """Renkli arka plana sahip durum rozeti."""
    badge_color = ListProperty(C_SECONDARY)

    def __init__(self, **kwargs):
        kwargs.setdefault('badge_color', list(_theme.C_SECONDARY))
        super().__init__(**kwargs)
        self.bold = True
        self.font_size = '10.5sp'
        self.color = _theme.C_TEXT
        self.halign = "center"
        self.valign = "middle"
        self.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        with self.canvas.before:
            self._c = Color(*self.badge_color)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(12)])
        self.bind(pos=self._redraw, size=self._redraw, badge_color=self._redraw)
        self._redraw()

    def _redraw(self, *args):
        self._c.rgba = self.badge_color
        self.color = foreground_for(tuple(self.badge_color))
        self._rect.pos = self.pos
        self._rect.size = self.size
        self._rect.radius = [max(1.0, min(float(self.height) / 2.0, dp(12)))]

class TOCRecycleRow(RecycleDataViewBehavior, CardBox):
    action_callback = ObjectProperty(None, allownone=True)
    menu_callback = ObjectProperty(None, allownone=True)
    chapter_key = StringProperty('')
    main_title = StringProperty('')
    sub_title = StringProperty('')
    action_text = StringProperty('Seç')
    is_done = BooleanProperty(False)
    is_interlude = BooleanProperty(False)
    badge_color = ListProperty(C_SURFACE_CONTAINER)
    action_color = ListProperty(C_PRIMARY)
    border_col = ListProperty(C_CARD_BORDER)

    def __init__(self, **kwargs):
        kwargs.setdefault('height', dp(22) + sp(48))
        kwargs.setdefault('bg_color', list(_theme.C_BG))
        kwargs.setdefault('border_color', C_TRANSPARENT)
        super().__init__(orientation='horizontal', padding=[dp(6), dp(8), dp(2), dp(8)],
                         spacing=dp(10), size_hint_y=None, radius_val=0, **kwargs)
        with self.canvas.after:
            self._div_c = Color(*_theme.C_DIVIDER)
            self._div_rect = Rectangle(pos=self.pos, size=(self.width, dp(1)))
        self.bind(pos=self._sync_div, size=self._sync_div)
        self._key_pill = CardBox(
            orientation='vertical',
            bg_color=list(_theme.C_SURFACE_CONTAINER),
            border_color=C_TRANSPARENT,
            radius_val=dp(10),
            size_hint=(None, None),
            size=(dp(56), dp(34)),
            pos_hint={'center_y': 0.5},
        )
        self.identity_lbl = Label(
            font_size='12sp', bold=True, color=_theme.C_MUTED,
            halign='center', valign='middle', shorten=True, shorten_from='right',
            max_lines=1, markup=False,
        )
        self.identity_kind = Label(
            font_size='10sp', color=_theme.C_MUTED, size_hint_y=None, height=0, opacity=0, markup=False,
        )
        self.identity_lbl.bind(size=lambda w, v: setattr(w, 'text_size', v))
        self._key_pill.add_widget(self.identity_lbl)
        self.add_widget(self._key_pill)

        body = BoxLayout(orientation='vertical', spacing=dp(2))
        self.title_lbl = Label(
            font_size='13.5sp', bold=True, color=_theme.C_TEXT,
            halign='left', valign='middle', markup=False,
            shorten=True, shorten_from='right', max_lines=1,
        )
        self.sub_lbl = Label(
            font_size='11sp', color=_theme.C_MUTED, size_hint_y=None, height=sp(18),
            halign='left', valign='middle', markup=False,
            shorten=True, shorten_from='right', max_lines=1,
        )
        for label in (self.title_lbl, self.sub_lbl):
            label.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
            body.add_widget(label)
        self.add_widget(body)

        self.badge_lbl = StatusBadge(
            size_hint=(None, None), width=dp(68), height=sp(26),
            pos_hint={'center_y': .5},
        )
        self.badge_lbl.font_size = '10sp'
        self.add_widget(self.badge_lbl)

        self.act_btn = ModernButton(
            text='⋮', font_size='20sp', btn_color=list(_theme.C_BG),
            size_hint_x=None, width=dp(48), radius_val=dp(16), visual_inset=dp(6),
        )
        self.act_btn.bind(on_release=self._on_menu_pressed)
        self.add_widget(self.act_btn)

    def _sync_div(self, *args):
        self._div_rect.pos = (self.x + dp(6), self.y)
        self._div_rect.size = (max(0.0, float(self.width) - dp(12)), dp(1))

    def apply_theme(self, pal):
        self.bg_color = list(pal['bg'])
        self._div_c.rgba = pal['divider']
        self.title_lbl.color = list(pal['text'])
        self.sub_lbl.color = list(pal['text_sec'])
        self.act_btn.btn_color = list(pal['bg'])
        self.act_btn._redraw()
        self.bind(width=self._fit_status)
        self._fit_status()

    def _fit_status(self, *args):
        narrow = self.width < dp(350) or sp(1) > dp(1) * 1.2
        self.badge_lbl.width = 0 if narrow else dp(68)
        self.badge_lbl.opacity = 0 if narrow else 1
        self._sync_sub_label(narrow)

    def _sync_sub_label(self, narrow=False):
        status = 'Çevrildi' if self.is_done else 'Bekliyor'
        orig = str(self.sub_title or '').strip()
        if narrow:
            self.sub_lbl.text = f'{status} · {orig}' if orig else status
            self.sub_lbl.color = C_SUCCESS_TEXT if self.is_done else C_MUTED
        else:
            self.sub_lbl.text = orig or status
            self.sub_lbl.color = C_MUTED if orig else (C_SUCCESS_TEXT if self.is_done else C_MUTED)

    def refresh_view_attrs(self, rv, index, data):
        values = dict(
            chapter_key='', action_callback=None, menu_callback=None, main_title='', sub_title='',
            action_text='Seç', is_done=False, is_interlude=False,
            badge_color=C_SURFACE_CONTAINER, action_color=C_PRIMARY, border_col=C_CARD_BORDER,
        )
        values.update(data)
        super().refresh_view_attrs(rv, index, values)
        self.title_lbl.text = self.main_title
        self.identity_lbl.text = 'Prolog' if self.chapter_key == '0' else self.chapter_key
        self.identity_lbl.color = C_ON_PRIMARY_CONTAINER if self.is_done else C_MUTED
        self._key_pill.bg_color = C_PRIMARY_CONTAINER if self.is_done else (
            C_WARNING if self.is_interlude else C_SURFACE_CONTAINER
        )
        self.identity_kind.text = 'Prolog' if self.chapter_key == '0' else 'Ara' if self.is_interlude else 'Bölüm'
        self.badge_lbl.text = 'Çevrildi' if self.is_done else 'Bekliyor'
        self.badge_lbl.badge_color = C_SUCCESS if self.is_done else C_SURFACE_CONTAINER
        self._sync_sub_label(self.width < dp(350) or sp(1) > dp(1) * 1.2)
        self.border_color = C_HAIRLINE

    def _on_menu_pressed(self, instance):
        if self.chapter_key and self.menu_callback:
            self.menu_callback(self.chapter_key, self.is_done, self.main_title,
                               self.sub_title, self.action_callback)

    def _on_action_pressed(self, instance):
        if self.chapter_key and self.action_callback:
            self.action_callback(self.chapter_key, self.is_done)

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos) and not self.act_btn.collide_point(*touch.pos):
            touch.ud[id(self)] = (touch.x, touch.y)
        return super().on_touch_down(touch)

    def on_touch_up(self, touch):
        start = touch.ud.pop(id(self), None)
        if (
            start is not None
            and self.collide_point(*touch.pos)
            and not self.act_btn.collide_point(*touch.pos)
            and abs(touch.x - start[0]) < dp(12)
            and abs(touch.y - start[1]) < dp(12)
        ):
            self._on_menu_pressed(self)
            return True
        return super().on_touch_up(touch)


class LibraryRecycleRow(RecycleDataViewBehavior, CardBox):
    """Only visible library cards are instantiated; callbacks follow row data."""
    action_callback = ObjectProperty(None, allownone=True)
    record_token = ObjectProperty(None, allownone=True)
    chapter_id = StringProperty('')
    chapter_key = StringProperty('')
    source_type = StringProperty('')
    arc_number = NumericProperty(0)
    head_text = StringProperty('')
    identity_text = StringProperty('')
    sub_text = StringProperty('')
    badge_text = StringProperty('')
    status_color = ListProperty(C_MUTED)
    can_read = BooleanProperty(False)
    is_read = BooleanProperty(False)
    progress_percent = NumericProperty(0)
    source_label = StringProperty('')
    entry_kind = StringProperty('chapter')

    def __init__(self, **kwargs):
        kwargs.setdefault('height', dp(48) + sp(76))
        kwargs.setdefault('bg_color', list(_theme.C_BG))
        kwargs.setdefault('border_color', C_TRANSPARENT)
        kwargs.setdefault('radius_val', 0)
        super().__init__(orientation='vertical', size_hint_y=None,
                         padding=[dp(8), dp(8), dp(4), dp(10)],
                         spacing=dp(4), **kwargs)
        with self.canvas.after:
            self._div_c = Color(*_theme.C_DIVIDER)
            self._div_rect = Rectangle(pos=self.pos, size=(self.width, dp(1)))
        self.bind(pos=self._sync_div, size=self._sync_div)

        top_row = BoxLayout(orientation='horizontal', size_hint_y=None, height=sp(22), spacing=dp(6))
        self._src_badge = StatusBadge(
            text='WCT', size_hint=(None, None), size=(dp(56), sp(20)),
            pos_hint={'center_y': 0.5}, badge_color=list(_theme.C_SECONDARY_CONTAINER),
        )
        self._src_badge.font_size = '10sp'
        self.identity_lbl = Label(
            font_size='11sp', color=_theme.C_MUTED, size_hint_y=None,
            height=sp(22), halign='left', valign='middle', markup=False,
            shorten=True, shorten_from='right', max_lines=1,
        )
        self.identity_lbl.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
        self._read_pill = StatusBadge(
            text='OKUNDU', size_hint=(None, None), size=(dp(68), sp(20)),
            pos_hint={'center_y': 0.5}, badge_color=list(_theme.C_PRIMARY_CONTAINER),
        )
        self._read_pill.font_size = '9.5sp'
        top_row.add_widget(self._src_badge)
        top_row.add_widget(self.identity_lbl)
        top_row.add_widget(self._read_pill)
        self.add_widget(top_row)

        mid_row = BoxLayout(orientation='horizontal', spacing=dp(6))
        body = BoxLayout(orientation='vertical', spacing=dp(2))
        self.head_lbl = Label(
            font_size='14sp', color=_theme.C_TEXT, bold=True, size_hint_y=None,
            height=sp(38), halign='left', valign='middle', markup=False,
            shorten=True, shorten_from='right', max_lines=2,
        )
        self.sub_lbl = Label(
            font_size='11sp', size_hint_y=None, height=sp(20),
            halign='left', valign='middle', markup=False,
            shorten=True, shorten_from='right', max_lines=1,
        )
        for label in (self.head_lbl, self.sub_lbl):
            label.bind(size=lambda widget, value: setattr(widget, 'text_size', value))
            body.add_widget(label)
        mid_row.add_widget(body)

        self.actions = buttons = BoxLayout(spacing=dp(4), size_hint_x=None, width=dp(100))
        self.btn_read = ModernButton(
            text='Oku', font_size='12sp', btn_color=list(_theme.C_PRIMARY_CONTAINER),
            size_hint=(None, None), size=(dp(48), dp(48)),
            pos_hint={'center_y': .5}, radius_val=dp(18), visual_inset=dp(6),
        )
        self.btn_action = ModernButton(
            text='Seç', font_size='12sp', btn_color=list(_theme.C_SURFACE_CONTAINER),
            size_hint=(None, None), size=(dp(48), dp(48)),
            pos_hint={'center_y': .5}, radius_val=dp(18), visual_inset=dp(6),
        )
        self.btn_menu = ModernButton(
            text='⋮', font_size='20sp', btn_color=list(_theme.C_BG),
            size_hint=(None, None), size=(dp(48), dp(48)),
            pos_hint={'center_y': .5}, radius_val=dp(16), visual_inset=dp(6),
        )
        self.btn_read.bind(on_release=self._on_read)
        self.btn_action.bind(on_release=self._on_select)
        self.btn_menu.bind(on_release=self._on_menu)
        for button in (self.btn_action, self.btn_menu):
            buttons.add_widget(button)
        mid_row.add_widget(buttons)
        self.add_widget(mid_row)

        self._prog_bar = SmoothProgressBar(size_hint_y=None, height=dp(3))
        self.add_widget(self._prog_bar)

        self.bind(
            head_text=self._sync_text, identity_text=self._sync_text,
            sub_text=self._sync_text, badge_text=self._sync_text,
            status_color=self._sync_text, can_read=self._sync_text,
            is_read=self._sync_text, progress_percent=self._sync_text,
            source_type=self._sync_text, source_label=self._sync_text,
        )

    def _sync_div(self, *args):
        self._div_rect.pos = (self.x + dp(8), self.y)
        self._div_rect.size = (max(0.0, float(self.width) - dp(16)), dp(1))

    def apply_theme(self, pal):
        self.bg_color = list(pal['bg'])
        self._div_c.rgba = pal['divider']
        self.identity_lbl.color = list(pal['text_sec'])
        self.head_lbl.color = list(pal['text'])
        self.btn_read.btn_color = list(pal['accent_soft'])
        self.btn_action.btn_color = list(pal['elevated'])
        self.btn_menu.btn_color = list(pal['bg'])
        self._prog_bar.apply_theme(pal)
        for b in (self.btn_read, self.btn_action, self.btn_menu):
            b._redraw()
        self._sync_text()

    def _sync_text(self, *args):
        self.head_lbl.text = self.head_text
        src_txt = self.source_label or ('WCT' if self.source_type == 'wct' else 'Syosetu' if self.source_type else '')
        ident = self.identity_text
        if src_txt and ident.endswith(f' · {src_txt}'):
            ident = ident[:-len(f' · {src_txt}')]
        self.identity_lbl.text = ident
        self._src_badge.text = src_txt or '—'
        self._src_badge.badge_color = C_SECONDARY_CONTAINER if self.source_type == 'wct' else C_SURFACE_CONTAINER
        badge_display = self.badge_text.replace(' · ✓ OKUNDU', '') if self.is_read else self.badge_text
        self.sub_lbl.text = badge_display + (' · ' if badge_display and self.sub_text else '') + self.sub_text
        self.sub_lbl.color = self.status_color
        self.btn_read.disabled = not self.can_read
        primary, hidden = (self.btn_read, self.btn_action) if self.can_read else (self.btn_action, self.btn_read)
        if hidden.parent is self.actions:
            self.actions.remove_widget(hidden)
        if primary.parent is None:
            self.actions.add_widget(primary, index=len(self.actions.children))

        if self.is_read:
            self._read_pill.text = 'OKUNDU'
            self._read_pill.badge_color = C_PRIMARY_CONTAINER
            self._read_pill.width = dp(68)
            self._read_pill.opacity = 1.0
        elif not self.can_read and self.progress_percent > 0:
            self._read_pill.text = f'%{int(self.progress_percent)}'
            self._read_pill.badge_color = C_SURFACE_CONTAINER
            self._read_pill.width = dp(46)
            self._read_pill.opacity = 1.0
        else:
            self._read_pill.width = 0
            self._read_pill.opacity = 0.0

        show_prog = (not self.can_read) and self.progress_percent > 0
        self._prog_bar.max_val = 100.0
        self._prog_bar.val = float(max(0, min(100, self.progress_percent)))
        self._prog_bar.height = dp(4) if show_prog else 0
        self._prog_bar.opacity = 1.0 if show_prog else 0.0

    def refresh_view_attrs(self, rv, index, data):
        # Explicit defaults also clear data omitted by a later recycled record.
        values = dict(
            chapter_id='', chapter_key='', source_type='', arc_number=0,
            head_text='', identity_text='', sub_text='', badge_text='',
            status_color=C_MUTED, can_read=False, is_read=False,
            progress_percent=0, source_label='', entry_kind='chapter',
            action_callback=None, record_token=None,
        )
        values.update(data)
        return super().refresh_view_attrs(rv, index, values)

    def _on_read(self, instance):
        if self.can_read and self.chapter_id and self.action_callback:
            self.action_callback(self.chapter_id, 'read', self.record_token)

    def _on_select(self, instance):
        if self.chapter_id and self.action_callback:
            self.action_callback(self.chapter_id, 'select', self.record_token)

    def _on_menu(self, instance):
        if self.chapter_id and self.action_callback:
            self.action_callback(self.chapter_id, 'menu', self.record_token)

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos) and not self.actions.collide_point(*touch.pos):
            touch.ud[id(self)] = (touch.x, touch.y)
        return super().on_touch_down(touch)

    def on_touch_up(self, touch):
        start = touch.ud.pop(id(self), None)
        if (
            start is not None
            and self.collide_point(*touch.pos)
            and not self.actions.collide_point(*touch.pos)
            and abs(touch.x - start[0]) < dp(12)
            and abs(touch.y - start[1]) < dp(12)
        ):
            self._on_menu(self)
            return True
        return super().on_touch_up(touch)


class GlossaryRecycleRow(RecycleDataViewBehavior, BoxLayout):
    """Sözlük sekmesi için kompakt RecycleView satır bileşeni (Anlık arama ve 60 FPS kaydırma)."""
    delete_callback = ObjectProperty(None, allownone=True)
    edit_callback = ObjectProperty(None, allownone=True)
    src_term = StringProperty("")
    tr_term = StringProperty("")
    combined_text = StringProperty("")
    cat_label = StringProperty("")
    is_custom = BooleanProperty(False)
    confirming_delete = BooleanProperty(False)
    border_col = ListProperty(C_TRANSPARENT)

    def __init__(self, **kwargs):
        super().__init__(
            orientation="horizontal",
            padding=[dp(12), dp(8), dp(8), dp(8)],
            spacing=dp(6),
            size_hint_y=None,
            height=dp(66),
            **kwargs,
        )
        with self.canvas.before:
            self._bg_c = Color(*_theme.C_CARD)
            self._bg_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(14)])
            self._bd_c = Color(*self.border_col)
            self._bd_line = Line(
                rounded_rectangle=(self.x, self.y, self.width, self.height, dp(14)),
                width=dp(1),
            )

        text_col = BoxLayout(orientation="vertical", spacing=dp(2))
        self.lbl = Label(
            text="",
            font_size="13sp",
            bold=True,
            color=_theme.C_TEXT,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            markup=False,
        )
        self.lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        self.meta_lbl = Label(
            text="",
            font_size="10.5sp",
            color=_theme.C_MUTED,
            size_hint_y=None,
            height=sp(16),
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            markup=False,
        )
        self.meta_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        text_col.add_widget(self.lbl)
        text_col.add_widget(self.meta_lbl)
        self.add_widget(text_col)

        self.cat_badge = StatusBadge(
            text="",
            size_hint=(None, None),
            size=(dp(68), dp(24)),
            pos_hint={"center_y": 0.5},
            badge_color=C_SURFACE_CONTAINER,
        )
        self.add_widget(self.cat_badge)

        self.btn_edit = ModernButton(
            text="Düzenle",
            size_hint=(None, None),
            size=(dp(64), dp(48)),
            pos_hint={"center_y": 0.5},
            font_size="11sp",
            btn_color=C_SURFACE_CONTAINER,
            radius_val=dp(14),
            visual_inset=dp(6),
        )
        self.btn_edit.bind(on_release=self._on_edit)
        self.add_widget(self.btn_edit)

        self.btn_del = ModernButton(
            text="Sil",
            size_hint=(None, None),
            size=(dp(52), dp(48)),
            pos_hint={"center_y": 0.5},
            font_size="11.5sp",
            btn_color=C_DANGER,
            radius_val=dp(14),
            visual_inset=dp(6),
        )
        self.btn_del.bind(on_release=self._on_del)
        self.add_widget(self.btn_del)
        self.bind(pos=self._update_canvas, size=self._update_canvas)

    def apply_theme(self, pal):
        self._bg_c.rgba = pal["surface"]
        self.lbl.color = list(pal["text"])
        self.meta_lbl.color = list(pal["accent"] if self.is_custom else pal["text_sec"])
        self.cat_badge.badge_color = list(pal["elevated"])
        self.btn_edit.btn_color = list(pal["elevated"])
        self.btn_edit._redraw()
        self.btn_del.btn_color = list(pal["warn_bg"] if self.confirming_delete else pal["danger_bg"])
        self.btn_del._redraw()

    def _update_canvas(self, *args):
        w = max(2.0, float(self.width))
        h = max(2.0, float(self.height))
        self._bg_rect.pos = self.pos
        self._bg_rect.size = (w, h)
        self._bd_line.rounded_rectangle = (self.x, self.y, w, h, dp(14))

    def refresh_view_attrs(self, rv, index, data):
        values = dict(
            delete_callback=None,
            edit_callback=None,
            src_term="",
            tr_term="",
            combined_text="",
            cat_label="",
            is_custom=False,
            confirming_delete=False,
            border_col=C_TRANSPARENT,
        )
        values.update(data)
        super().refresh_view_attrs(rv, index, values)
        self.lbl.text = values["combined_text"]
        custom = bool(values["is_custom"])
        cat_text = values["cat_label"] or ("ÖZEL" if custom else "TERİM")
        self.meta_lbl.text = "ÖZEL TERİM" if custom else f"{cat_text} · Yerleşik"
        self.meta_lbl.color = C_ACCENT if custom else C_MUTED
        self._bd_c.rgba = C_HAIRLINE

        if self.cat_badge.parent is self:
            self.remove_widget(self.cat_badge)
        if self.btn_edit.parent is None:
            self.add_widget(self.btn_edit)
        self.btn_edit.disabled = False
        self.btn_edit.width = dp(64)

        if custom:
            if self.btn_del.parent is None:
                self.add_widget(self.btn_del)
            self.btn_del.disabled = False
            self.btn_del.width = dp(64) if self.confirming_delete else dp(52)
            self.btn_del.text = "Onayla?" if self.confirming_delete else "Sil"
        else:
            if self.btn_del.parent is self:
                self.remove_widget(self.btn_del)

    def _on_edit(self, instance):
        if not self.src_term:
            return
        if self.edit_callback:
            self.edit_callback(self.src_term, self.tr_term)

    def _on_del(self, instance):
        if not self.is_custom or not self.src_term:
            return
        if self.delete_callback:
            self.delete_callback(self.src_term)


_THUMB_TEXTURE_CACHE: "OrderedDict[str, object]" = OrderedDict()
_THUMB_TEXTURE_MAX_ITEMS = 64
_LOADER_CONFIGURED = False


def _ensure_gallery_loader_configured():
    global _LOADER_CONFIGURED
    if _LOADER_CONFIGURED:
        return
    _LOADER_CONFIGURED = True
    try:
        Loader.num_workers = 2
        Loader.max_upload_per_frame = 2
    except Exception:
        pass


def clear_gallery_texture_cache():
    """Release cached gallery thumbnail GPU textures (e.g. on shutdown or cache clear)."""
    _THUMB_TEXTURE_CACHE.clear()


def _put_cached_thumb_texture(path: str, texture):
    if not path or texture is None:
        return
    _THUMB_TEXTURE_CACHE[path] = texture
    _THUMB_TEXTURE_CACHE.move_to_end(path)
    while len(_THUMB_TEXTURE_CACHE) > _THUMB_TEXTURE_MAX_ITEMS:
        _THUMB_TEXTURE_CACHE.popitem(last=False)


class IllustrationRecycleCard(RecycleDataViewBehavior, ButtonBehavior, CardBox):
    """Galeri ızgarası için yüksek performanslı, asenkron GPU dokulu RecycleView kartı."""

    item_index = NumericProperty(-1)
    title_text = StringProperty("")
    subtitle_text = StringProperty("")
    thumb_path = StringProperty("")
    open_callback = ObjectProperty(None, allownone=True)
    prioritize_callback = ObjectProperty(None, allownone=True)

    def __init__(self, **kwargs):
        kwargs.setdefault("bg_color", C_CARD)
        kwargs.setdefault("border_color", C_HAIRLINE)
        kwargs.setdefault("radius_val", dp(16))
        super().__init__(
            orientation="vertical",
            padding=0,
            spacing=0,
            **kwargs,
        )
        self._target_thumb = ""
        self._pending_proxy = None
        self._pending_proxy_cb = None

        # FloatLayout overlay prevents BoxLayout relayout thrashing when showing/hiding placeholder.
        self._preview_box = FloatLayout()
        self.preview_img = Image(
            source="",
            allow_stretch=True,
            keep_ratio=True,
            nocache=True,
            opacity=0.0,
            size_hint=(1.0, 1.0),
            pos_hint={"center_x": 0.5, "center_y": 0.5},
        )
        self.placeholder_lbl = Label(
            text="Önizleme bekleniyor…",
            font_size="11sp",
            color=C_MUTED,
            halign="center",
            valign="middle",
            size_hint=(1.0, None),
            height=dp(24),
            pos_hint={"center_x": 0.5, "center_y": 0.5},
            markup=False,
        )
        self.placeholder_lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
        self._preview_box.add_widget(self.preview_img)
        self._preview_box.add_widget(self.placeholder_lbl)

        self._bottom_scrim = CardBox(
            orientation="horizontal",
            bg_color=(0.035, 0.043, 0.055, 0.85),
            border_color=C_TRANSPARENT,
            radius_val=dp(0),
            padding=[dp(8), dp(6)],
            size_hint=(1.0, None),
            height=dp(36),
            pos_hint={"x": 0.0, "y": 0.0},
        )
        self._title_pill = CardBox(
            orientation="horizontal",
            bg_color=C_SURFACE_CONTAINER,
            border_color=C_TRANSPARENT,
            radius_val=dp(12),
            padding=[dp(8), 0],
        )
        self.title_lbl = Label(
            text="",
            font_size="11sp",
            bold=True,
            color=C_TEXT,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            max_lines=1,
            markup=False,
        )
        self.title_lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
        self._title_pill.add_widget(self.title_lbl)
        self._bottom_scrim.add_widget(self._title_pill)
        self._preview_box.add_widget(self._bottom_scrim)
        self.add_widget(self._preview_box)

        self.sub_lbl = Label(
            text="",
            font_size="10.5sp",
            color=C_MUTED,
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=0,
            opacity=0.0,
            shorten=True,
            shorten_from="right",
            max_lines=1,
            markup=False,
        )
        self.sub_lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
        self.bind(on_release=self._on_open)

    def _unbind_pending_proxy(self):
        proxy = self._pending_proxy
        cb = self._pending_proxy_cb
        self._pending_proxy = None
        self._pending_proxy_cb = None
        if proxy is not None and cb is not None:
            try:
                proxy.unbind(on_load=cb)
            except Exception:
                pass

    def _apply_loaded_texture(self, path: str, texture):
        if not texture or self._target_thumb != path:
            return
        self.preview_img.texture = texture
        self.preview_img.opacity = 1.0
        self.placeholder_lbl.opacity = 0.0

    def apply_thumb_path(self, path: str, status_text: str = ""):
        clean = str(path or "")
        if clean and clean == self._target_thumb and self.preview_img.texture is not None and self.preview_img.opacity > 0.5:
            return
        self._unbind_pending_proxy()
        self._target_thumb = clean
        if clean:
            cached_tex = _THUMB_TEXTURE_CACHE.get(clean)
            if cached_tex is not None:
                _THUMB_TEXTURE_CACHE.move_to_end(clean)
                self._apply_loaded_texture(clean, cached_tex)
                return

            _ensure_gallery_loader_configured()
            self.preview_img.opacity = 0.0
            self.placeholder_lbl.text = str(status_text or "Yükleniyor…")
            self.placeholder_lbl.opacity = 1.0
            try:
                proxy = Loader.image(clean)
            except Exception:
                # Fallback if Loader fails in minimal headless environments
                self.preview_img.source = clean
                self.preview_img.opacity = 1.0
                self.placeholder_lbl.opacity = 0.0
                return

            if getattr(proxy, "loaded", False) and getattr(proxy, "image", None) is not None and proxy.image.texture is not None:
                tex = proxy.image.texture
                _put_cached_thumb_texture(clean, tex)
                self._apply_loaded_texture(clean, tex)
                return

            def _on_proxy_load(p, target_path=clean):
                if self._pending_proxy is p:
                    self._pending_proxy = None
                    self._pending_proxy_cb = None
                img_obj = getattr(p, "image", None)
                tex = getattr(img_obj, "texture", None) if img_obj is not None else None
                if tex is not None:
                    _put_cached_thumb_texture(target_path, tex)
                    self._apply_loaded_texture(target_path, tex)

            self._pending_proxy = proxy
            self._pending_proxy_cb = _on_proxy_load
            proxy.bind(on_load=_on_proxy_load)
        else:
            self.preview_img.texture = None
            self.preview_img.opacity = 0.0
            self.placeholder_lbl.text = str(status_text or "Yükleniyor…")
            self.placeholder_lbl.opacity = 1.0

    def refresh_view_attrs(self, rv, index, data):
        self.open_callback = None
        self.prioritize_callback = None
        super().refresh_view_attrs(rv, index, data)
        self.item_index = int(data.get("item_index", index))
        self.title_lbl.text = str(data.get("title_text", ""))
        sub = str(data.get("subtitle_text", "")).strip()
        if sub:
            self.sub_lbl.text = sub
            if self.sub_lbl.parent is None:
                self.add_widget(self.sub_lbl)
        elif self.sub_lbl.parent is self:
            self.remove_widget(self.sub_lbl)
        thumb = data.get("thumb_path") or ""
        self.apply_thumb_path(thumb, data.get("status_text") or "Yükleniyor…")
        self.open_callback = data.get("open_callback")
        prio = data.get("prioritize_callback")
        self.prioritize_callback = prio
        if not thumb and callable(prio) and self.item_index >= 0:
            prio(self.item_index)

    def _on_open(self, *args):
        cb = self.open_callback
        if callable(cb) and self.item_index >= 0:
            cb(self.item_index)


def _color_close(a, b, tol=0.03):
    if not a or not b or len(a) < 3 or len(b) < 3:
        return False
    return all(abs(float(a[i]) - float(b[i])) <= tol for i in range(3))


def _remap_color(current, prev_pal, new_pal):
    if not current or len(current) < 4 or float(current[3]) <= 0.01:
        return None
    for key in (
        'bg', 'bg_deep', 'surface', 'elevated', 'border', 'divider',
        'accent', 'accent_soft', 'on_accent', 'on_accent_soft',
        'text', 'text_sec', 'text_muted',
        'success_bg', 'success_fg', 'warn_bg', 'warn_fg',
        'danger_bg', 'danger_fg', 'nav_bg', 'disabled',
    ):
        old_val = prev_pal.get(key)
        if old_val and _color_close(current, old_val):
            return list(new_pal[key])
    return None


def _walk_theme_widgets(root):
    """Yield every widget including non-current ScreenManager screens, closed Disclosure bodies, and detached widgets."""
    stack = [root]
    seen = set()
    while stack:
        w = stack.pop()
        if w is None or id(w) in seen:
            continue
        seen.add(id(w))
        yield w
        for child in getattr(w, 'children', ()):
            stack.append(child)
        if isinstance(w, ScreenManager):
            for scr in getattr(w, 'screens', ()):
                stack.append(scr)
        if isinstance(w, Disclosure):
            body = getattr(w, '_content', None)
            if body is not None:
                stack.append(body)
        for extra in getattr(w, '_detached_widgets', ()):
            if extra is not None:
                stack.append(extra)


def apply_theme_to_tree(root, new_pal, prev_pal=None):
    """Propagate a live character theme change across the entire Kivy widget tree."""
    if root is None:
        return
    prev = prev_pal or _theme.THEMES[_theme.DEFAULT_THEME_ID]
    rvs = []
    for widget in _walk_theme_widgets(root):
        if isinstance(widget, RecycleView):
            rvs.append(widget)
        if widget is not root and hasattr(widget, 'apply_theme') and callable(widget.apply_theme):
            widget.apply_theme(new_pal)
            if isinstance(widget, (NavigationBar, DividerLine, CrystalMark, SmoothProgressBar)):
                continue
        if isinstance(widget, HeaderBanner):
            continue
        if isinstance(widget, CardBox):
            mapped_bg = _remap_color(widget.bg_color, prev, new_pal)
            if mapped_bg is not None:
                widget.bg_color = mapped_bg
            mapped_bd = _remap_color(widget.border_color, prev, new_pal)
            if mapped_bd is not None:
                widget.border_color = mapped_bd
            if isinstance(widget, Disclosure):
                widget.toggle.btn_color = list(widget.bg_color)
                widget.toggle._redraw()
        elif isinstance(widget, StatusBadge):
            mapped_bg = _remap_color(widget.badge_color, prev, new_pal)
            if mapped_bg is not None:
                widget.badge_color = mapped_bg
            widget._redraw()
        elif isinstance(widget, ModernButton):
            mapped_btn = _remap_color(widget.btn_color, prev, new_pal)
            if mapped_btn is not None:
                widget.btn_color = mapped_btn
            mapped_bd = _remap_color(widget.border_color, prev, new_pal)
            if mapped_bd is not None:
                widget.border_color = mapped_bd
            widget._redraw()
        elif isinstance(widget, ModernInput):
            if hasattr(widget, '_bg_c'):
                widget._bg_c.rgba = new_pal['elevated']
            if hasattr(widget, '_bd_c'):
                widget._bd_c.rgba = new_pal['accent'] if widget.ti.focus else new_pal['border']
            widget.ti.foreground_color = new_pal['text']
            widget.ti.hint_text_color = new_pal['text_muted']
            widget.ti.cursor_color = new_pal['accent']
            if hasattr(widget, '_clear_btn') and widget._clear_btn is not None:
                widget._clear_btn.color = new_pal['text_muted']
        elif isinstance(widget, Label) and not isinstance(widget, (ModernButton, TextInput, StatusBadge)):
            if not isinstance(widget.parent, NavigationButton):
                mapped_fg = _remap_color(widget.color, prev, new_pal)
                if mapped_fg is not None:
                    widget.color = mapped_fg
    for rv in rvs:
        if rv.data:
            for item in rv.data:
                if not isinstance(item, dict):
                    continue
                for ck in ('status_color', 'badge_color', 'action_color', 'border_col', 'text_color', 'muted_color', 'accent_color'):
                    if ck in item:
                        mapped = _remap_color(item[ck], prev, new_pal)
                        if mapped is not None:
                            item[ck] = tuple(mapped)
            try:
                rv.refresh_from_data()
                rv.refresh_views()
            except Exception:
                pass

"""Local, static presentation roles & Re:Zero character themes; no user data, network or Kivy state."""
from functools import lru_cache


def rgba(value, alpha=1.0):
    return tuple(int(value[index:index + 2], 16) / 255 for index in (1, 3, 5)) + (float(alpha),)


THEME_ORDER = ('emilia', 'rem', 'beatrice', 'subaru')
DEFAULT_THEME_ID = 'emilia'
DEFAULT_READER_THEME_PREF = 'same'


def _make_theme(
    tid, name, subtitle, mode, *, is_light,
    bg, bg_deep, surface, elevated, border, divider,
    accent, accent_soft, on_accent, on_accent_soft,
    text, text_sec, text_muted,
    success_bg, success_fg, warn_bg, warn_fg, danger_bg, danger_fg,
    nav_bg, disabled,
):
    return {
        'id': tid,
        'name': name,
        'subtitle': subtitle,
        'mode': mode,
        'is_light': bool(is_light),
        'bg': rgba(bg),
        'bg_deep': rgba(bg_deep),
        'surface': rgba(surface),
        'elevated': rgba(elevated),
        'border': rgba(border),
        'divider': rgba(divider),
        'accent': rgba(accent),
        'accent_soft': rgba(accent_soft),
        'on_accent': rgba(on_accent),
        'on_accent_soft': rgba(on_accent_soft),
        'text': rgba(text),
        'text_sec': rgba(text_sec),
        'text_muted': rgba(text_muted),
        'success_bg': rgba(success_bg),
        'success_fg': rgba(success_fg),
        'warn_bg': rgba(warn_bg),
        'warn_fg': rgba(warn_fg),
        'danger_bg': rgba(danger_bg),
        'danger_fg': rgba(danger_fg),
        'nav_bg': rgba(nav_bg),
        'disabled': rgba(disabled),
        'swatch': (rgba(bg), rgba(surface), rgba(accent), rgba(text)),
    }


THEMES = {
    'emilia': _make_theme(
        'emilia', 'Emilia', 'Gümüş & Buz', 'Koyu', is_light=False,
        bg='#0B0C11', bg_deep='#090A0F', surface='#141620', elevated='#1C1F2E',
        border='#25293B', divider='#1C1F2C',
        accent='#B49BFF', accent_soft='#221D3A', on_accent='#120B26', on_accent_soft='#E5DCFF',
        text='#F4F4F8', text_sec='#A4A6BE', text_muted='#8789A3',
        success_bg='#122B23', success_fg='#6EE7B7',
        warn_bg='#2E2311', warn_fg='#FCD34D',
        danger_bg='#4A1E24', danger_fg='#FF9489',
        nav_bg='#141621', disabled='#191B26',
    ),
    'rem': _make_theme(
        'rem', 'Rem', 'Gece Mavisi', 'Koyu', is_light=False,
        bg='#090E17', bg_deep='#070B12', surface='#101827', elevated='#182438',
        border='#22324D', divider='#182336',
        accent='#60A5FA', accent_soft='#132744', on_accent='#061529', on_accent_soft='#D6E8FF',
        text='#EFF5FF', text_sec='#9BB4D4', text_muted='#819BBF',
        success_bg='#112D28', success_fg='#5EEAD4',
        warn_bg='#332612', warn_fg='#FCD34D',
        danger_bg='#4A1E24', danger_fg='#FF9489',
        nav_bg='#101827', disabled='#141D2D',
    ),
    'beatrice': _make_theme(
        'beatrice', 'Beatrice', 'Yasak Kütüphane', 'Açık Sepya', is_light=True,
        bg='#F5F0E6', bg_deep='#FAF6ED', surface='#FDFBF7', elevated='#EBE3D3',
        border='#DED4C1', divider='#E6DDD0',
        accent='#9A5B14', accent_soft='#F2E2C9', on_accent='#FFFFFF', on_accent_soft='#4A2A06',
        text='#221B14', text_sec='#5E5040', text_muted='#6E5F4E',
        success_bg='#E0F0E4', success_fg='#185A34',
        warn_bg='#F9E9C8', warn_fg='#7D4705',
        danger_bg='#F9E2E2', danger_fg='#A12020',
        nav_bg='#FDFBF7', disabled='#E8E1D4',
    ),
    'subaru': _make_theme(
        'subaru', 'Subaru', 'Gölge & Turuncu', 'Koyu OLED', is_light=False,
        bg='#060709', bg_deep='#040507', surface='#111216', elevated='#1A1C22',
        border='#262830', divider='#1B1D24',
        accent='#FB923C', accent_soft='#2E1C10', on_accent='#1F0D02', on_accent_soft='#FFE2C8',
        text='#F5F5F7', text_sec='#A8AAB5', text_muted='#8A8D9A',
        success_bg='#122B20', success_fg='#6EE7B7',
        warn_bg='#332510', warn_fg='#FCD34D',
        danger_bg='#4A1D22', danger_fg='#FF9489',
        nav_bg='#111216', disabled='#17181E',
    ),
}

C_TRANSPARENT = (0.0, 0.0, 0.0, 0.0)
_ACTIVE_THEME_ID = DEFAULT_THEME_ID


def get_theme(theme_id=None):
    key = str(theme_id or '').strip().lower()
    return THEMES.get(key, THEMES[DEFAULT_THEME_ID])


def get_active_theme():
    return THEMES[_ACTIVE_THEME_ID]


def resolve_reader_theme(app_theme_id=None, reader_theme_pref=DEFAULT_READER_THEME_PREF):
    pref = str(reader_theme_pref or '').strip().lower()
    if pref and pref != 'same' and pref in THEMES:
        return THEMES[pref]
    return get_theme(app_theme_id)


def _sync_module_tokens(pal):
    global C_BG, C_BG_DEEP, C_SURFACE_LOW, C_CARD, C_SURFACE_CONTAINER, C_SURFACE_HIGH
    global C_CARD_BORDER, C_HAIRLINE, C_DIVIDER, C_INPUT_BG, C_PRIMARY, C_PRIMARY_CONTAINER
    global C_ON_PRIMARY_CONTAINER, C_SECONDARY_CONTAINER, C_ON_SECONDARY_CONTAINER
    global C_ACCENT, C_NAV_PILL, C_NAV_BG, C_SECONDARY, C_SUCCESS, C_WARNING, C_DANGER
    global C_SUCCESS_TEXT, C_WARNING_TEXT, C_DANGER_TEXT, C_TEXT, C_MUTED, C_DARK_TEXT
    global C_ON_PRIMARY, C_DISABLED
    C_BG = pal['bg']
    C_BG_DEEP = pal['bg_deep']
    C_SURFACE_LOW = pal['surface']
    C_CARD = pal['surface']
    C_SURFACE_CONTAINER = pal['elevated']
    C_SURFACE_HIGH = pal['border']
    C_CARD_BORDER = pal['border']
    C_HAIRLINE = pal['border']
    C_DIVIDER = pal['divider']
    C_INPUT_BG = pal['elevated']
    C_PRIMARY = pal['accent']
    C_PRIMARY_CONTAINER = pal['accent_soft']
    C_ON_PRIMARY_CONTAINER = pal['on_accent_soft']
    C_SECONDARY_CONTAINER = pal['accent_soft']
    C_ON_SECONDARY_CONTAINER = pal['on_accent_soft']
    C_ACCENT = pal['accent']
    C_NAV_PILL = pal['accent_soft']
    C_NAV_BG = pal['nav_bg']
    C_SECONDARY = pal['elevated']
    C_SUCCESS = pal['success_bg']
    C_WARNING = pal['warn_bg']
    C_DANGER = pal['danger_bg']
    C_SUCCESS_TEXT = pal['success_fg']
    C_WARNING_TEXT = pal['warn_fg']
    C_DANGER_TEXT = pal['danger_fg']
    C_TEXT = pal['text']
    C_MUTED = pal['text_sec']
    C_ON_PRIMARY = pal['on_accent']
    C_DARK_TEXT = pal['on_accent'] if not pal['is_light'] else pal['text']
    C_DISABLED = pal['disabled']
    foreground_for.cache_clear()


import sys

_TOKEN_EXPORTS = (
    'C_BG', 'C_BG_DEEP', 'C_SURFACE_LOW', 'C_CARD', 'C_SURFACE_CONTAINER', 'C_SURFACE_HIGH',
    'C_CARD_BORDER', 'C_HAIRLINE', 'C_DIVIDER', 'C_INPUT_BG', 'C_PRIMARY', 'C_PRIMARY_CONTAINER',
    'C_ON_PRIMARY_CONTAINER', 'C_SECONDARY_CONTAINER', 'C_ON_SECONDARY_CONTAINER',
    'C_ACCENT', 'C_NAV_PILL', 'C_NAV_BG', 'C_SECONDARY', 'C_SUCCESS', 'C_WARNING', 'C_DANGER',
    'C_SUCCESS_TEXT', 'C_WARNING_TEXT', 'C_DANGER_TEXT', 'C_TEXT', 'C_MUTED', 'C_DARK_TEXT',
    'C_ON_PRIMARY', 'C_DISABLED',
)

_SYNC_MODULE_NAMES = (
    'src.ui.widgets',
    'src.ui.views',
    'src.ui.library',
    'src.ui.reader_modal',
    'main',
    '__main__',
)


def _sync_imported_modules():
    g = globals()
    for mod_name in _SYNC_MODULE_NAMES:
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        mod_dict = getattr(mod, '__dict__', None)
        if not isinstance(mod_dict, dict):
            continue
        for token in _TOKEN_EXPORTS:
            if token in mod_dict and token in g:
                mod_dict[token] = g[token]


def set_active_theme(theme_id):
    global _ACTIVE_THEME_ID
    pal = get_theme(theme_id)
    _ACTIVE_THEME_ID = pal['id']
    _sync_module_tokens(pal)
    _sync_imported_modules()
    return pal


TEXT_SIZE = {'caption': 11, 'body': 13.5, 'heading': 18}
SPACING = {'small': 6, 'normal': 12, 'large': 18}


def luminance(color):
    channels = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
                for value in color[:3]]
    return sum(channel * weight for channel, weight in zip(channels, (.2126, .7152, .0722)))


def contrast_ratio(first, second):
    low, high = sorted((luminance(first), luminance(second)))
    return (high + .05) / (low + .05)


@lru_cache(maxsize=256)
def foreground_for(background):
    """Choose readable ink for opaque control colors across both dark and light themes."""
    light_ink = (0.96, 0.96, 0.98, 1.0)
    dark_ink = (0.07, 0.05, 0.14, 1.0)
    candidates = (C_TEXT, C_ON_PRIMARY, light_ink, dark_ink)
    return max(candidates, key=lambda color: contrast_ratio(color, background))


# Initialize default theme tokens on module load.
_sync_module_tokens(THEMES[DEFAULT_THEME_ID])

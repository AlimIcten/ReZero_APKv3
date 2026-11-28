"""Local, static presentation roles; no user data, network or Kivy state."""
from functools import lru_cache


def rgba(value):
    return tuple(int(value[index:index + 2], 16) / 255 for index in (1, 3, 5)) + (1.0,)


C_BG = rgba('#0E1014')
C_BG_DEEP = rgba('#090B0E')
C_SURFACE_LOW = rgba('#161920')
C_CARD = rgba('#161920')
C_SURFACE_CONTAINER = rgba('#1E222B')
C_SURFACE_HIGH = rgba('#262B36')
C_CARD_BORDER = rgba('#262B36')
C_HAIRLINE = rgba('#262B36')
C_TRANSPARENT = (0.0, 0.0, 0.0, 0.0)
C_INPUT_BG = rgba('#1E222B')
C_PRIMARY = rgba('#7CB3FF')
C_PRIMARY_CONTAINER = rgba('#1A3252')
C_ON_PRIMARY_CONTAINER = rgba('#D4E3FF')
C_SECONDARY_CONTAINER = rgba('#1B2838')
C_ON_SECONDARY_CONTAINER = rgba('#A5C8FF')
C_ACCENT = rgba('#7CB3FF')
C_NAV_PILL = rgba('#1A3252')
C_SECONDARY = rgba('#1E222B')
C_SUCCESS = rgba('#183E30')
C_WARNING = rgba('#4A3818')
C_DANGER = rgba('#5A2229')
C_SUCCESS_TEXT = rgba('#6EE7B7')
C_WARNING_TEXT = rgba('#FCD34D')
C_DANGER_TEXT = rgba('#FF897D')
C_TEXT = rgba('#F2F4F8')
C_MUTED = rgba('#9AA3B2')
C_DARK_TEXT = rgba('#001C3A')
C_DISABLED = rgba('#1B1F27')

TEXT_SIZE = {'caption': 11, 'body': 13.5, 'heading': 18}
SPACING = {'small': 6, 'normal': 12, 'large': 18}


def luminance(color):
    channels = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
                for value in color[:3]]
    return sum(channel * weight for channel, weight in zip(channels, (.2126, .7152, .0722)))


def contrast_ratio(first, second):
    low, high = sorted((luminance(first), luminance(second)))
    return (high + .05) / (low + .05)


@lru_cache(maxsize=128)
def foreground_for(background):
    """Choose readable ink for opaque control colors, including custom badges."""
    return max((C_TEXT, C_DARK_TEXT), key=lambda color: contrast_ratio(color, background))

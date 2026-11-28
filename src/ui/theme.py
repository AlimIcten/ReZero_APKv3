"""Local, static presentation roles; no user data, network or Kivy state."""
from functools import lru_cache


def rgba(value):
    return tuple(int(value[index:index + 2], 16) / 255 for index in (1, 3, 5)) + (1.0,)


C_BG = rgba('#111214')
C_SURFACE_LOW = rgba('#17191C')
C_CARD = rgba('#1B1D21')
C_CARD_BORDER = rgba('#2A2D33')
C_HAIRLINE = rgba('#25282E')
C_TRANSPARENT = (0.0, 0.0, 0.0, 0.0)
C_INPUT_BG = rgba('#131518')
C_PRIMARY = rgba('#3B6EA5')
C_ACCENT = rgba('#8AB4F8')
C_NAV_PILL = rgba('#243245')
C_SECONDARY = rgba('#262930')
C_SUCCESS = rgba('#1E4635')
C_WARNING = rgba('#4D3B1E')
C_DANGER = rgba('#5C262E')
C_SUCCESS_TEXT = rgba('#7BD4A8')
C_WARNING_TEXT = rgba('#E6BE78')
C_DANGER_TEXT = rgba('#F299A5')
C_TEXT = rgba('#F0F2F5')
C_MUTED = rgba('#9BA1AD')
C_DARK_TEXT = rgba('#111317')
C_DISABLED = rgba('#1F2126')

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

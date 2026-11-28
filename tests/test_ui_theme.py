"""Theme checks cover readability, input privacy and actual touch/state behavior."""
import importlib.util
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


@unittest.skipUnless(importlib.util.find_spec('kivy'), 'Kivy runtime required')
class UIThemeTests(unittest.TestCase):
    def test_controls_keep_readable_text_in_normal_pressed_and_disabled_states(self):
        from src.ui import theme
        from src.ui.widgets import ModernButton, StatusBadge
        for color in (theme.C_PRIMARY, theme.C_PRIMARY_CONTAINER, theme.C_SECONDARY,
                      theme.C_SECONDARY_CONTAINER, theme.C_SURFACE_CONTAINER,
                      theme.C_SUCCESS, theme.C_WARNING, theme.C_DANGER, (1, .9, .7, 1)):
            with self.subTest(color=color):
                button = ModernButton(text='İşlem 日本語', btn_color=color)
                for disabled, state in ((False, 'normal'), (False, 'down'), (True, 'normal')):
                    button.disabled, button.state = disabled, state
                    self.assertGreaterEqual(theme.contrast_ratio(button.color, button._c.rgba), 4.5)
                    if disabled:
                        self.assertEqual(list(button.disabled_color), list(button.color))
                badge = StatusBadge(text='TAMAM', badge_color=color)
                self.assertGreaterEqual(theme.contrast_ratio(badge.color, badge.badge_color), 4.5)
                button.cancel_event()

    def test_semantic_messages_are_readable_on_card_background(self):
        from src.ui import theme
        for color in (theme.C_TEXT, theme.C_MUTED, theme.C_ACCENT,
                      theme.C_SUCCESS_TEXT, theme.C_WARNING_TEXT, theme.C_DANGER_TEXT):
            with self.subTest(color=color):
                self.assertGreaterEqual(theme.contrast_ratio(color, theme.C_CARD), 4.5)

    def test_disabled_button_does_not_activate_and_enabled_touch_fires_once(self):
        from src.ui.widgets import ModernButton
        button = ModernButton(pos=(0, 0), size=(48, 48), size_hint=(None, None))
        callback = Mock()
        button.bind(on_release=callback)
        touch = SimpleNamespace(x=24, y=24, pos=(24, 24), ud={}, is_mouse_scrolling=False,
                                grab_current=None)
        touch.grab = lambda target: setattr(touch, 'grab_current', target)
        touch.ungrab = lambda target: setattr(touch, 'grab_current', None)
        button.disabled = True
        button.on_touch_down(touch)
        button.on_touch_up(touch)
        callback.assert_not_called()
        button.disabled = False
        button.on_touch_down(touch)
        button.on_touch_down(touch)  # Same event must not press twice.
        button.on_touch_up(touch)
        callback.assert_called_once()
        button.cancel_event()

    def test_crystal_resizes_without_allocating_canvas_or_intercepting_touch(self):
        from src.ui.widgets import CrystalMark
        mark = CrystalMark(pos=(11, 17), size=(24, 24))
        instructions = tuple(mark.canvas.children)
        for width, height in ((48, 48), (18, 22), (0, 0), (24, 24)):
            mark.size = width, height
            self.assertEqual(tuple(mark.canvas.children), instructions)
            for line in (mark._outline, mark._middle, mark._facets):
                for x, y in zip(line.points[::2], line.points[1::2]):
                    self.assertTrue(mark.x <= x <= mark.right)
                    self.assertTrue(mark.y <= y <= mark.top)
        self.assertFalse(mark.on_touch_down(SimpleNamespace(pos=mark.center)))

    def test_password_and_text_survive_focus_resize_and_larger_font(self):
        from kivy.metrics import Metrics
        from src.ui.widgets import ModernInput
        old = Metrics.fontscale
        self.addCleanup(setattr, Metrics, 'fontscale', old)
        Metrics.fontscale = 1.5
        field = ModernInput(text='synthetic-fixture', password=True,
                            size_hint=(None, None), size=(240, 48))
        field.do_layout()
        field.ti.focus = True
        field.size = (280, 56)
        field.do_layout()
        field._align_text()
        self.assertTrue(field.ti.password)
        self.assertEqual(field.text, 'synthetic-fixture')
        self.assertLessEqual(field.ti.line_height + field.ti.padding[1] + field.ti.padding[3],
                             field.ti.height + .01)
        self.assertGreater(field.ti.font_size, 13.5)
        field.ti.focus = False

    def test_radius_changes_update_drawn_shapes_immediately(self):
        from src.ui.widgets import CardBox, ModernButton
        card = CardBox(size=(200, 80))
        button = ModernButton(size=(100, 48))
        card.radius_val, button.radius_val = 22, 18
        self.assertEqual(card._bg_rect.radius[0], (22, 22))
        self.assertEqual(button._rect.radius[0], (18, 18))

    def test_icon_reuses_one_mesh_and_tint_does_not_rebuild_geometry(self):
        from src.ui.widgets import LineIcon
        icon = LineIcon(kind='library', size=(24, 24))
        instructions = tuple(icon.canvas.children)
        vertices = list(icon._mesh.vertices)
        icon.tint = (.8, .6, .9, 1)
        self.assertEqual(list(icon._mesh.vertices), vertices)
        for kind in ('translate', 'toc', 'library', 'models', 'settings', 'back'):
            icon.kind = kind
            icon.size = (32, 32)
            self.assertEqual(tuple(icon.canvas.children), instructions)
            self.assertTrue(icon._mesh.indices)
            self.assertLess(max(icon._mesh.indices), len(icon._mesh.vertices) // 4)

    def test_header_icon_button_preserves_label_texture_and_toggles_dot(self):
        from src.ui.widgets import HeaderIconButton
        from src.ui.theme import C_PRIMARY, C_TRANSPARENT
        btn = HeaderIconButton(text='Ayarlar', kind='settings')
        tex = btn.label.texture
        btn.active = True
        btn.show_dot = True
        self.assertIs(btn.label.texture, tex)
        self.assertEqual(tuple(btn._dot_c.rgba), C_PRIMARY)
        btn.show_dot = False
        self.assertEqual(tuple(btn._dot_c.rgba), C_TRANSPARENT)


if __name__ == '__main__':
    unittest.main()

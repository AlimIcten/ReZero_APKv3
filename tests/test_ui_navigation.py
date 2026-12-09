"""Bottom navigation preserves input and controller actions at phone widths."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec('kivy'), 'Kivy runtime required')
class UINavigationTests(unittest.TestCase):
    def test_short_keyboard_viewport_keeps_focused_field_and_actions_then_restores_header(self):
        import main
        from kivy.core.window import Window
        from kivy.metrics import dp
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, \
                synthetic_layout(Path(directory), height=640, fontscale=1.5) as layout:
            app = main.EMTTranslatorApp(services=layout.services)
            app.root = layout
            with patch.object(main, 'platform', 'android'), \
                    patch.object(main, 'configure_android_keyboard'), \
                    patch.object(app, '_request_android_permissions'):
                app.on_start()
            self.settle(layout)
            before = sum(1 for _ in layout.walk())
            field = layout.range_input.ti
            field.text = '11.5-75B'
            field.focus = True
            Window.size = (360, 200)
            layout.size = Window.size
            Window.dispatch('on_resize', *Window.size)
            for _ in range(20):
                self.settle(layout)
            self.assertIsNone(layout.header_banner.parent)
            self.assertTrue(field.focus)
            viewport = layout.translate_screen.viewport
            bottom = field.to_window(*field.pos)[1]
            viewport_bottom = viewport.to_window(*viewport.pos)[1]
            self.assertGreaterEqual(bottom, viewport_bottom - 1)
            self.assertLessEqual(bottom + field.height, viewport_bottom + viewport.height + 1)
            self.assertGreaterEqual(layout.start_btn.height, dp(48))
            for button in layout._navigation_bar.children:
                self.assertGreaterEqual(button.width, dp(48))
                self.assertGreaterEqual(button.height, dp(48))
                self.assertEqual(button.label.opacity, 0)
            field.focus = False
            Window.size = (360, 640)
            layout.size = Window.size
            Window.dispatch('on_resize', *Window.size)
            self.settle(layout)
            self.assertIs(layout.header_banner.parent, layout)
            self.assertEqual(field.text, '11.5-75B')
            self.assertEqual(sum(1 for _ in layout.walk()), before)
            self.assertTrue(all(button.label.opacity == 1 for button in layout._navigation_bar.children))
            for _ in range(49):
                for height in (200, 640):
                    Window.size = (360, height)
                    layout.size = Window.size
                    Window.dispatch('on_resize', *Window.size)
                    self.settle(layout)
            self.assertEqual(sum(1 for _ in layout.walk()), before)
            self.assertEqual(len(layout._ui_jobs._callbacks), 0)
            app.on_stop()

    def test_short_resize_keeps_static_and_nested_search_fields_accessible(self):
        import main
        from kivy.core.window import Window
        from kivy.uix.scrollview import ScrollView
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, \
                synthetic_layout(Path(directory), height=640, fontscale=1.5) as layout:
            app = main.EMTTranslatorApp(services=layout.services)
            app.root = layout
            with patch.object(main, 'platform', 'android'), \
                    patch.object(main, 'configure_android_keyboard'), \
                    patch.object(app, '_request_android_permissions'):
                app.on_start()
            for tab, name in (('library', 'search_input'), ('models', 'gl_search_input'),
                              ('settings', 'api_key_input')):
                with self.subTest(tab=tab):
                    layout.switch_tab(tab)
                    self.settle(layout)
                    field = getattr(layout.sm.current_screen, name).ti
                    field.focus = True
                    Window.size = (360, 190)
                    layout.size = Window.size
                    Window.dispatch('on_resize', *Window.size)
                    for _ in range(20):
                        self.settle(layout)
                    self.assertTrue(field.focus)
                    # Library search has no scroll ancestor. In that case
                    # traversal must stop before Window's self-parent.
                    boundary = layout.sm.current_screen
                    parent = field.parent
                    while parent is not layout:
                        if isinstance(parent, ScrollView):
                            boundary = parent
                            break
                        parent = parent.parent
                    bottom = field.to_window(*field.pos)[1]
                    low = boundary.to_window(*boundary.pos)[1]
                    self.assertGreaterEqual(bottom, low - 1)
                    self.assertLessEqual(bottom + field.height, low + boundary.height + 1)
                    self.assertEqual(len(layout._ui_jobs._callbacks), 0)
                    field.focus = False
                    Window.size = (360, 640)
                    layout.size = Window.size
                    Window.dispatch('on_resize', *Window.size)
                    self.settle(layout)
            app.on_stop()

    def test_android_resize_reveals_focused_range_and_cleans_pending_work_on_stop(self):
        import main
        from kivy.core.window import Window
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            app = main.EMTTranslatorApp(services=layout.services)
            app.root = layout
            with patch.object(main, 'platform', 'android'), \
                    patch.object(main, 'configure_android_keyboard'), \
                    patch.object(app, '_request_android_permissions'):
                app.on_start()
            field = layout.range_input.ti
            field.text = '0-75B'
            field.focus = True
            Window.size = (360, 400)
            layout.size = Window.size
            Window.dispatch('on_resize', *Window.size)
            with patch.object(layout.translate_screen.viewport, 'scroll_to',
                              wraps=layout.translate_screen.viewport.scroll_to) as scroll:
                for _ in range(20):
                    self.settle(layout)
                scroll.assert_called_with(field, padding=8, animate=False)
            viewport = layout.translate_screen.viewport
            bottom = viewport.to_widget(*field.to_window(*field.pos))[1]
            self.assertGreaterEqual(bottom, -1)
            self.assertEqual(field.text, '0-75B')
            app._on_window_size()
            self.assertTrue(layout._ui_jobs._callbacks)
            app.on_stop()
            self.assertFalse(app._keyboard_resize_bound)
            self.assertEqual(layout._ui_jobs._callbacks, {})
            Window.size = (360, 450)
            Window.dispatch('on_resize', *Window.size)
            self.assertEqual(layout._ui_jobs._callbacks, {})

    def test_android_insets_mode_adjusts_padding_without_surface_resize(self):
        import main
        from kivy.core.window import Window
        from kivy.metrics import dp
        from tools.benchmark_ui import synthetic_layout

        class FakeImeMonitor:
            uses_insets = True

            def __init__(self):
                self.ime_height = 0
                self.refreshes = 0

            def request_refresh(self):
                self.refreshes += 1

        monitor = FakeImeMonitor()
        with tempfile.TemporaryDirectory() as directory, \
                synthetic_layout(Path(directory), height=640, fontscale=1.5) as layout:
            app = main.EMTTranslatorApp(services=layout.services)
            app.root = layout
            with patch.object(main, 'platform', 'android'), \
                    patch.object(main, 'configure_android_keyboard', return_value=monitor), \
                    patch.object(app, '_request_android_permissions'):
                app.on_start()
            self.settle(layout)
            original_window_size = tuple(Window.size)
            field = layout.range_input.ti
            field.focus = True
            app._on_input_focus_changed(True)
            self.assertIsNotNone(app._ime_poll_ev)

            # IME opens to 440 px while SDL SurfaceView size stays unchanged (360x640)
            monitor.ime_height = 440
            app._poll_android_ime(0.06)
            for _ in range(20):
                self.settle(layout)
            self.assertEqual(tuple(Window.size), original_window_size)
            self.assertIsNone(layout.header_banner.parent)
            self.assertTrue(layout._navigation_bar.compact)
            self.assertGreaterEqual(layout.padding[3], 440)
            viewport = layout.translate_screen.viewport
            bottom = field.to_window(*field.pos)[1]
            viewport_bottom = viewport.to_window(*viewport.pos)[1]
            self.assertGreaterEqual(bottom, viewport_bottom - 1)
            self.assertLessEqual(bottom + field.height, viewport_bottom + viewport.height + 1)

            # IME closes and focus is lost; header and padding restore and polling stops
            field.focus = False
            monitor.ime_height = 0
            app._on_input_focus_changed(False)
            app._ime_idle_since = main.time.monotonic() - 1.0
            keep_running = app._poll_android_ime(0.06)
            self.settle(layout)
            self.assertFalse(keep_running)
            self.assertIsNone(app._ime_poll_ev)
            self.assertIs(layout.header_banner.parent, layout)
            self.assertFalse(layout._navigation_bar.compact)
            self.assertEqual(layout.padding[3], dp(10))
            app.on_stop()

    def settle(self, layout):
        from kivy.clock import Clock
        from kivy.lang import Builder
        from kivy.uix.recyclelayout import RecycleLayout
        for _ in range(8):
            Clock.tick()
            Builder.sync()
            for child in layout.walk():
                if hasattr(child, 'do_layout') and not isinstance(child, RecycleLayout):
                    child.do_layout()

    def test_navigation_targets_and_wrapped_labels_fit_large_font_and_narrow_screen(self):
        from tools.benchmark_ui import synthetic_layout
        from kivy.metrics import dp
        for width, height, scale in ((360, 800, 1), (412, 915, 1), (360, 640, 1.5)):
            with self.subTest(width=width, scale=scale), tempfile.TemporaryDirectory() as directory:
                with synthetic_layout(Path(directory), width=width, height=height, fontscale=scale) as layout:
                    self.settle(layout)
                    self.assertLessEqual(layout._navigation_bar.top, layout.sm.y + 1)
                    for button in (layout.tab_btn_translate, layout.tab_btn_toc, layout.tab_btn_gallery,
                                   layout.tab_btn_library, layout.tab_btn_models, layout.tab_btn_settings):
                        self.assertGreaterEqual(button.width, dp(48))
                        self.assertGreaterEqual(button.height, dp(48))
                        button.label.texture_update()
                        self.assertLessEqual(button.label.texture_size[1], button.label.height + 1)
                        self.assertFalse(button.label.markup)
                    self.assertGreaterEqual(layout.key_indicator_btn.height, dp(48))

    def test_each_navigation_action_runs_once_and_keeps_arc_range_and_unsaved_key(self):
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory:
            with synthetic_layout(Path(directory)) as layout:
                layout.arc_input.text = '7'
                layout.range_input.text = '11.5-75B'
                layout.api_key_input.text = 'synthetic-unsaved-fixture'
                for name, button in (('gallery', layout.tab_btn_gallery), ('library', layout.tab_btn_library),
                                     ('settings', layout.tab_btn_settings), ('models', layout.tab_btn_models),
                                     ('toc', layout.tab_btn_toc), ('translate', layout.tab_btn_translate)):
                    with patch.object(layout, 'switch_tab', wraps=layout.switch_tab) as action:
                        button.dispatch('on_press')
                        action.assert_called_once_with(name)
                    self.assertEqual(layout.sm.current, name)
                    self.assertTrue(button.active)
                self.assertEqual(layout.arc_input.text, '7')
                self.assertEqual(layout.range_input.text, '11.5-75B')
                self.assertEqual(layout.api_key_input.text, 'synthetic-unsaved-fixture')
                self.assertTrue(layout.api_key_input.ti.password)
                self.assertFalse(layout.is_running)
                self.assertFalse((Path(directory) / 'gemini_api_key.enc').exists())
                self.assertFalse((Path(directory) / '.env').exists())

    def test_drag_over_source_button_scrolls_without_changing_source_or_starting(self):
        from tools.benchmark_ui import synthetic_layout
        from kivy.base import EventLoop
        from kivy.core.window import Window
        from kivy.input.motionevent import MotionEvent

        class Touch(MotionEvent):
            def depack(self, args):
                self.sx, self.sy = args['x'], args['y']
                super().depack(args)

        def position(x, y):
            return {'x': x / (Window.width - 1), 'y': y / (Window.height - 1)}

        with tempfile.TemporaryDirectory() as directory:
            with synthetic_layout(Path(directory), height=640, fontscale=1.5) as layout:
                self.settle(layout)
                starts = []
                layout.start_btn.bind(on_press=lambda *_: starts.append(True))
                viewport = layout.translate_screen.viewport
                self.assertGreater(viewport.children[0].height, viewport.height)
                before = viewport.scroll_y
                x, y = layout.btn_src_syo.to_window(*layout.btn_src_syo.center)
                touch = Touch('ui-test', 1, position(x, y), is_touch=True, type_id='touch')
                touch.profile = ['pos']
                EventLoop.post_dispatch_input('begin', touch)
                touch.move(position(x, y + 80))
                EventLoop.post_dispatch_input('update', touch)
                EventLoop.post_dispatch_input('end', touch)
                self.settle(layout)
                self.assertEqual(starts, [])
                self.assertFalse(layout.is_running)
                self.assertEqual(layout.selected_source, 'wct')
                self.assertNotEqual(viewport.scroll_y, before)

    def test_selection_changes_keep_label_textures_without_rasterizing_again(self):
        from kivy.graphics import Color
        from src.ui.theme import C_ACCENT, C_MUTED
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory:
            with synthetic_layout(Path(directory)) as layout:
                self.settle(layout)
                buttons = (layout.tab_btn_translate, layout.tab_btn_toc, layout.tab_btn_gallery,
                           layout.tab_btn_library, layout.tab_btn_models, layout.tab_btn_settings)
                textures = [button.label.texture for button in buttons]
                texture_changes = []
                for button in buttons:
                    button.label.bind(texture=lambda *_: texture_changes.append(True))
                for selected in buttons:
                    for button in buttons:
                        button.active = button is selected
                    self.settle(layout)
                    for button, texture in zip(buttons, textures):
                        self.assertIs(button.label.texture, texture)
                        ink = next(item for item in button.label.canvas.children if isinstance(item, Color))
                        self.assertEqual(tuple(ink.rgba), C_ACCENT if button.active else C_MUTED)
                self.assertEqual(texture_changes, [])

    def test_gallery_tab_volume_filter_and_fullscreen_back_key(self):
        import main
        from src.wiki_illustrations import IllustrationItem
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            app = main.EMTTranslatorApp(services=layout.services)
            app.root = layout
            layout.switch_tab('gallery')
            self.settle(layout)
            self.assertEqual(layout.sm.current, 'gallery')
            self.assertEqual(layout.gallery_screen.gallery_rv.data, [])

            # Seed cached index + thumb file without network
            repo = layout.services.get_illustration_repository()
            cache = layout.services.get_illustration_cache()
            thumb_url_26 = 'https://static.wikia.nocookie.net/rezero/images/v26.jpg'
            thumb_url_27 = 'https://static.wikia.nocookie.net/rezero/images/v27.jpg'
            cache._http_get_bytes = lambda _u: b'\xff\xd8\xff\xe0' + b'\x00' * 32
            cache.fetch_to_cache(thumb_url_26, tier='thumb')
            cache.fetch_to_cache(thumb_url_27, tier='thumb')
            cache.fetch_to_cache(thumb_url_26, tier='full')
            repo._data = {
                'schema_version': 3,
                'available_arcs': list(range(1, 11)),
                'arcs': {'7': {'volumes': [26, 27], 'fetched_at': 100.0}},
                'volumes': {
                    '26': {'fetched_at': 100.0, 'items': [
                        IllustrationItem(26, 'V26_Cover.jpg', 'Cilt 26 · Kapak', 'cover',
                                         thumb_url_26, thumb_url_26, 800, 1200).to_dict()
                    ]},
                    '27': {'fetched_at': 100.0, 'items': [
                        IllustrationItem(27, 'V27_Cover.jpg', 'Cilt 27 · Kapak', 'cover',
                                         thumb_url_27, thumb_url_27, 800, 1200).to_dict()
                    ]},
                },
            }

            layout.refresh_gallery_from_cache()
            self.settle(layout)
            self.assertEqual(len(layout.gallery_screen.gallery_rv.data), 2)
            self.assertEqual(layout.gallery_screen.total_label.text, '2 görsel')

            # Filter to single LN volume
            layout._set_gallery_volume(26)
            self.settle(layout)
            self.assertEqual(len(layout.gallery_screen.gallery_rv.data), 1)
            self.assertEqual(layout.gallery_screen.vol_select.text, 'Cilt 26')

            # Open fullscreen modal and dismiss with Android back key (keycode 27)
            layout._on_open_gallery_item(0)
            self.settle(layout)
            self.assertIsNotNone(layout.gallery_screen._popup)
            self.assertTrue(app._on_keyboard(None, 27))
            self.assertIsNone(layout.gallery_screen._popup)
            app.on_stop()

    def test_five_tab_nav_bar_and_contextual_settings_header_roundtrip(self):
        import main
        from src.ui.widgets import HeaderIconButton, NavigationButton
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            app = main.EMTTranslatorApp(services=layout.services)
            app.root = layout
            nav_children = [c for c in layout._navigation_bar.children if isinstance(c, NavigationButton)]
            self.assertEqual(len(nav_children), 5)
            self.assertIsInstance(layout.tab_btn_settings, HeaderIconButton)
            self.assertIs(layout.tab_btn_settings.parent, layout.header_banner)

            layout.switch_tab('library')
            self.settle(layout)
            layout.tab_btn_settings.dispatch('on_press')
            self.settle(layout)
            self.assertEqual(layout.sm.current, 'settings')
            self.assertEqual(layout._navigation_bar.height, 0)
            self.assertTrue(layout._navigation_bar.disabled)
            self.assertEqual(layout._header_title_lbl.text, 'Ayarlar')
            self.assertFalse(layout._header_back_btn.disabled)

            # Android back key from Settings returns to the last active main tab ('library')
            self.assertTrue(app._on_keyboard(None, 27))
            self.settle(layout)
            self.assertEqual(layout.sm.current, 'library')
            self.assertGreater(layout._navigation_bar.height, 0)
            self.assertFalse(layout._navigation_bar.disabled)
            self.assertEqual(layout._header_title_lbl.text, 'EMT Translator')
            app.on_stop()

    def test_repeat_tab_switches_skip_redundant_rebuilds_and_preserve_gallery_scroll(self):
        from unittest.mock import patch
        from src.wiki_illustrations import IllustrationItem
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory), chapters=5) as layout:
            # 1) Sözlük (models): first visit populates, repeat visit with unchanged glossary skips search & RV rebuild
            layout.switch_tab('models')
            self.settle(layout)
            self.assertGreater(len(layout.gl_rv.data), 0)
            gl = layout.services.get_glossary(layout.services.get_config().glossary.path)
            layout.switch_tab('translate')
            with patch.object(gl, 'search', wraps=gl.search) as search_spy, \
                    patch.object(layout.gl_rv, 'refresh_from_data', wraps=layout.gl_rv.refresh_from_data) as gl_refresh:
                layout.switch_tab('models')
                search_spy.assert_not_called()
                gl_refresh.assert_not_called()

            # Mutating glossary invalidates cache and refreshes cleanly on next visit
            gl.add_user_term('EchidnaTestTerm', 'EkidnaDeneme')
            layout.switch_tab('translate')
            layout.switch_tab('models')
            self.assertTrue(any(row['src_term'] == 'EchidnaTestTerm' for row in layout.gl_rv.data))

            # 2) Galeri: repeat visit with unchanged arc/volume skips disk stat loop & keeps scroll_y
            repo = layout.services.get_illustration_repository()
            cache = layout.services.get_illustration_cache()
            thumb_url = 'https://static.wikia.nocookie.net/rezero/images/v26.jpg'
            cache._http_get_bytes = lambda _u: b'\xff\xd8\xff\xe0' + b'\x00' * 32
            cache.fetch_to_cache(thumb_url, tier='thumb')
            repo._data = {
                'schema_version': 3,
                'available_arcs': list(range(1, 11)),
                'arcs': {'7': {'volumes': [26], 'fetched_at': 100.0}},
                'volumes': {
                    '26': {'fetched_at': 100.0, 'items': [
                        IllustrationItem(26, f'V26_{i}.jpg', f'Cilt 26 · #{i}', 'illustration',
                                         thumb_url, thumb_url, 800, 1200).to_dict()
                        for i in range(12)
                    ]},
                },
            }
            layout.switch_tab('gallery')
            self.settle(layout)
            self.assertEqual(len(layout.gallery_screen.gallery_rv.data), 12)
            layout.gallery_screen.gallery_rv.scroll_y = 0.42
            layout.switch_tab('translate')
            with patch.object(cache, 'get_cached_path', wraps=cache.get_cached_path) as stat_spy:
                layout.switch_tab('gallery')
                stat_spy.assert_not_called()
            self.assertAlmostEqual(layout.gallery_screen.gallery_rv.scroll_y, 0.42, places=2)

            # 3) Kütüphane: repeat visit with unchanged entries skips full RV data replacement
            layout.switch_tab('library')
            self.settle(layout)
            layout.switch_tab('translate')
            with patch.object(layout.library_rv, 'refresh_from_data', wraps=layout.library_rv.refresh_from_data) as lib_refresh:
                layout.switch_tab('library')
                lib_refresh.assert_not_called()

    def test_floating_nav_bar_and_live_character_theme_switch(self):
        from src.ui import theme
        from src.ui.widgets import DividerLine, FloatingNavBar
        from tools.benchmark_ui import synthetic_layout
        self.addCleanup(lambda: theme.set_active_theme(theme.DEFAULT_THEME_ID))
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            self.assertIsInstance(layout._navigation_bar, FloatingNavBar)
            self.assertGreaterEqual(layout._navigation_bar.radius_val, 18)
            div = DividerLine()
            self.assertEqual(tuple(div._c.rgba), theme.get_active_theme()['divider'])

            layout.apply_character_theme('beatrice', persist=False)
            self.settle(layout)
            beatrice = theme.get_theme('beatrice')
            self.assertEqual(theme.get_active_theme()['id'], 'beatrice')
            self.assertEqual(tuple(layout._bg_c.rgba), beatrice['bg'])
            self.assertEqual(tuple(layout._navigation_bar.bg_color), beatrice['nav_bg'])
            self.assertEqual(tuple(layout._navigation_bar._active_c.rgba), beatrice['accent'])
            # Non-current screens and newly built lazy tabs must also reflect Beatrice
            layout.switch_tab('settings', animate=False)
            layout.apply_character_theme('subaru', persist=False)
            layout.apply_character_theme('beatrice', persist=False)
            self.settle(layout)
            self.assertEqual(tuple(layout._header_crystal.tint), beatrice['accent'])
            self.assertEqual(tuple(layout.translate_screen.resume_title_lbl.color), beatrice['text'])
            self.assertEqual(tuple(layout.translate_screen.start_btn.btn_color), beatrice['accent'])
            # Lazy-built LibraryView opened AFTER theme change must build in Beatrice colors
            layout.switch_tab('library', animate=False)
            self.settle(layout)
            self.assertEqual(tuple(layout.library_screen.tools_button.btn_color), beatrice['surface'])
            self.assertEqual(tuple(layout.library_screen._lib_summary_label.color), beatrice['text_sec'])

            layout.apply_character_theme('subaru', persist=False)
            self.settle(layout)
            subaru = theme.get_theme('subaru')
            self.assertEqual(tuple(layout._bg_c.rgba), subaru['bg'])
            self.assertEqual(tuple(layout._navigation_bar._active_c.rgba), subaru['accent'])

    def test_rapid_tab_transitions_cancel_previous_animations_and_end_opaque(self):
        from kivy.animation import Animation
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            for tab in ('toc', 'library', 'gallery', 'models', 'translate', 'library'):
                layout.switch_tab(tab, animate=True)
            # Tick animations to completion
            for _ in range(15):
                self.settle(layout)
            self.assertEqual(layout.sm.current, 'library')
            self.assertAlmostEqual(layout.sm.current_screen.opacity, 1.0, places=2)
            # Cancel animations cleanly on shutdown
            layout.on_stop()
            Animation.cancel_all(layout.sm.current_screen)


if __name__ == '__main__':
    unittest.main()

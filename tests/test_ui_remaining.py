"""Remaining-screen acceptance: identity, privacy, layout and local mutations."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(importlib.util.find_spec('kivy'), 'Kivy runtime required')
class RemainingScreenTests(unittest.TestCase):
    def settle(self):
        from kivy.clock import Clock
        from kivy.lang import Builder
        for _ in range(8):
            Clock.tick()
            Builder.sync()

    def test_closed_forms_build_once_keep_pending_logs_and_stay_lazy_on_stop(self):
        import main
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            panels = (layout.toc_screen.operations, layout.models_screen.add_term,
                      layout.settings_screen.advanced)
            self.assertTrue(all(panel._content is None for panel in panels))
            layout.append_log('Kapalı panelde saklanan kayıt')
            self.settle()
            self.assertTrue(all(panel._content is None for panel in panels))
            layout.gl_src_input.text = 'Korunan terim'
            self.assertFalse(panels[1].expanded)
            for panel in panels:
                panel.expanded = True
                first = panel.content
                for _ in range(50):
                    panel.expanded = False
                    panel.expanded = True
                    self.assertIs(panel.content, first)
                    self.assertEqual(len(panel.children), 2)
            self.assertEqual(layout.gl_src_input.text, 'Korunan terim')
            self.assertIn('Kapalı panelde saklanan kayıt', layout.log_label.text)
            self.assertIn(layout.log_label, list(layout.log_scroll.walk()))
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            from kivy.animation import Animation
            scroll = layout.log_scroll
            Animation(scroll_y=.5, duration=30).start(scroll)
            app = main.EMTTranslatorApp(services=layout.services)
            app.root = layout
            app.on_stop()
            self.assertFalse(any(scroll.uid in animation._widgets for animation in Animation._instances))
            self.assertTrue(all(panel._content is None for panel in (
                layout.toc_screen.operations, layout.models_screen.add_term,
                layout.settings_screen.advanced)))

    def test_synthetic_fixture_restores_global_app_and_detaches_cleanup_root(self):
        import main
        from kivy.app import App
        from kivy.core.window import Window
        from tools.benchmark_ui import synthetic_layout
        previous = App.get_running_app()
        self.addCleanup(setattr, App, '_running_app', previous)
        sentinel = main.EMTTranslatorApp()
        original_app = main.EMTTranslatorApp
        created = []
        def create_app(**kwargs):
            app = original_app(**kwargs)
            created.append(app)
            return app
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(main, 'EMTTranslatorApp', side_effect=create_app):
                with synthetic_layout(Path(directory)) as layout:
                    main.EMTTranslatorApp(services=layout.services)
            self.assertIs(App.get_running_app(), sentinel)
            self.assertIsNone(created[-1].root)
            self.assertNotIn(layout, Window.children)
            self.assertFalse(layout._ui_alive)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
                with synthetic_layout(Path(directory)):
                    raise RuntimeError('fixture failure')
            self.assertIs(App.get_running_app(), sentinel)

    def test_models_build_on_first_access_keep_edits_and_stay_unbuilt_on_shutdown(self):
        import main
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            view = layout.settings_screen
            self.assertFalse(view._models_built)
            self.assertIsNone(view.models_disclosure._content)
            field = layout.gl_src_input
            self.assertFalse(view._models_built)
            field.text = 'Korunan terim'
            model_field = layout.new_model_input
            self.assertTrue(view._models_built)
            layout.switch_tab('settings')
            layout.settings_screen.models_disclosure.expanded = True
            layout.new_model_input.text = 'fixture-unsaved'
            layout.switch_tab('translate')
            layout.switch_tab('settings')
            self.assertIs(layout.gl_src_input, field)
            self.assertEqual(field.text, 'Korunan terim')
            self.assertEqual(layout.new_model_input.text, 'fixture-unsaved')
            self.assertIs(layout.new_model_input, model_field)
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            app = main.EMTTranslatorApp(services=layout.services)
            app.root = layout
            app.on_stop()
            self.assertFalse(layout.settings_screen._models_built)
            self.assertIsNone(layout.settings_screen.models_disclosure._content)

    def test_prologue_progress_is_not_empty_history_and_autofills_the_actual_arc(self):
        from tools.benchmark_ui import synthetic_layout
        for completed in (False, True):
            with self.subTest(completed=completed), tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
                manager = layout.services.checkpoint_manager()
                state = manager.create_state('arc12_chapter0', ['Source'], source_type='wct')
                if completed:
                    state.translated_paragraphs=['Çeviri'];state.current_index=1
                    manager.mark_completed(state)
                else:
                    manager.save(state)
                progress = layout.services.get_local_progress(source='wct')
                self.assertTrue(progress.has_local_progress)
                layout.refresh_smart_resume_banner(auto_fill_initial=True)
                self.assertNotIn('Kayıtlı ilerleme yok',layout.resume_info_lbl.text)
                self.assertIn('Bölüm 0',layout.resume_info_lbl.text)
                self.assertEqual(layout.arc_input.text,'12')
                self.assertEqual(layout.range_input.text,'1' if completed else '0')
                self.assertFalse(layout.is_running)
                self.assertFalse(layout.services.get_local_progress(source='syosetu').has_local_progress)

    def test_visible_key_is_masked_on_navigation_direct_screen_leave_pause_and_stop(self):
        import main
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            marker='synthetic-unsaved-key'
            layout.api_key_input.text=marker
            for mode in ('navigation','screen','pause','stop'):
                layout.switch_tab('settings')
                layout._toggle_api_visibility(None)
                self.assertFalse(layout.api_key_input.ti.password)
                app=main.EMTTranslatorApp(services=layout.services);app.root=layout
                if mode=='navigation': layout.switch_tab('toc')
                elif mode=='screen': layout.sm.current='translate';self.settle()
                elif mode=='pause': self.assertTrue(app.on_pause())
                else: app.on_stop()
                self.assertTrue(layout.api_key_input.ti.password)
                self.assertEqual(layout.api_key_input.text,marker)
                self.assertEqual(layout.btn_toggle_pw.text,'Anahtarı Göster')
            self.assertNotIn(marker,layout.log_label.text)
            self.assertNotIn(marker,layout.mini_log_label.text)
            self.assertFalse((Path(directory)/'.env').exists())

    def test_toc_rows_keep_original_source_arc_context_and_clear_recycled_callbacks(self):
        from tools.benchmark_ui import synthetic_layout
        from src.toc_manager import TOCEntry
        from src.ui.widgets import TOCRecycleRow
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            toc=layout.services.get_toc_manager()
            entries=[TOCEntry(7,'75B','日本語 [b] İ/ı',source_type='wct')]
            with patch.object(toc,'get_cached_entries',return_value=entries):
                layout.toc_selected_arc=7;layout.toc_selected_source='wct'
                layout.refresh_toc_view_from_cache()
            data=layout.toc_rv.data[0]
            row=TOCRecycleRow();row.refresh_view_attrs(None,0,data)
            layout.toc_selected_arc=8;layout.toc_selected_source='syosetu'
            with patch.object(layout.services,'create_pipeline') as pipeline:
                row._on_action_pressed(None)
                self.assertEqual(layout.selected_source,'wct')
                self.assertEqual(layout.arc_input.text,'7')
                self.assertEqual(layout.range_input.text,'75B')
                pipeline.assert_not_called()
                row.refresh_view_attrs(None,1,{})
                layout.arc_input.text='9'
                row._on_action_pressed(None)
                self.assertEqual(layout.arc_input.text,'9')

    def test_remaining_buttons_fields_and_wrapped_status_fit_three_layouts(self):
        from tools.benchmark_ui import synthetic_layout
        from src.ui.widgets import ModernButton,ModernInput,FlowLabel,TOCRecycleRow
        from kivy.metrics import dp
        for width,height,scale in ((360,800,1),(412,915,1),(360,640,1.5)):
            with self.subTest(width=width,height=height), tempfile.TemporaryDirectory() as directory, \
                    synthetic_layout(Path(directory),width=width,height=height,fontscale=scale) as layout:
                for tab in ('toc','models','settings'):
                    layout.switch_tab(tab)
                    if tab=='toc':layout.toc_screen.operations.expanded=True
                    if tab=='models':layout.models_screen.add_term.expanded=True
                    if tab=='settings':layout.settings_screen.advanced.expanded=True
                    self.settle()
                    view={'toc':layout.toc_screen,'models':layout.models_screen,'settings':layout.settings_screen}[tab]
                    for widget in view.walk():
                        if isinstance(widget,(ModernButton,ModernInput)):
                            self.assertGreaterEqual(widget.width,dp(48),getattr(widget,'text','input'))
                            self.assertGreaterEqual(widget.height,dp(48),getattr(widget,'text','input'))
                        if isinstance(widget,FlowLabel):
                            self.assertFalse(widget.markup)
                            self.assertGreaterEqual(widget.height,widget.texture_size[1])
                layout.settings_screen.models_disclosure.expanded = True
                layout.refresh_models_list(); self.settle()
                for widget in layout.settings_screen.walk():
                    if isinstance(widget,ModernButton):
                        self.assertGreaterEqual(widget.height,dp(48))
                        self.assertGreaterEqual(widget.width,dp(48))
                row=TOCRecycleRow()
                row.refresh_view_attrs(None,0,{'chapter_key':'0','badge_text':'PROLOG','main_title':'İ/ı 日本語 '*20})
                row.width=dp(336);row.do_layout()
                for child in row.children:
                    if hasattr(child,'do_layout'):child.do_layout()
                self.assertGreaterEqual(row.act_btn.height,dp(48))
                self.assertFalse(row.title_lbl.markup)

    def test_compact_toc_uses_available_height_and_scales_without_nested_scrolling(self):
        from tools.benchmark_ui import synthetic_layout
        from src.toc_manager import TOCEntry
        from src.ui.widgets import TOCRecycleRow
        from kivy.uix.scrollview import ScrollView
        from kivy.metrics import dp
        for width, height, scale, minimum in ((360,800,1,6),(412,915,1,7),(360,640,1.5,2)):
            with self.subTest(width=width, scale=scale), tempfile.TemporaryDirectory() as directory, \
                    synthetic_layout(Path(directory),width=width,height=height,fontscale=scale) as layout:
                entries = [TOCEntry(7,str(i),'İ/ı 日本語 başlık '*3,source_type='wct') for i in range(18)]
                with patch.object(layout.services.get_toc_manager(),'get_cached_entries',return_value=entries):
                    layout.switch_tab('toc')
                self.settle()
                view = layout.toc_screen
                self.assertEqual([w for w in view.walk() if isinstance(w, ScrollView)], [view.toc_rv])
                rows = [w for w in view.walk() if isinstance(w, TOCRecycleRow)]
                self.assertTrue(rows)
                row = rows[0]
                viewport_bottom = view.toc_rv.to_window(*view.toc_rv.pos)[1]
                viewport_top = viewport_bottom + view.toc_rv.height
                full_rows = [item for item in rows
                             if item.to_window(*item.pos)[1] >= viewport_bottom - .5
                             and item.to_window(*item.pos)[1] + item.height <= viewport_top + .5]
                self.assertGreaterEqual(len(full_rows), minimum)
                self.assertGreaterEqual(row.act_btn.height, dp(48))
                self.assertGreaterEqual(row.act_btn.width, dp(48))
                self.assertEqual(view.total_label.text, '18 bölüm')
                for total in (18, 116, 5000):
                    view.total_label.text = f'{total} bölüm'
                    self.settle()
                    menu = view.total_label.parent.children[0]
                    title = view.total_label.parent.children[-1]
                    self.assertLessEqual(view.total_label.texture_size[0], view.total_label.width)
                    self.assertLessEqual(view.total_label.right, menu.x)
                    self.assertLessEqual(title.right, view.total_label.x)
                    self.assertLessEqual(title.texture_size[1], title.height + 1)
                for selector in (view.source_select, view.toc_arc_lbl):
                    self.assertGreater(min(selector._chevron.points[::2]), selector.x + selector.width * .75)
                self.assertLessEqual(layout.header_banner.height, dp(96))

    def test_compact_toc_menu_keeps_snapshot_and_closes_on_navigation_or_stop(self):
        import main
        from tools.benchmark_ui import synthetic_layout
        from src.toc_manager import TOCEntry
        from src.ui.widgets import TOCRecycleRow, ModernButton, FlowLabel
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            entries = [TOCEntry(7,'75B','日本語 [b] İ/ı',source_type='wct')]
            with patch.object(layout.services.get_toc_manager(),'get_cached_entries',return_value=entries):
                layout.switch_tab('toc')
            row = TOCRecycleRow()
            row.refresh_view_attrs(None,0,layout.toc_rv.data[0])
            layout.toc_selected_arc, layout.toc_selected_source = 8, 'syosetu'
            row._on_menu_pressed(None)
            popup = layout.toc_screen._popup
            self.assertIsNotNone(popup)
            self.settle()
            self.assertLess(popup.height, layout.height * .6)
            self.assertTrue(any(isinstance(w, FlowLabel) and w.text == 'WCT · Arc 7 · Bölüm 75B'
                                for w in popup.walk()))
            row.refresh_view_attrs(None,1,{})
            with patch.object(layout.services,'create_pipeline') as pipeline:
                button = next(w for w in popup.walk() if isinstance(w, ModernButton)
                              and w.text == 'Çeviri İçin Seç')
                button.dispatch('on_press')
                self.assertEqual(layout.range_input.text,'75B')
                self.assertEqual(layout.arc_input.text,'7')
                self.assertEqual(layout.selected_source,'wct')
                pipeline.assert_not_called()
            self.assertIsNone(layout.toc_screen._popup)
            row._on_menu_pressed(None)
            self.assertIsNone(layout.toc_screen._popup)
            layout.switch_tab('toc')
            layout.toc_screen.show_sources()
            layout.switch_tab('settings')
            self.assertIsNone(layout.toc_screen._popup)
            layout.toc_screen.show_operations()
            app = main.EMTTranslatorApp(services=layout.services); app.root = layout
            app.on_stop()
            self.assertIsNone(layout.toc_screen._popup)

    def test_compact_toc_touch_opens_one_menu_and_drag_only_scrolls(self):
        from tools.benchmark_ui import synthetic_layout
        from src.toc_manager import TOCEntry
        from src.ui.widgets import TOCRecycleRow
        from kivy.base import EventLoop
        from kivy.core.window import Window
        from kivy.input.motionevent import MotionEvent

        class Touch(MotionEvent):
            def depack(self, args):
                self.sx, self.sy = args['x'], args['y']
                super().depack(args)

        def position(x, y):
            return {'x': x / (Window.width - 1), 'y': y / (Window.height - 1)}

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            entries = [TOCEntry(7, str(i), 'Başlık', source_type='wct') for i in range(30)]
            with patch.object(layout.services.get_toc_manager(), 'get_cached_entries', return_value=entries):
                layout.switch_tab('toc')
            self.settle()
            view = layout.toc_screen
            row = next(w for w in view.walk() if isinstance(w, TOCRecycleRow) and w.chapter_key == '0')
            x, y = row.act_btn.to_window(*row.act_btn.center)
            with patch.object(view, '_show_panel', wraps=view._show_panel) as show, \
                    patch.object(layout.services, 'create_pipeline') as pipeline:
                touch = Touch('toc-test', 1, position(x, y), is_touch=True, type_id='touch')
                touch.profile = ['pos']
                EventLoop.post_dispatch_input('begin', touch)
                EventLoop.post_dispatch_input('end', touch)
                self.settle()
                show.assert_called_once()
                self.assertIsNotNone(view._popup)
                view.dismiss_actions()
                self.settle()
                show.reset_mock()
                before = view.toc_rv.scroll_y
                touch = Touch('toc-test', 2, position(x, y), is_touch=True, type_id='touch')
                touch.profile = ['pos']
                EventLoop.post_dispatch_input('begin', touch)
                touch.move(position(x, y + 80))
                EventLoop.post_dispatch_input('update', touch)
                EventLoop.post_dispatch_input('end', touch)
                self.settle()
                show.assert_not_called()
                self.assertIsNone(view._popup)
                self.assertNotEqual(view.toc_rv.scroll_y, before)
                pipeline.assert_not_called()
                self.assertFalse(layout.is_running)

    def test_glossary_mutations_and_model_controls_keep_local_semantics(self):
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.switch_tab('models')
            self.assertEqual(layout.sm.current,'models')
            layout.gl_src_input.text='FixtureTerm';layout.gl_tr_input.text='Örnek'
            layout._on_add_glossary_term(None)
            glossary=layout.services.get_glossary(layout.services.get_config().glossary.path)
            self.assertTrue(any(row[0]=='FixtureTerm' for row in glossary.search('FixtureTerm')))
            layout._on_delete_glossary_term('FixtureTerm')
            self.assertFalse(any(row[0]=='FixtureTerm' for row in glossary.search('FixtureTerm')))
            layout._switch_sub_models_tab('models_view')
            self.assertEqual(layout.sm.current,'settings')
            before=list(layout.user_models)
            layout.is_running=True
            layout.new_model_input.text='fixture-new-model'
            layout._on_add_model(None)
            self.assertEqual(layout.user_models,before)
            layout.is_running=False

    def test_disclosure_close_and_stop_cancel_owned_scroll_animations(self):
        import main
        from kivy.animation import Animation
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.switch_tab('settings')
            panel=layout.settings_screen.advanced
            panel.expanded=True;self.settle()
            scroll=layout.log_scroll
            Animation(scroll_y=.5,duration=30).start(scroll)
            panel.expanded=False
            self.assertFalse(any(scroll.uid in animation._widgets for animation in Animation._instances))
            panel.expanded=True
            Animation(scroll_y=.2,duration=30).start(scroll)
            app=main.EMTTranslatorApp(services=layout.services);app.root=layout;app.on_stop()
            self.assertFalse(any(scroll.uid in animation._widgets for animation in Animation._instances))

    def test_settings_interval_selector_opens_real_picker_modal_and_saves(self):
        from src.ui.widgets import ModernButton, SelectorButton
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.switch_tab('settings')
            self.settle()
            btn = layout.settings_screen.btn_interval_cycle
            self.assertIsInstance(btn, SelectorButton)
            btn.dispatch('on_press')
            self.settle()
            popup = layout.settings_screen._popup
            self.assertIsNotNone(popup, 'SelectorButton with downward chevron must open a real selection modal')
            choice_btns = [w for w in popup.walk() if isinstance(w, ModernButton) and '12 Saatte 1' in w.text]
            self.assertTrue(choice_btns)
            choice_btns[0].dispatch('on_release')
            self.settle()
            self.assertIsNone(layout.settings_screen._popup)
            self.assertEqual(layout.check_interval_hours, 12)
            self.assertEqual(layout.services.load_user_settings().get('update_check_interval_hours'), 12)

    def test_settings_theme_and_reader_theme_pickers_update_live_and_persist(self):
        from src.ui import theme
        from src.ui.widgets import ModernButton, SelectorButton
        from tools.benchmark_ui import synthetic_layout
        self.addCleanup(lambda: theme.set_active_theme(theme.DEFAULT_THEME_ID))
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.switch_tab('settings')
            self.settle()
            btn_theme = layout.settings_screen.btn_theme_select
            btn_reader = layout.settings_screen.btn_reader_theme_select
            self.assertIsInstance(btn_theme, SelectorButton)
            self.assertIsInstance(btn_reader, SelectorButton)

            # Pick Rem theme via modal
            btn_theme.dispatch('on_press')
            self.settle()
            popup = layout.settings_screen._popup
            self.assertIsNotNone(popup)
            rem_btns = [w for w in popup.walk() if isinstance(w, ModernButton) and 'Rem' in w.text]
            self.assertTrue(rem_btns)
            rem_btns[0].dispatch('on_release')
            self.settle()
            self.assertEqual(theme.get_active_theme()['id'], 'rem')

            # Pick Beatrice Sepia for reader independently
            btn_reader.dispatch('on_press')
            self.settle()
            popup = layout.settings_screen._popup
            self.assertIsNotNone(popup)
            bea_btns = [w for w in popup.walk() if isinstance(w, ModernButton) and 'Beatrice' in w.text]
            self.assertTrue(bea_btns)
            bea_btns[0].dispatch('on_release')
            self.settle()
            layout._flush_pending_ui_prefs()
            saved = layout.services.load_user_settings()
            self.assertEqual(saved.get('ui_theme'), 'rem')
            self.assertEqual(saved.get('ui_reader_theme'), 'beatrice')
            self.assertEqual(theme.resolve_reader_theme(layout._active_theme_id, layout._reader_theme_pref)['id'], 'beatrice')

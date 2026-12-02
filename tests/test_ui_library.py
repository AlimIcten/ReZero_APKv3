"""Library identity, recycling and destructive-action acceptance; synthetic data."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from src.checkpoint import CheckpointSummary
from src.ui.library import library_entry, filter_entries


class LibraryPresentationTests(unittest.TestCase):
    def test_search_handles_turkish_japanese_exact_keys_sources_and_completion(self):
        entries = []
        for key, source, title, status in (('0', 'wct', 'Işık İ/ı 日本語', 'completed'),
                ('11.5', 'syosetu', 'Ara bölüm', 'interrupted'),
                ('75B', 'wct', 'Harfli bölüm', 'failed')):
            summary = CheckpointSummary(chapter_id='arc7_chapter'+key, chapter_key=key,
                arc_number=7, source_type=source, chapter_title=title, status=status)
            entries.append(library_entry(summary, None))
        for query, key in (('ışık', '0'), ('İŞIK 日本語', '0'), ('11.5 Syosetu', '11.5'), ('75b wct', '75B')):
            self.assertEqual([entry.data['chapter_key'] for entry in filter_entries(entries, query)], [key])
        self.assertEqual(len(filter_entries(entries, status='completed')), 1)
        self.assertEqual(len(filter_entries(entries, status='incomplete')), 2)
        self.assertEqual(filter_entries(entries, 'bulunmayan'), [])


@unittest.skipUnless(importlib.util.find_spec('kivy'), 'Kivy runtime required')
class LibraryScreenTests(unittest.TestCase):
    def test_benchmark_scrolls_library_rows_instead_of_search_text_input(self):
        from tools.benchmark_ui import synthetic_layout, library_scroller
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory), chapters=100) as layout:
            layout.switch_tab('library')
            self.settle()
            rv = layout.library_rv
            top = set(rv.view_adapter.views)
            search = layout.library_screen.search_input.ti
            original = search.scroll_y
            library_scroller(layout).scroll_y = 0
            self.settle()
            self.assertNotEqual(set(rv.view_adapter.views), top)
            self.assertEqual(search.scroll_y, original)
            self.assertEqual(rv.scroll_y, 0)

    def test_presentation_cache_reuses_only_matching_snapshot_and_callback(self):
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            manager, state = self.create(layout, '75B')
            with patch('src.ui.library.library_entry', wraps=library_entry) as build:
                layout.switch_tab('library')
                self.assertEqual(build.call_count, 1)
                previous = layout.library_rv.data[0]['record_token']
                build.reset_mock()
                layout.refresh_library_list()
                build.assert_not_called()
                state.chapter_title = 'Yeni başlık'
                manager.save(state)
                layout.refresh_library_list()
                build.assert_called_once()
                self.assertEqual(layout.library_rv.data[0]['head_text'], 'Yeni başlık')
                self.assertNotEqual(layout.library_rv.data[0]['record_token'], previous)
                with patch.object(layout, 'on_library_action') as callback:
                    layout.refresh_library_list()
                    self.assertIs(layout.library_rv.data[0]['action_callback'], callback)
                manager.delete(state.chapter_id)
                layout.refresh_library_list()
                self.assertEqual(layout.library_rv.data, [])
                self.assertEqual(layout._library_entries, {})

    def settle(self):
        from kivy.clock import Clock
        from kivy.lang import Builder
        for _ in range(8):
            Clock.tick()
            Builder.sync()

    def create(self, layout, key, source='wct', complete=False):
        manager = layout.services.checkpoint_manager()
        state = manager.create_state('arc7_chapter'+key, ['Source.'],
            chapter_title='İ/ı 日本語 [b] Başlık '+key, source_type=source)
        if complete:
            state.translated_paragraphs = ['Türkçe.']
            state.current_index = 1
            state.status = 'completed'
            state.text_status = state.title_status = state.epub_status = 'completed'
        manager.save(state)
        return manager, state

    def button(self, popup, text):
        from src.ui.widgets import ModernButton
        return next(widget for widget in popup.walk() if isinstance(widget, ModernButton) and widget.text == text)

    def test_library_builds_once_on_demand_and_keeps_preloaded_summaries(self):
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory), chapters=100) as layout:
            view = layout.library_screen
            self.assertFalse(view._built)
            self.assertEqual(view.children, [])
            layout.refresh_library_list()
            self.assertEqual(len(view._entries), 100)
            self.assertFalse(view._built)
            layout.switch_tab('library')
            self.settle()
            self.assertTrue(view._built)
            self.assertEqual(len(view.library_rv.data), 100)
            before = sum(1 for _ in view.walk())
            for _ in range(10):
                layout.switch_tab('translate')
                layout.switch_tab('library')
                self.settle()
            self.assertEqual(len(view.children), 1)
            self.assertEqual(sum(1 for _ in view.walk()), before)

    def test_refresh_and_local_filters_use_summaries_and_only_visible_rows(self):
        from tools.benchmark_ui import synthetic_layout
        from src.ui.widgets import LibraryRecycleRow
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory), chapters=1000) as layout:
            manager = layout.services.checkpoint_manager()
            with patch.object(manager, 'load', side_effect=AssertionError('full body load')), \
                    patch.object(manager, 'list_all', side_effect=AssertionError('full library load')):
                layout.switch_tab('library')
                self.settle()
                self.assertEqual(len(layout.library_rv.data), 1000)
                self.assertLessEqual(layout.library_screen.empty_label.height, 8)
                rows = [widget for widget in layout.library_screen.walk() if isinstance(widget, LibraryRecycleRow)]
                self.assertGreater(len(rows), 0)
                self.assertLess(len(rows), 12)
                with patch.object(manager, 'list_summaries', side_effect=AssertionError('filter queried storage')):
                    layout.library_screen.search_input.text = '75b'
                    self.settle()
                    self.assertEqual([row['chapter_key'] for row in layout.library_rv.data], ['75B'])
                    layout.library_screen.set_filter('completed')
                    self.settle()
                    self.assertEqual(layout.library_rv.data, [])
                    self.assertIn('Eşleşen', layout.library_screen.empty_label.text)
                    layout.library_screen.set_filter('all')
                    layout.library_screen.search_input.text = ''
                    self.settle()
                layout.library_rv.scroll_y = .4
                layout.switch_tab('translate')
                layout.switch_tab('library')
                self.settle()
                self.assertAlmostEqual(layout.library_rv.scroll_y, .4, places=3)

    def test_recycled_row_clears_old_source_readability_identity_and_callback(self):
        from src.ui.widgets import LibraryRecycleRow
        first, second = Mock(), Mock()
        row = LibraryRecycleRow()
        old = CheckpointSummary(chapter_id='arc7_chapter0', chapter_key='0', arc_number=7,
                                source_type='wct', status='completed', chapter_title='Eski')
        new = CheckpointSummary(chapter_id='arc7_chapter0~syosetu', chapter_key='0', arc_number=7,
                                source_type='syosetu', status='interrupted', chapter_title='Yeni')
        row.refresh_view_attrs(None, 0, library_entry(old, first).data)
        row._on_read(None)
        first.assert_called_once_with(old.chapter_id, 'read', old)
        row.refresh_view_attrs(None, 1, library_entry(new, second).data)
        row._on_read(None)
        row._on_select(None)
        second.assert_called_once_with(new.chapter_id, 'select', new)
        first.assert_called_once()
        self.assertEqual(row.source_type, 'syosetu')
        self.assertEqual(row.head_lbl.text, 'Yeni')
        self.assertTrue(row.btn_read.disabled)
        row.refresh_view_attrs(None, 2, {})
        row._on_select(None)
        row._on_menu(None)
        second.assert_called_once()
        self.assertEqual(row.chapter_id, '')
        self.assertIsNone(row.action_callback)
        self.assertIsNone(row.record_token)

    def test_row_uses_displayed_snapshot_when_index_changes_before_rebind(self):
        import json
        from src.ui.widgets import LibraryRecycleRow
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            manager, state = self.create(layout, '0', complete=True)
            layout.switch_tab('library')
            row = LibraryRecycleRow()
            row.refresh_view_attrs(None, 0, layout.library_rv.data[0])
            path = manager.checkpoint_dir/(state.chapter_id+'.json')
            data = json.loads(path.read_text())
            data['source_type'] = 'syosetu'
            path.write_text(json.dumps(data))
            layout.refresh_library_list()
            self.assertEqual(layout._library_summaries[state.chapter_id].source_type, 'syosetu')
            with patch.object(layout, '_open_completed_epub') as read:
                row._on_read(None)
                read.assert_not_called()
            self.settle()
            self.assertIn('kimliği değişmiş', layout.status_label.text)

    def test_select_loads_no_body_or_pipeline_and_read_loads_the_exact_source(self):
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            manager, wct = self.create(layout, '0', complete=True)
            _, syo = self.create(layout, '0', 'syosetu')
            layout.switch_tab('library')
            before = {p.name:p.read_bytes() for p in manager.checkpoint_dir.glob('arc*.json')}
            with patch.object(manager, 'load', wraps=manager.load) as load, \
                    patch.object(layout.services, 'create_pipeline') as pipeline, \
                    patch.object(layout, '_open_completed_epub') as read:
                layout.on_library_action(syo.chapter_id, 'select')
                load.assert_not_called()
                self.assertEqual(layout.selected_source, 'syosetu')
                self.assertEqual(layout.range_input.text, '0')
                self.assertFalse(layout.is_running)
                layout.on_library_action(wct.chapter_id, 'read')
                load.assert_called_once_with(wct.chapter_id)
                self.assertEqual(read.call_args.args[0].source_type, 'wct')
                pipeline.assert_not_called()
            self.assertEqual(before, {p.name:p.read_bytes() for p in manager.checkpoint_dir.glob('arc*.json')})

    def test_menu_confirmation_keeps_identity_after_filtering_and_cancel_preserves_files(self):
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            manager, wct = self.create(layout, '11.5', complete=True)
            _, syo = self.create(layout, '11.5', 'syosetu')
            layout.switch_tab('library')
            view = layout.library_screen
            layout.on_library_action(wct.chapter_id, 'menu')
            view.set_filter('incomplete')
            self.settle()
            self.button(view._popup, 'Kaydı Sil…').dispatch('on_press')
            text = ' '.join(getattr(widget, 'text', '') for widget in view._popup.walk())
            self.assertIn('WCT · Arc 7 · Bölüm 11.5', text)
            self.assertTrue((manager.checkpoint_dir/(wct.chapter_id+'.json')).exists())
            self.button(view._popup, 'Vazgeç').dispatch('on_press')
            self.assertTrue((manager.checkpoint_dir/(wct.chapter_id+'.json')).exists())
            layout.on_library_action(wct.chapter_id, 'delete')
            self.button(view._popup, 'Kaydı Sil').dispatch('on_press')
            self.assertFalse((manager.checkpoint_dir/(wct.chapter_id+'.json')).exists())
            self.assertIsNotNone(manager.load(syo.chapter_id))

    def test_changed_active_and_closed_records_cannot_be_deleted_by_old_confirmation(self):
        import main
        from tools.benchmark_ui import synthetic_layout
        for mode in ('changed', 'running', 'closed'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
                manager, state = self.create(layout, '75B')
                layout.switch_tab('library')
                layout.on_library_action(state.chapter_id, 'delete')
                confirm = self.button(layout.library_screen._popup, 'Kaydı Sil')
                if mode == 'changed':
                    live = manager.load(state.chapter_id)
                    live.chapter_title = 'Dış yazarın yeni başlığı'
                    manager.save(live)
                elif mode == 'running':
                    layout.is_running = True
                else:
                    app = main.EMTTranslatorApp(services=layout.services)
                    app.root = layout
                    app.on_stop()
                confirm.dispatch('on_press')
                self.assertTrue((manager.checkpoint_dir/(state.chapter_id+'.json')).exists())
                layout.is_running = False

    def test_missing_corrupt_and_reidentified_records_reject_stale_actions(self):
        import json
        from tools.benchmark_ui import synthetic_layout
        for mode in ('missing', 'corrupt', 'source'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
                manager, state = self.create(layout, '75B', complete=True)
                layout.switch_tab('library')
                path = manager.checkpoint_dir/(state.chapter_id+'.json')
                if mode == 'missing':
                    manager.delete(state.chapter_id)
                elif mode == 'corrupt':
                    path.write_text('{')
                else:
                    data = json.loads(path.read_text())
                    data['source_type'] = 'syosetu'
                    path.write_text(json.dumps(data))
                with patch.object(layout, '_open_completed_epub') as read:
                    layout.on_library_action(state.chapter_id, 'read')
                    read.assert_not_called()
                self.settle()
                self.assertIn('Hata:', layout.status_label.text)
                if mode == 'corrupt': self.assertEqual(path.read_text(), '{')

    def test_read_error_and_refresh_failure_clear_stale_rows_without_reporting_success(self):
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            manager, state = self.create(layout, '75B', complete=True)
            layout.switch_tab('library')
            with patch.object(manager, 'load', side_effect=OSError('fixture denied')):
                layout.on_library_action(state.chapter_id, 'read')
            self.settle()
            self.assertIn('tamamlanamadı', layout.status_label.text)
            with patch.object(manager, 'list_summaries', side_effect=OSError('fixture denied')):
                layout.refresh_library_list()
            self.assertEqual(layout.library_rv.data, [])
            self.assertEqual(layout._library_summaries, {})
            self.assertEqual(layout._library_entries, {})
            self.assertIn('yüklenemedi', layout.lib_summary_label.text)

    def test_closed_menu_releases_scroll_animation_and_dialog_without_waiting(self):
        import gc
        import weakref
        from kivy.animation import Animation
        from kivy.uix.scrollview import ScrollView
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            _, state = self.create(layout, '75B')
            layout.switch_tab('library')
            layout.on_library_action(state.chapter_id, 'menu')
            popup = layout.library_screen._popup
            scroll = next(widget for widget in popup.walk() if isinstance(widget, ScrollView))
            reference = weakref.ref(popup)
            Animation(scroll_y=.5, duration=30).start(scroll)
            layout.library_screen.dismiss_actions()
            del popup, scroll
            for _ in range(4):
                gc.collect()
                self.settle()
            self.assertIsNone(reference())

    def test_tools_cancel_resets_all_delete_confirmation_and_shutdown_drops_popup(self):
        import main
        from tools.benchmark_ui import synthetic_layout
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            manager, state = self.create(layout, '0')
            layout.switch_tab('library')
            view = layout.library_screen
            view.show_tools()
            layout.btn_lib_clear_all.dispatch('on_press')
            self.assertGreater(layout._confirm_all_reset_until, 0)
            self.assertIn('Emin misiniz', layout.btn_lib_clear_all.text)
            with patch.object(manager, 'list_summaries', side_effect=AssertionError('cancel queried storage')):
                self.button(view._popup, 'Kapat').dispatch('on_press')
            self.assertEqual(layout._confirm_all_reset_until, 0)
            self.assertEqual(layout.btn_lib_clear_all.text, 'Tümünü Sil')
            self.assertTrue((manager.checkpoint_dir/(state.chapter_id+'.json')).exists())
            view.show_tools()
            layout.btn_lib_clear_all.dispatch('on_press')
            with patch.object(layout, 'refresh_library_list') as refresh:
                app = main.EMTTranslatorApp(services=layout.services)
                app.root = layout
                app.on_stop()
                self.assertIsNone(view._popup)
                refresh.assert_not_called()

    def test_cards_and_menu_buttons_fit_large_font_and_narrow_layout(self):
        from kivy.metrics import dp
        from src.ui.widgets import LibraryRecycleRow
        from tools.benchmark_ui import synthetic_layout
        for width, height, scale in ((360,800,1),(412,915,1),(360,640,1.5)):
            with self.subTest(width=width,height=height), tempfile.TemporaryDirectory() as directory, \
                    synthetic_layout(Path(directory),width=width,height=height,fontscale=scale) as layout:
                _, state = self.create(layout, '75B', complete=True)
                layout.switch_tab('library')
                self.settle()
                rows = [widget for widget in layout.library_screen.walk() if isinstance(widget, LibraryRecycleRow)]
                self.assertTrue(rows)
                for row in rows:
                    for button in (row.btn_read,row.btn_action,row.btn_menu):
                        self.assertGreaterEqual(button.width, dp(48))
                        self.assertGreaterEqual(button.height, dp(48))
                    for label in (row.head_lbl,row.identity_lbl,row.sub_lbl):
                        self.assertFalse(label.markup)
                        label.texture_update()
                        self.assertLessEqual(label.texture_size[1],label.height+1,label.text)
                layout.on_library_action(state.chapter_id,'menu')
                self.settle()
                popup = layout.library_screen._popup
                self.assertIsNotNone(popup)
                for name in ('Oku','Çeviri İçin Seç','Kaydı Sil…','Kapat'):
                    self.assertGreaterEqual(self.button(popup,name).height,dp(48))
                layout.switch_tab('translate')
                self.assertIsNone(layout.library_screen._popup)

    def test_omnibus_tab_lists_filters_opens_shares_and_deletes_omnibus_epubs(self):
        from src.checkpoint import TranslationState
        from src.epub_builder import build_arc_omnibus_epub
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            cfg = layout.services.get_config()
            st = TranslationState(
                arc_number=10,
                chapter_id='arc10_chapter1',
                chapter_key='1',
                source_type='wct',
                arc_title='Arc 10: Aslan Kralın Ülkesi',
                translated_chapter_title='Bölüm 1: İlk Adım',
                total_paragraphs=1,
                current_index=1,
                original_paragraphs=['p1'],
                translated_paragraphs=['Birinci bölüm metni.'],
                status='completed',
                title_status='completed',
                text_status='completed',
            )
            out_path = Path(build_arc_omnibus_epub([st], output_dir=cfg.output.epub_dir, arc_number=10, source_type='wct'))
            self.assertTrue(out_path.is_file())

            layout.switch_tab('library')
            self.settle()
            view = layout.library_screen
            self.assertIn('omnibus', view.filter_buttons)
            self.assertIn('Omnibus (1)', view.filter_buttons['omnibus'].text)

            view.set_filter('omnibus')
            self.settle()
            self.assertEqual(len(layout.library_rv.data), 1)
            row_data = layout.library_rv.data[0]
            self.assertEqual(row_data['entry_kind'], 'omnibus')
            self.assertIn('Arc 10', row_data['identity_text'])
            self.assertTrue(row_data['can_read'])

            # Search filters omnibus list locally
            view.search_input.text = 'aslan'
            self.settle()
            self.assertEqual(len(layout.library_rv.data), 1)
            view.search_input.text = 'olmayan_kitap'
            self.settle()
            self.assertEqual(layout.library_rv.data, [])
            view.search_input.text = ''
            self.settle()

            # Primary read button opens the omnibus EPUB directly
            bg = layout.services.get_background_manager()
            with patch.object(bg, 'open_epub_file', return_value=(True, 'Açıldı')) as open_spy, \
                    patch.object(bg, 'share_file', return_value=(True, 'Paylaşıldı')) as share_spy:
                layout.on_library_action(row_data['chapter_id'], 'read', row_data['record_token'])
                open_spy.assert_called_once()
                self.assertEqual(Path(open_spy.call_args.args[0]), out_path)

                layout.on_library_action(row_data['chapter_id'], 'menu', row_data['record_token'])
                self.settle()
                self.button(view._popup, 'EPUB Paylaş').dispatch('on_press')
                share_spy.assert_called_once()
                self.assertEqual(Path(share_spy.call_args.args[0]), out_path)

            # Deleting omnibus deletes only the .epub file and updates list
            layout.on_library_action(row_data['chapter_id'], 'menu', row_data['record_token'])
            self.settle()
            self.button(view._popup, 'Omnibus Dosyasını Sil…').dispatch('on_press')
            self.settle()
            self.button(view._popup, 'Dosyayı Sil').dispatch('on_press')
            self.settle()
            self.assertFalse(out_path.exists())
            self.assertEqual(layout.library_rv.data, [])
            self.assertIn('Omnibus (0)', view.filter_buttons['omnibus'].text)

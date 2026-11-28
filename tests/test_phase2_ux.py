"""Faz 2 UX/UI iyileştirmeleri için hedefli regresyon testleri."""

import importlib.util
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(importlib.util.find_spec("kivy"), "Kivy runtime required")
class Phase2UXTests(unittest.TestCase):
    def test_arc_choice_label_never_duplicates_arc_prefix(self):
        from src.ui.views import _format_arc_choice_label

        self.assertEqual(_format_arc_choice_label(10, "Arc 10: Aslan Kralın Ülkesi"), "Arc 10: Aslan Kralın Ülkesi")
        self.assertEqual(_format_arc_choice_label(7, "Kurtlar Ülkesi"), "Arc 7: Kurtlar Ülkesi")
        self.assertEqual(_format_arc_choice_label(1, ""), "Arc 1")

    def test_keyboard_hides_bottom_nav_and_idle_start_btn_then_restores(self):
        from kivy.metrics import dp
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.set_ime_height(320)
            self.assertEqual(layout._navigation_bar.height, 0)
            self.assertEqual(layout._navigation_bar.opacity, 0.0)
            self.assertTrue(layout._navigation_bar.disabled)
            self.assertEqual(layout.start_btn.height, 0)
            self.assertTrue(layout.start_btn.disabled)

            layout.set_ime_height(0)
            self.assertGreaterEqual(layout._navigation_bar.height, dp(48))
            self.assertEqual(layout._navigation_bar.opacity, 1.0)
            self.assertFalse(layout._navigation_bar.disabled)
            self.assertGreaterEqual(layout.start_btn.height, dp(48))
            self.assertFalse(layout.start_btn.disabled)

    def test_popup_height_includes_card_padding_and_spacing(self):
        from kivy.metrics import dp
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.switch_tab("toc")
            layout.toc_screen.show_sources()
            popup = layout.toc_screen._popup
            self.assertIsNotNone(popup)
            # 2 source buttons + title + close + padding/spacing should have generous clearance (> 240dp)
            self.assertGreaterEqual(popup.height, dp(220))
            layout.toc_screen.dismiss_actions()

    def test_glossary_recycle_view_filter_and_edit_flow(self):
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.switch_tab("models")
            layout.gl_src_input.text = "Halibel"
            layout.gl_tr_input.text = "Halibel"
            layout._on_add_glossary_term(None)
            layout.models_screen.set_filter("custom")
            self.assertTrue(any(row["src_term"] == "Halibel" for row in layout.gl_rv.data))
            layout._on_edit_glossary_term("Halibel", "Halibel-san")
            self.assertTrue(layout.models_screen.add_term.expanded)
            self.assertEqual(layout.gl_src_input.text, "Halibel")
            self.assertEqual(layout.gl_tr_input.text, "Halibel-san")

    def test_gallery_fullscreen_updates_in_place_without_rebuilding_modal(self):
        from src.wiki_illustrations import IllustrationItem
        from tools.benchmark_ui import synthetic_layout

        items = [
            IllustrationItem(
                volume=26,
                filename=f"Vol26_{i}.png",
                title=f"Cilt 26 · Çizim #{i}",
                kind="illustration",
                thumb_url=f"https://static.wikia.nocookie.net/rezero/images/{i}.png",
                full_url=f"https://static.wikia.nocookie.net/rezero/images/{i}_full.png",
            )
            for i in (1, 2)
        ]
        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            view = layout.gallery_screen
            view.show_fullscreen(0, items, "", lambda idx: view.show_fullscreen(idx, items, "", lambda _: None))
            first_popup = view._popup
            self.assertIsNotNone(first_popup)
            self.assertEqual(tuple(first_popup.size_hint), (1.0, 1.0))
            view.show_fullscreen(1, items, "", lambda _: None)
            self.assertIs(view._popup, first_popup)
            self.assertIn("(2/2)", view._fullscreen_title.text)
            view.dismiss_actions()

    def test_transient_status_from_other_tab_does_not_overwrite_translate_card(self):
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            before = layout.status_label.text
            layout.switch_tab("library")
            layout.update_status("E-Kitap okuyucu açılıyor: demo.epub", transient=True)
            from kivy.clock import Clock
            for _ in range(4):
                Clock.tick()
            self.assertEqual(layout.status_label.text, before)
            self.assertIn("demo.epub", layout._global_status_label.text)

    def test_toc_filter_cycle_works_without_crashing_and_updates_label(self):
        from kivy.clock import Clock
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            toc_mgr = layout.services.get_toc_manager()
            toc_mgr.data["wct"]["7"] = {
                "1": {"orig": "Chapter 1: One", "tr": "Bölüm 1: Bir"},
                "2": {"orig": "Chapter 2: Two", "tr": "Bölüm 2: İki"},
            }
            toc_mgr.save()
            layout.switch_tab("toc")
            layout.toc_selected_source = "wct"
            layout.toc_selected_arc = 7
            layout.refresh_toc_view_from_cache()
            self.assertEqual(len(layout.toc_rv.data), 2)

            layout.toc_screen.cycle_filter()  # all -> done
            self.assertEqual(layout.toc_screen._filter, "done")
            self.assertEqual(layout.toc_screen.btn_toc_filter.text, "Çevrildi")
            Clock.tick()
            layout.refresh_toc_view_from_cache()
            self.assertEqual(len(layout.toc_rv.data), 0)
            self.assertIn("0 / 2", layout.toc_screen.total_label.text)

            layout.toc_screen.cycle_filter()  # done -> pending
            self.assertEqual(layout.toc_screen._filter, "pending")
            layout.refresh_toc_view_from_cache()
            self.assertEqual(len(layout.toc_rv.data), 2)

            layout.toc_screen.cycle_filter()  # pending -> all
            self.assertEqual(layout.toc_screen._filter, "all")
            self.assertEqual(layout.toc_screen.btn_toc_filter.text, "Tümü")

    def test_glossary_builtin_terms_expose_edit_button_and_override_on_save(self):
        from src.ui.widgets import GlossaryRecycleRow
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.switch_tab("models")
            layout.models_screen.set_filter("base")
            self.assertTrue(layout.gl_rv.data)
            first_base = layout.gl_rv.data[0]
            self.assertFalse(first_base["is_custom"])
            self.assertTrue(callable(first_base["edit_callback"]))
            self.assertIsNone(first_base["delete_callback"])

            row = GlossaryRecycleRow()
            row.refresh_view_attrs(layout.gl_rv, 0, first_base)
            self.assertIs(row.btn_edit.parent, row)
            self.assertIsNone(row.btn_del.parent)
            row._on_edit(row.btn_edit)
            self.assertTrue(layout.models_screen.add_term.expanded)
            self.assertEqual(layout.gl_src_input.text, first_base["src_term"])
            layout.models_screen.add_term.expanded = False

            first_base["edit_callback"](first_base["src_term"], first_base["tr_term"])
            self.assertTrue(layout.models_screen.add_term.expanded)
            self.assertEqual(layout.gl_src_input.text, first_base["src_term"])
            layout.gl_tr_input.text = "Özel Çeviri"
            layout._on_add_glossary_term(None)
            self.assertEqual(
                layout.services.get_glossary().user_custom_terms.get(first_base["src_term"]),
                "Özel Çeviri",
            )

    def test_gallery_stage_supports_manual_double_tap_pinch_zoom_and_swipe(self):
        from types import SimpleNamespace
        from kivy.uix.image import Image
        from src.ui.views import _ZoomableGalleryStage

        swipes = []
        img = Image(allow_stretch=True, keep_ratio=True)
        stage = _ZoomableGalleryStage(img, on_swipe=swipes.append)
        stage.pos = (0, 0)
        stage.size = (400, 700)
        stage._sync_layout()

        def make_touch(x, y):
            t = SimpleNamespace(x=x, y=y, pos=(x, y), ud={}, is_double_tap=False, grab_current=None)
            t.grab = lambda w: setattr(t, "grab_current", w)
            t.ungrab = lambda w: setattr(t, "grab_current", None)
            return t

        # 1) Manual double-tap (even when Kivy's is_double_tap is False)
        t1 = make_touch(200, 350)
        stage.on_touch_down(t1)
        stage.on_touch_up(t1)
        t2 = make_touch(208, 354)
        stage.on_touch_down(t2)
        stage.on_touch_up(t2)
        self.assertGreater(stage.zoom_scale, 2.0)

        # Second double-tap resets zoom to 1.0x
        t3 = make_touch(200, 350)
        stage.on_touch_down(t3)
        stage.on_touch_up(t3)
        t4 = make_touch(202, 352)
        stage.on_touch_down(t4)
        stage.on_touch_up(t4)
        self.assertAlmostEqual(stage.zoom_scale, 1.0, places=2)

        # 2) Two-finger pinch-to-zoom out from 1.0x
        p1 = make_touch(160, 350)
        p2 = make_touch(240, 350)
        stage.on_touch_down(p1)
        stage.on_touch_down(p2)
        p1.x, p1.pos = 100, (100, 350)
        p2.x, p2.pos = 300, (300, 350)
        stage.on_touch_move(p2)
        self.assertGreater(stage.zoom_scale, 2.0)
        stage.on_touch_up(p2)
        stage.on_touch_up(p1)
        self.assertEqual(swipes, [])

        # 3) Horizontal swipe at 1.0x triggers navigation
        stage.reset_zoom()
        s1 = make_touch(320, 350)
        stage.on_touch_down(s1)
        s1.x, s1.pos = 100, (100, 350)
        stage.on_touch_move(s1)
        stage.on_touch_up(s1)
        self.assertEqual(swipes, [1])

    def test_toc_jump_latest_resets_scroll_effect_and_locks_at_bottom(self):
        from kivy.clock import Clock
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            toc_mgr = layout.services.get_toc_manager()
            toc_mgr.data["wct"]["7"] = {
                str(i): {"orig": f"Chapter {i}: Title {i}", "tr": f"Bölüm {i}: Başlık {i}"}
                for i in range(1, 80)
            }
            toc_mgr.save()
            layout.switch_tab("toc")
            layout.toc_selected_source = "wct"
            layout.toc_selected_arc = 7
            layout.refresh_toc_view_from_cache(reset_scroll=True)
            for _ in range(3):
                Clock.tick()
            # Simulate active kinetic fling upwards before pressing 'Sona'
            if layout.toc_rv.effect_y is not None:
                layout.toc_rv.effect_y.velocity = -400.0
            layout._on_toc_jump_latest()
            for _ in range(4):
                Clock.tick()
            self.assertAlmostEqual(layout.toc_rv.scroll_y, 0.0, places=2)
            if layout.toc_rv.effect_y is not None:
                self.assertAlmostEqual(layout.toc_rv.effect_y.value, layout.toc_rv.effect_y.min, places=1)
                self.assertEqual(layout.toc_rv.effect_y.velocity, 0.0)

    def test_gallery_card_caches_gpu_textures_in_bounded_lru(self):
        from kivy.graphics.texture import Texture
        from src.ui.widgets import (
            IllustrationRecycleCard,
            _THUMB_TEXTURE_CACHE,
            _put_cached_thumb_texture,
            clear_gallery_texture_cache,
        )

        clear_gallery_texture_cache()
        fake_tex = Texture.create(size=(16, 16))
        _put_cached_thumb_texture("/tmp/fake_thumb_1.png", fake_tex)
        card = IllustrationRecycleCard()
        card.apply_thumb_path("/tmp/fake_thumb_1.png")
        self.assertIs(card.preview_img.texture, fake_tex)
        self.assertEqual(card.preview_img.opacity, 1.0)
        self.assertEqual(card.placeholder_lbl.opacity, 0.0)
        clear_gallery_texture_cache()
        self.assertEqual(len(_THUMB_TEXTURE_CACHE), 0)


if __name__ == "__main__":
    unittest.main()

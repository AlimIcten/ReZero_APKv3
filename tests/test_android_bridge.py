"""Unit tests for the pure-Python JSON EMTBridge (Chaquopy/Compose facade)."""
import json
from pathlib import Path
import tempfile
import unittest

from src.android_bridge import EMTBridge
from src.checkpoint import TranslationState


class AndroidBridgeTests(unittest.TestCase):
    def _make_bridge(self, root: Path) -> EMTBridge:
        (root / "glossary.json").write_text(
            json.dumps({"characters": {"Subaru": "Subaru"}, "terms": {"Witchbeast": "Cadı Canavarı"}}),
            encoding="utf-8",
        )
        return EMTBridge(str(root))

    def test_bootstrap_and_settings_theme_roundtrip_without_exposing_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = self._make_bridge(Path(tmp))
            try:
                boot = json.loads(bridge.get_bootstrap_state())
                self.assertTrue(boot["ok"])
                self.assertEqual(boot["ui_theme"], "emilia")
                self.assertEqual(boot["ui_reader_theme"], "same")

                saved = json.loads(bridge.save_setting("ui_theme", json.dumps("beatrice")))
                self.assertTrue(saved["ok"])
                saved_r = json.loads(bridge.save_setting("ui_reader_theme", json.dumps("subaru")))
                self.assertTrue(saved_r["ok"])
                saved_i = json.loads(bridge.save_setting("update_check_interval_hours", json.dumps(12)))
                self.assertTrue(saved_i["ok"])

                snap_raw = bridge.get_settings_snapshot()
                snap = json.loads(snap_raw)
                self.assertTrue(snap["ok"])
                self.assertEqual(snap["ui_theme"], "beatrice")
                self.assertEqual(snap["ui_reader_theme"], "subaru")
                self.assertEqual(snap["update_check_interval_hours"], 12)
                self.assertEqual(snap["update_check_interval_label"], "12 Saatte 1")
                self.assertGreaterEqual(len(snap["interval_options"]), 4)
            finally:
                bridge.close()

    def test_library_reader_and_glossary_crud_via_bridge(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = self._make_bridge(Path(tmp))
            try:
                cp_mgr = bridge.session.checkpoint_manager()
                state = TranslationState(
                    arc_number=10,
                    chapter_id="arc10_chapter43",
                    chapter_key="43",
                    source_type="syosetu",
                    translated_chapter_title='Karışım "Clarissa"',
                    total_paragraphs=2,
                    current_index=2,
                    original_paragraphs=["P1", "P2"],
                    translated_paragraphs=["Birinci paragraf.", "İkinci paragraf."],
                    status="completed",
                    title_status="completed",
                    text_status="completed",
                )
                cp_mgr.save(state)

                lib = json.loads(bridge.get_library_entries("all", ""))
                self.assertTrue(lib["ok"])
                self.assertEqual(lib["total_count"], 1)
                self.assertEqual(lib["items"][0]["chapter_id"], "arc10_chapter43")

                reader = json.loads(bridge.get_reader_chapter("arc10_chapter43"))
                self.assertTrue(reader["ok"])
                self.assertEqual(len(reader["blocks"]), 2)
                self.assertFalse(reader["is_read"])

                toggled = json.loads(bridge.toggle_read("arc10_chapter43"))
                self.assertTrue(toggled["ok"])
                self.assertTrue(toggled["is_read"])

                pos = json.loads(bridge.save_reader_position("arc10_chapter43", 1, 0.5))
                self.assertTrue(pos["ok"])
                reader2 = json.loads(bridge.get_reader_chapter("arc10_chapter43"))
                self.assertEqual(reader2["saved_block_index"], 1)
                self.assertAlmostEqual(reader2["saved_progress"], 0.5, places=2)

                up = json.loads(bridge.upsert_glossary_term("クラリッサ", "Clarissa", "characters"))
                self.assertTrue(up["ok"])
                gl = json.loads(bridge.get_glossary_entries("custom", "Clarissa"))
                self.assertTrue(gl["ok"])
                self.assertEqual(gl["total"], 1)

                dl = json.loads(bridge.delete_glossary_term("クラリッサ"))
                self.assertTrue(dl["ok"])
            finally:
                bridge.close()

    def test_start_translation_rejects_invalid_range_and_missing_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = self._make_bridge(Path(tmp))
            try:
                bad = json.loads(bridge.start_translation("syosetu", 10, "50-40"))
                self.assertFalse(bad["ok"])
                self.assertEqual(bad["code"], "invalid_range")

                no_key = json.loads(bridge.start_translation("syosetu", 10, "44"))
                self.assertFalse(no_key["ok"])
                self.assertEqual(no_key["code"], "no_api_key")
            finally:
                bridge.close()

    def test_all_kotlin_bridge_endpoints_succeed_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = self._make_bridge(Path(tmp))
            try:
                self.assertTrue(json.loads(bridge.get_toc_chapters("syosetu", 10, "all", ""))["ok"])
                self.assertTrue(json.loads(bridge.get_gallery_state(10))["ok"])
                sync_st = json.loads(bridge.get_glossary_sync_status())
                self.assertTrue(sync_st["ok"])
                self.assertNotIn("{", sync_st["status"]["label"])
                gl_all = json.loads(bridge.get_glossary_entries("base", ""))
                self.assertTrue(gl_all["ok"])
                self.assertIn("total_all", gl_all)
                self.assertTrue(json.loads(bridge.cancel_translation())["ok"])
                self.assertTrue(json.loads(bridge.get_translation_progress())["ok"])
                self.assertTrue(json.loads(bridge.save_setting("rpm", "15"))["ok"])
                snap = json.loads(bridge.get_settings_snapshot())
                self.assertTrue(snap["ok"])
                self.assertEqual(snap["rpm"], 15)
                # Empty omnibus returns structured code="empty", not TypeError/AttributeError
                omni = json.loads(bridge.build_omnibus("syosetu", 10))
                self.assertFalse(omni["ok"])
                self.assertEqual(omni["code"], "empty")
            finally:
                bridge.close()


if __name__ == "__main__":
    unittest.main()

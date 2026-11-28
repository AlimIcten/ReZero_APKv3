"""Faz 3 performans, çeviri kalitesi, EPUB 3 ve eşzamanlılık iyileştirme testleri."""

import os
import tempfile
import threading
import time
import unittest
import zipfile
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.character_voices import build_character_voice_context
from src.epub_builder import EPUBBuilder
from src.glossary import Glossary
from src.illustration_cache import IllustrationCache
from src.logger import EMTLogger


class Phase3CharacterVoiceTests(unittest.TestCase):
    def test_emilia_katakana_trigger_ignores_common_loanwords(self):
        ctx = build_character_voice_context("これはリアルでシリアスなエリアのバリアだ。")
        self.assertNotIn("Emilia", ctx)

    def test_emilia_standalone_katakana_and_aldebaran_al_match(self):
        ctx_jp = build_character_voice_context("「リア、こっちだよ」とパックが呼んだ。")
        self.assertIn("Emilia", ctx_jp)
        ctx_en = build_character_voice_context("Al shrugged and looked down the street.")
        self.assertIn("Aldebaran", ctx_en)

    def test_frequency_ordering_prioritizes_active_scene_characters(self):
        text = (
            "Subaru Emilia Beatrice Roswaal Rem Ram Garfiel Otto Vincent "
            + " ".join(["Todd"] * 6)
            + " "
            + " ".join(["Cecilus"] * 5)
        )
        ctx = build_character_voice_context(text, max_characters=4)
        self.assertIn("Todd", ctx)
        self.assertIn("Cecilus", ctx)


class Phase3EPUB3Tests(unittest.TestCase):
    def test_epub3_structure_scene_break_and_cover(self):
        with tempfile.TemporaryDirectory() as tmp:
            cover = Path(tmp) / "cover.png"
            cover.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
            out = Path(tmp) / "book.epub"
            builder = EPUBBuilder()
            builder.set_metadata("Arc 7 Omnibus", author="EMT")
            self.assertTrue(builder.set_cover(str(cover)))
            builder.add_chapter("Bölüm 1", ["Birinci paragraf.", "* * *", "İkinci paragraf."])
            builder.add_chapter("Bölüm 2", ["Üçüncü paragraf."])
            builder.build(str(out))

            with zipfile.ZipFile(out, "r") as zf:
                names = zf.namelist()
                self.assertIn("OEBPS/nav.xhtml", names)
                self.assertIn("OEBPS/toc.ncx", names)
                self.assertIn("OEBPS/cover.png", names)
                self.assertIn("OEBPS/cover.xhtml", names)
                opf = zf.read("OEBPS/content.opf").decode("utf-8")
                self.assertIn('version="3.0"', opf)
                self.assertIn('properties="nav"', opf)
                self.assertIn('properties="cover-image"', opf)
                self.assertIn("dcterms:modified", opf)
                ch1 = zf.read("OEBPS/chapter_1.xhtml").decode("utf-8")
                self.assertIn('<p class="scene-break">* * *</p>', ch1)
                css = zf.read("OEBPS/style.css").decode("utf-8")
                self.assertNotIn("#f7f7f9", css)
                self.assertIn("p.scene-break", css)


class Phase3CacheGlossaryLoggerTests(unittest.TestCase):
    def test_illustration_cache_deduplicates_concurrent_fetches_and_respects_touch_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = 0
            gate = threading.Event()
            lock = threading.Lock()

            def slow_fetch(url):
                nonlocal calls
                with lock:
                    calls += 1
                gate.wait(timeout=2.0)
                return b"\x89PNG\r\n\x1a\n" + b"\x01" * 64

            cache = IllustrationCache(Path(tmp), http_get_bytes=slow_fetch)
            results = []
            threads = [
                threading.Thread(
                    target=lambda: results.append(
                        cache.fetch_to_cache("https://static.wikia.nocookie.net/rezero/images/d.png")
                    )
                )
                for _ in range(3)
            ]
            for t in threads:
                t.start()
            time.sleep(0.05)
            gate.set()
            for t in threads:
                t.join(timeout=3.0)

            self.assertEqual(calls, 1)
            self.assertEqual(len(results), 3)
            self.assertTrue(all(p is not None and p.is_file() for p in results))

            p = results[0]
            old_ts = time.time() - 3600
            os.utime(p, (old_ts, old_ts))
            cache.get_cached_path("https://static.wikia.nocookie.net/rezero/images/d.png", touch=False)
            self.assertAlmostEqual(p.stat().st_mtime, old_ts, delta=2.0)

    def test_glossary_initial_load_overrides_base_case_insensitively(self):
        with tempfile.TemporaryDirectory() as tmp:
            g_file = Path(tmp) / "g.json"
            g_file.write_text('{"characters": {"Subaru": "Subaru"}}', encoding="utf-8")
            u_file = Path(tmp) / "user_glossary.json"
            u_file.write_text('{"subaru": "Natsuki Subaru"}', encoding="utf-8")
            gl = Glossary(glossary_path=str(g_file), user_dir=Path(tmp))
            self.assertEqual(gl._jp_to_tr.get("subaru"), ("Natsuki Subaru", "user"))
            self.assertNotIn("Subaru", gl._jp_to_tr)

    def test_logger_uses_rotating_handler_and_prunes_old_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_log = Path(tmp) / "emt_2020-01-01.log"
            old_log.write_text("eski\n", encoding="utf-8")
            old_ts = time.time() - 20 * 86400
            os.utime(old_log, (old_ts, old_ts))
            emt = EMTLogger(name="test_phase3_rot", log_dir=Path(tmp), isolated=True)
            try:
                self.assertFalse(old_log.exists())
                rot_handlers = [h for h in emt.logger.handlers if isinstance(h, RotatingFileHandler)]
                self.assertEqual(len(rot_handlers), 2)
            finally:
                emt.close()


if __name__ == "__main__":
    unittest.main()

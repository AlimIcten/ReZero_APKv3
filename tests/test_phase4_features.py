"""Faz 4 yeni ürün özellikleri için testler: Arc Omnibus EPUB, Okundu, Dahili Okuyucu, Sözlük Yedek, Kota Özeti."""

import importlib.util
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.checkpoint import TranslationState
from src.epub_builder import build_arc_omnibus_epub
from src.glossary import Glossary
from src.read_status import ReadStatusStore
from src.ui.library import library_entry


class Phase4CoreFeaturesTests(unittest.TestCase):
    def test_build_arc_omnibus_epub_sorts_chapters_and_embeds_cover(self):
        with tempfile.TemporaryDirectory() as tmp:
            cover = Path(tmp) / "cover.jpg"
            cover.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32)
            s2 = TranslationState(
                arc_number=10,
                chapter_id="arc10_chapter2",
                chapter_key="2",
                source_type="syosetu",
                arc_title="Arc 10: Aslan Kralın Ülkesi",
                translated_chapter_title="Bölüm 2: İkinci Adım",
                total_paragraphs=1,
                current_index=1,
                original_paragraphs=["p2"],
                translated_paragraphs=["İkinci bölüm metni."],
                status="completed",
                title_status="completed",
                text_status="completed",
            )
            s1 = TranslationState(
                arc_number=10,
                chapter_id="arc10_chapter1",
                chapter_key="1",
                source_type="syosetu",
                arc_title="Arc 10: Aslan Kralın Ülkesi",
                translated_chapter_title="Bölüm 1: İlk Adım",
                total_paragraphs=1,
                current_index=1,
                original_paragraphs=["p1"],
                translated_paragraphs=["Birinci bölüm metni."],
                status="completed",
                title_status="completed",
                text_status="completed",
            )
            out = build_arc_omnibus_epub(
                [s2, s1],
                output_dir=tmp,
                arc_number=10,
                source_type="syosetu",
                cover_path=str(cover),
            )
            self.assertTrue(Path(out).is_file())
            with zipfile.ZipFile(out, "r") as zf:
                nav = zf.read("OEBPS/nav.xhtml").decode("utf-8")
                self.assertLess(nav.index("İlk Adım"), nav.index("İkinci Adım"))
                self.assertIn("OEBPS/cover.jpg", zf.namelist())

    def test_read_status_store_and_library_badge(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ReadStatusStore(Path(tmp))
            self.assertFalse(store.is_read("arc10_chapter1"))
            self.assertTrue(store.toggle_read("arc10_chapter1"))
            self.assertTrue(store.is_read("arc10_chapter1"))
            self.assertFalse(store.toggle_read("arc10_chapter1"))
            store.set_read("arc10_chapter1", True)
            self.assertEqual(store.get_read_ids(), {"arc10_chapter1"})

            st = TranslationState(
                arc_number=10,
                chapter_id="arc10_chapter1",
                chapter_key="1",
                source_type="syosetu",
                translated_chapter_title="Bölüm 1",
                total_paragraphs=1,
                current_index=1,
                status="completed",
                title_status="completed",
                text_status="completed",
            )
            entry = library_entry(st, lambda *a: None, is_read=True)
            self.assertIn("OKUNDU", entry.data["badge_text"])
            self.assertTrue(entry.data["is_read"])

    def test_glossary_export_and_import_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "g.json"
            base.write_text('{"characters": {"Subaru": "Subaru"}}', encoding="utf-8")
            dir_a = Path(tmp) / "a"
            dir_b = Path(tmp) / "b"
            backup = Path(tmp) / "backup.json"
            gl_a = Glossary(str(base), user_dir=dir_a)
            gl_a.add_user_term("Halibel", "Halibel")
            gl_a.add_user_term("Chaosflame", "Kaosalevi")
            exported = gl_a.export_user_terms_json(backup)
            self.assertEqual(exported, 2)

            gl_b = Glossary(str(base), user_dir=dir_b)
            imported = gl_b.import_user_terms_json(backup)
            self.assertEqual(imported, 2)
            self.assertEqual(gl_b.user_custom_terms.get("Chaosflame"), "Kaosalevi")

    def test_open_epub_file_starts_direct_action_view_without_create_chooser(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        from src.android_notify import AndroidBackgroundManager

        with tempfile.TemporaryDirectory() as tmp:
            epub = Path(tmp) / "ReZero_Arc10_Chap48.epub"
            epub.write_bytes(b"PK\x03\x04demo")

            started_intents = []
            chooser_called = []

            class FakeIntent:
                ACTION_VIEW = "android.intent.action.VIEW"

                def __init__(self, action):
                    self.action = action
                    self.data = None
                    self.mime = None
                    self.flags = 0

                def setDataAndType(self, uri, mime):
                    self.data = uri
                    self.mime = mime

                def addFlags(self, flags):
                    self.flags |= flags

                @staticmethod
                def createChooser(intent, title):
                    chooser_called.append((intent, title))
                    return intent

            fake_activity = SimpleNamespace(
                startActivity=lambda intent: started_intents.append(intent),
                getContentResolver=lambda: SimpleNamespace(
                    query=lambda *a, **kw: SimpleNamespace(
                        moveToFirst=lambda: True,
                        getLong=lambda idx: 42,
                        close=lambda: None,
                    )
                ),
                getPackageName=lambda: "org.emt.test",
            )
            classes = {
                "org.kivy.android.PythonActivity": SimpleNamespace(mActivity=fake_activity),
                "android.content.Intent": FakeIntent,
                "android.net.Uri": SimpleNamespace(parse=lambda s: s),
                "java.lang.String": lambda s: s,
                "android.os.Build$VERSION": SimpleNamespace(SDK_INT=34),
                "android.provider.MediaStore$Downloads": SimpleNamespace(EXTERNAL_CONTENT_URI="content://downloads"),
                "android.provider.MediaStore$MediaColumns": SimpleNamespace(
                    _ID="_id", DISPLAY_NAME="_display_name", RELATIVE_PATH="relative_path"
                ),
                "android.content.ContentUris": SimpleNamespace(withAppendedId=lambda u, i: f"{u}/{i}"),
            }
            fake_jnius = SimpleNamespace(autoclass=lambda name: classes[name])

            mgr = AndroidBackgroundManager()
            mgr.is_android = True
            mgr._context = fake_activity
            mgr._init_android_handles = lambda: True
            with patch.dict(sys.modules, {"jnius": fake_jnius}):
                ok, msg = mgr.open_epub_file(str(epub))

            self.assertTrue(ok, msg)
            self.assertEqual(len(started_intents), 1)
            self.assertEqual(started_intents[0].action, FakeIntent.ACTION_VIEW)
            self.assertEqual(chooser_called, [])


@unittest.skipUnless(importlib.util.find_spec("kivy"), "Kivy runtime required")
class Phase4ReaderAndUsageUITests(unittest.TestCase):
    def test_built_in_reader_opens_steps_font_and_navigates_next(self):
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            mgr = layout.services.checkpoint_manager()
            for num, body in (("1", "Birinci bölüm paragrafı."), ("2", "İkinci bölüm paragrafı.")):
                st = mgr.create_state(f"arc7_chapter{num}", [f"src {num}"], chapter_title=f"Ch {num}", arc_number=7, source_type="wct")
                st.translated_paragraphs = [body]
                st.translated_chapter_title = f"Bölüm {num}"
                st.current_index = 1
                st.title_status = "completed"
                st.text_status = "completed"
                st.epub_status = "completed"
                st.export_status = "completed"
                mgr.mark_completed(st)

            layout.refresh_library_list()
            layout.on_library_action("arc7_chapter1", "reader")
            self.assertTrue(layout._reader_modal.is_open)
            self.assertIn("Birinci bölüm paragrafı.", layout._reader_modal._body_lbl.text)
            before_fs = layout._reader_modal._font_size
            layout._reader_modal._step_font(2)
            self.assertEqual(layout._reader_modal._font_size, before_fs + 2)
            layout._open_next_completed_chapter(layout._reader_modal._state)
            self.assertIn("İkinci bölüm paragrafı.", layout._reader_modal._body_lbl.text)
            layout._reader_modal.dismiss()
            self.assertFalse(layout._reader_modal.is_open)

    def test_reader_chunks_long_chapter_into_gpu_safe_blocks(self):
        from src.ui.reader_modal import _chunk_reader_blocks
        paragraphs = [f"Paragraf {i}: Subaru etrafına baktı ve yoluna devam etti." for i in range(120)]
        paragraphs.insert(60, "* * *")
        blocks = _chunk_reader_blocks(paragraphs)
        self.assertGreater(len(blocks), 10)
        self.assertTrue(any(kind == "sep" and text == "* * *" for kind, text in blocks))
        self.assertTrue(all(len(text) <= 1200 for _k, text in blocks))

    def test_reader_opens_progressively_without_blocking_all_blocks(self):
        from kivy.clock import Clock
        from src.ui.reader_modal import ChapterReaderModal, _INITIAL_BLOCK_BATCH

        state = TranslationState(
            arc_number=10,
            chapter_id="arc10_chapter48",
            chapter_key="48",
            source_type="syosetu",
            translated_chapter_title="Bölüm 48",
            total_paragraphs=120,
            current_index=120,
            translated_paragraphs=[
                f"Paragraf {i}: Uzun bölüm akışı için test cümlesi ve detaylı anlatım."
                for i in range(120)
            ],
            status="completed",
            title_status="completed",
            text_status="completed",
        )
        modal = ChapterReaderModal()
        modal.open(state, is_read=False, has_next=False)
        self.assertTrue(modal.is_open)
        self.assertEqual(len(modal._body_labels), _INITIAL_BLOCK_BATCH)
        self.assertGreater(len(modal._pending_blocks), 0)
        import time
        deadline = time.monotonic() + 3.0
        while modal._pending_blocks and time.monotonic() < deadline:
            time.sleep(0.025)
            Clock.tick()
        self.assertEqual(modal._pending_blocks, [])
        self.assertGreater(len(modal._body_labels), 10)
        self.assertIsNone(modal._loading_lbl)
        modal.dismiss()
        self.assertFalse(modal.is_open)

    def test_api_keys_list_renders_local_usage_summary(self):
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.saved_api_keys = ["AIzaSyTestKeyExample0000000000001"]
            layout._refresh_api_keys_list()
            texts = [getattr(w, "text", "") for w in layout.settings_screen.api_keys_list_box.walk()]
            self.assertTrue(any("Anahtar #1" in t for t in texts))
            self.assertTrue(any("kullanım" in t.lower() for t in texts))


if __name__ == "__main__":
    unittest.main()

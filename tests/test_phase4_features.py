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

    def test_share_file_android_casts_parcelable_sets_clipdata_and_stages_images(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        from src.android_notify import AndroidBackgroundManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files_dir = root / "files"
            cache_dir = root / "cache"
            out_dir = files_dir / "emt-data" / "output"
            out_dir.mkdir(parents=True, exist_ok=True)
            cache_dir.mkdir(parents=True, exist_ok=True)

            private_epub = out_dir / "ReZero_WCT_Arc9_Chap23.epub"
            private_epub.write_bytes(b"PK\x03\x04epub")
            external_epub = root / "External_Arc10_Chap1.epub"
            external_epub.write_bytes(b"PK\x03\x04ext")
            cached_img = root / "a1b2c3d4.jpg"
            cached_img.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)

            started_intents = []
            cast_calls = []
            clip_calls = []
            chooser_calls = []

            class FakeIntent:
                ACTION_SEND = "android.intent.action.SEND"
                ACTION_VIEW = "android.intent.action.VIEW"
                EXTRA_STREAM = "android.intent.extra.STREAM"
                FLAG_GRANT_READ_URI_PERMISSION = 1
                FLAG_ACTIVITY_NEW_TASK = 268435456

                def __init__(self, action):
                    self.action = action
                    self.mime = None
                    self.extras = {}
                    self.clip_data = None
                    self.flags = 0
                    self.data = None

                def setType(self, mime):
                    self.mime = mime

                def setDataAndType(self, uri, mime):
                    self.data = uri
                    self.mime = mime

                def putExtra(self, key, value):
                    self.extras[key] = value

                def setClipData(self, clip):
                    self.clip_data = clip

                def addFlags(self, flags):
                    self.flags |= flags

                @staticmethod
                def createChooser(intent, title):
                    chooser_calls.append((intent, title))
                    wrapped = FakeIntent("android.intent.action.CHOOSER")
                    wrapped.target_intent = intent
                    wrapped.title = title
                    return wrapped

            def fake_cast(java_type, value):
                cast_calls.append((java_type, value))
                return ("CAST", java_type, value)

            def fake_new_raw_uri(label, uri):
                clip_calls.append((label, uri))
                return ("CLIP", label, uri)

            fake_activity = SimpleNamespace(
                startActivity=lambda intent: started_intents.append(intent),
                getPackageName=lambda: "org.emt.test",
                getFilesDir=lambda: SimpleNamespace(getAbsolutePath=lambda: str(files_dir)),
                getCacheDir=lambda: SimpleNamespace(getAbsolutePath=lambda: str(cache_dir)),
            )
            classes = {
                "org.kivy.android.PythonActivity": SimpleNamespace(mActivity=fake_activity),
                "android.content.Intent": FakeIntent,
                "android.net.Uri": SimpleNamespace(parse=lambda s: s),
                "android.content.ClipData": SimpleNamespace(newRawUri=fake_new_raw_uri),
                "java.lang.String": lambda s: s,
                "android.os.Build$VERSION": SimpleNamespace(SDK_INT=28),
                "android.os.Environment": SimpleNamespace(
                    DIRECTORY_DOWNLOADS="Download",
                    getExternalStoragePublicDirectory=lambda _d: SimpleNamespace(
                        getAbsolutePath=lambda: str(root / "public_dl")
                    ),
                ),
            }
            fake_jnius = SimpleNamespace(autoclass=lambda name: classes[name], cast=fake_cast)

            mgr = AndroidBackgroundManager()
            mgr.is_android = True
            mgr._context = fake_activity
            mgr._init_android_handles = lambda: True

            with patch.dict(sys.modules, {"jnius": fake_jnius}):
                ok1, msg1 = mgr.share_file(
                    str(private_epub),
                    mime_type="application/epub+zip",
                    title="EPUB Paylaş",
                    display_name=private_epub.name,
                )
                ok2, msg2 = mgr.share_file(
                    str(external_epub),
                    mime_type="application/epub+zip",
                    title="Harici EPUB",
                )
                ok3, msg3 = mgr.share_file(
                    str(cached_img),
                    mime_type="image/jpeg",
                    title="Paylaş: Cilt 44",
                    display_name="Vol44_02.webp",
                )
                ok_view, msg_view = mgr.open_epub_file(str(private_epub))

            self.assertTrue(ok1, msg1)
            self.assertTrue(ok2, msg2)
            self.assertTrue(ok3, msg3)
            self.assertTrue(ok_view, msg_view)
            self.assertEqual(len(started_intents), 4)

            chooser1 = started_intents[0]
            self.assertEqual(chooser1.action, "android.intent.action.CHOOSER")
            self.assertEqual(chooser1.title, ("CAST", "java.lang.CharSequence", "EPUB Paylaş"))
            self.assertTrue(chooser1.flags & FakeIntent.FLAG_GRANT_READ_URI_PERMISSION)
            send1 = chooser1.target_intent
            self.assertEqual(
                send1.extras[FakeIntent.EXTRA_STREAM],
                ("CAST", "android.os.Parcelable", "content://org.emt.test.epubprovider/output/ReZero_WCT_Arc9_Chap23.epub"),
            )
            self.assertTrue(send1.flags & FakeIntent.FLAG_GRANT_READ_URI_PERMISSION)
            self.assertEqual(
                send1.clip_data,
                ("CLIP", ("CAST", "java.lang.CharSequence", "ReZero_WCT_Arc9_Chap23.epub"), "content://org.emt.test.epubprovider/output/ReZero_WCT_Arc9_Chap23.epub"),
            )

            send2 = started_intents[1].target_intent
            self.assertIn(
                "content://org.emt.test.epubprovider/share/External_Arc10_Chap1.epub",
                send2.extras[FakeIntent.EXTRA_STREAM][2],
            )
            self.assertTrue((cache_dir / "emt-share" / "External_Arc10_Chap1.epub").is_file())

            send3 = started_intents[2].target_intent
            self.assertEqual(
                send3.extras[FakeIntent.EXTRA_STREAM][2],
                "content://org.emt.test.epubprovider/share/Vol44_02.jpg",
            )
            self.assertTrue((cache_dir / "emt-share" / "Vol44_02.jpg").is_file())

            self.assertEqual(started_intents[3].action, FakeIntent.ACTION_VIEW)
            self.assertEqual(
                started_intents[3].data,
                "content://org.emt.test.epubprovider/output/ReZero_WCT_Arc9_Chap23.epub",
            )

    def test_epub_content_provider_java_supports_share_root_and_image_mimes(self):
        java_path = Path(__file__).resolve().parents[1] / "android_native/org/emt/background/EpubContentProvider.java"
        src = java_path.read_text(encoding="utf-8")
        self.assertIn('"share"', src)
        self.assertIn("getCacheDir()", src)
        self.assertIn("emt-share", src)
        self.assertIn("image/jpeg", src)
        self.assertIn("image/png", src)
        self.assertIn("getCanonicalFile()", src)
        self.assertIn('contains("..")', src)
        self.assertIn('"r".equals(mode)', src)


@unittest.skipUnless(importlib.util.find_spec("kivy"), "Kivy runtime required")
class Phase4ReaderAndUsageUITests(unittest.TestCase):
    def test_built_in_reader_opens_steps_font_and_navigates_next(self):
        import time
        from kivy.clock import Clock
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
            self.assertTrue(layout._reader_modal._is_loading)

            deadline = time.monotonic() + 3.0
            while (layout._reader_modal._is_loading or layout._reader_modal._body_lbl is None) and time.monotonic() < deadline:
                time.sleep(0.01)
                Clock.tick()

            self.assertFalse(layout._reader_modal._is_loading)
            self.assertIsNotNone(layout._reader_modal._body_lbl)
            self.assertIn("Birinci bölüm paragrafı.", layout._reader_modal._body_lbl.text)
            before_fs = layout._reader_modal._font_size
            layout._reader_modal._step_font(2)
            self.assertEqual(layout._reader_modal._font_size, before_fs + 2)

            layout._open_next_completed_chapter(layout._reader_modal._state)
            self.assertTrue(layout._reader_modal._is_loading)
            deadline = time.monotonic() + 3.0
            while (layout._reader_modal._is_loading or layout._reader_modal._body_lbl is None) and time.monotonic() < deadline:
                time.sleep(0.01)
                Clock.tick()

            self.assertFalse(layout._reader_modal._is_loading)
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
        import time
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
        self.assertTrue(all(lbl.width >= 200 for lbl in modal._body_labels))

        # Idle ticks at top must not dump the whole chapter at once.
        for _ in range(5):
            time.sleep(0.02)
            Clock.tick()
        self.assertGreater(len(modal._pending_blocks), 0)

        modal._scroll.scroll_y = 0.0
        deadline = time.monotonic() + 3.0
        while modal._pending_blocks and time.monotonic() < deadline:
            modal._scroll.scroll_y = 0.0
            modal._maybe_load_more()
            time.sleep(0.02)
            Clock.tick()
        self.assertEqual(modal._pending_blocks, [])
        self.assertGreater(len(modal._body_labels), 10)
        self.assertIsNone(modal._loading_lbl)
        modal.dismiss()
        self.assertFalse(modal.is_open)

    def test_reader_open_loading_overlay_and_stale_generation_cancel(self):
        from kivy.clock import Clock
        from src.ui.reader_modal import ChapterReaderModal

        state = TranslationState(
            arc_number=9,
            chapter_id="arc9_chapter1",
            chapter_key="1",
            source_type="wct",
            translated_chapter_title="Bölüm 1",
            total_paragraphs=1,
            current_index=1,
            translated_paragraphs=["Güncel metin."],
            status="completed",
            title_status="completed",
            text_status="completed",
        )
        modal = ChapterReaderModal()
        gen1 = modal.open_loading(header_loc="Arc 9 · Bölüm 1", title="Bölüm 1", subtitle="WCT")
        self.assertTrue(modal.is_open)
        self.assertTrue(modal._is_loading)
        self.assertIsNotNone(modal._loading_overlay.parent)

        gen2 = modal.open_loading(header_loc="Arc 9 · Bölüm 2", title="Bölüm 2", subtitle="WCT")
        self.assertGreater(gen2, gen1)

        # Stale generation must be ignored.
        modal.open(state, expected_generation=gen1)
        self.assertTrue(modal._is_loading)
        self.assertIsNone(modal._state)

        # Matching generation reveals content and removes loading overlay.
        modal.open(state, expected_generation=gen2)
        for _ in range(6):
            Clock.tick()
        self.assertFalse(modal._is_loading)
        self.assertIsNone(modal._loading_overlay.parent)
        self.assertIn("Güncel metin.", modal._body_lbl.text)

        modal.dismiss()
        self.assertFalse(modal.is_open)

    def test_reader_fast_downward_scroll_never_jumps_upward(self):
        import time
        from kivy.base import EventLoop
        from kivy.clock import Clock
        from kivy.core.window import Window
        from kivy.input.motionevent import MotionEvent
        from src.ui.reader_modal import ChapterReaderModal

        class SimTouch(MotionEvent):
            def depack(self, args):
                self.sx, self.sy = args
                super().depack(args)

        old_size = tuple(Window.size)
        Window.size = (1080, 2340)
        modal = None
        try:
            state = TranslationState(
                arc_number=9,
                chapter_id="arc9_chapter23",
                chapter_key="23",
                source_type="wct",
                translated_chapter_title="Bölüm 23",
                total_paragraphs=200,
                current_index=200,
                translated_paragraphs=[
                    f"Paragraf {i}: Natsuki Subaru soğuk rüzgarın altında Emilia ve Beatrice ile birlikte ileriye baktı ve uzun bir nefes aldı."
                    for i in range(200)
                ],
                status="completed",
                title_status="completed",
                text_status="completed",
            )
            modal = ChapterReaderModal(initial_font_size=24)
            gen = modal.open_loading(header_loc="Arc 9 · Bölüm 23", title="Bölüm 23", subtitle="WCT")
            modal.open(state, is_read=False, has_next=True, expected_generation=gen)
            for _ in range(10):
                time.sleep(0.01)
                Clock.tick()

            sv = modal._scroll
            eff = sv.effect_y
            vp = sv.children[0]

            # (a) Overscroll at bottom with negative bounce velocity must not bounce upward on append.
            sv.scroll_y = -0.10
            sv.update_from_scroll()
            sv._update_effect_y_bounds()
            eff.overscroll = 500.0
            eff.velocity = -1500.0
            modal._maybe_load_more()
            Clock.tick()
            self.assertEqual(eff.overscroll, 0.0)
            self.assertGreaterEqual(eff.velocity, 0.0)

            # (b) New finger drag immediately after _load_next_lazy_batch must not jump back.
            sv.scroll_y = 0.05
            sv._update_effect_y_bounds()
            modal._maybe_load_more()
            Clock.tick()
            touch = SimTouch("sim", 91, (540 / Window.width, 200 / Window.height), is_touch=True, type_id="touch")
            touch.profile = ["pos"]
            EventLoop.post_dispatch_input("begin", touch)
            touch.move((540 / Window.width, 800 / Window.height))
            EventLoop.post_dispatch_input("update", touch)
            dist_before = (1.0 - sv.scroll_y) * max(0.0, vp.height - sv.height)
            Clock.tick()
            dist_after = (1.0 - sv.scroll_y) * max(0.0, vp.height - sv.height)
            self.assertGreaterEqual(dist_after - dist_before, -5.0)
            EventLoop.post_dispatch_input("end", touch)

            # (c) Fast downward kinetic coasting must remain monotonic without jumping upward.
            eff.velocity = 22000.0
            eff.trigger_velocity_update()
            prev = (1.0 - sv.scroll_y) * max(0.0, vp.height - sv.height)
            for _ in range(25):
                time.sleep(0.017)
                Clock.tick()
                dist = (1.0 - sv.scroll_y) * max(0.0, vp.height - sv.height)
                self.assertGreaterEqual(dist - prev, -5.0)
                prev = dist
        finally:
            if modal is not None:
                modal.dismiss()
            Window.size = old_size

    def test_reader_append_has_zero_height_drift(self):
        from kivy.clock import Clock
        from kivy.core.window import Window
        from src.ui.reader_modal import ChapterReaderModal

        old_size = tuple(Window.size)
        Window.size = (1080, 2340)
        modal = None
        try:
            state = TranslationState(
                arc_number=9,
                chapter_id="arc9_chapter24",
                chapter_key="24",
                source_type="wct",
                translated_chapter_title="Bölüm 24",
                total_paragraphs=120,
                current_index=120,
                translated_paragraphs=[
                    f"Paragraf {i}: Natsuki Subaru soğuk rüzgarın altında Emilia ve Beatrice ile birlikte ileriye baktı."
                    for i in range(120)
                ],
                status="completed",
                title_status="completed",
                text_status="completed",
            )
            modal = ChapterReaderModal(initial_font_size=24)
            gen = modal.open_loading(header_loc="Arc 9 · Bölüm 24", title="Bölüm 24", subtitle="WCT")
            modal.open(state, is_read=False, has_next=True, expected_generation=gen)
            for _ in range(6):
                Clock.tick()
            # Cancel scheduled prefetch/idle trickle so we isolate layout stability of the appended chunk.
            if modal._scroll_load_ev is not None:
                modal._scroll_load_ev.cancel()
                modal._scroll_load_ev = None
            if modal._idle_ev is not None:
                modal._idle_ev.cancel()
                modal._idle_ev = None
            vp = modal._scroll.children[0]
            count_before = len(modal._body_labels)
            chunk = modal._pending_blocks[:3]
            modal._pending_blocks = modal._pending_blocks[3:]
            modal._append_blocks_preserve_scroll(chunk, preserve_scroll=False, measure_now=True)
            self.assertEqual(len(modal._body_labels), count_before + 3)
            h_immediate = vp.height
            for _ in range(3):
                Clock.tick()
                self.assertEqual(len(modal._body_labels), count_before + 3)
                self.assertEqual(vp.height, h_immediate)
        finally:
            if modal is not None:
                modal.dismiss()
            Window.size = old_size

    def test_ui_preferences_persist_across_restarts_without_writing_on_empty_start(self):
        import json
        import main
        from kivy.core.window import Window
        from src.session import AppSession
        from src.ui.theme import C_PRIMARY, C_PRIMARY_CONTAINER

        def make_layout(root_dir: Path):
            (root_dir / "glossary.json").write_text('{"terms":{"Subaru":"Subaru"}}', encoding="utf-8")
            (root_dir / "config.json").write_text(json.dumps({
                "models": ["ui-fixture-model"],
                "api_keys": [],
                "glossary": {"path": str(root_dir / "glossary.json")},
                "output": {
                    "checkpoint_dir": str(root_dir / "checkpoints"),
                    "epub_dir": str(root_dir / "output"),
                    "log_dir": str(root_dir / "logs"),
                },
            }), encoding="utf-8")
            session = AppSession(root_dir, environment={}, platform_name="linux")
            layout = main.EMTAppLayout(services=session)
            layout.size = (360, 800)
            Window.add_widget(layout)
            layout._ui_jobs.unschedule(layout._deferred_init)
            layout._deferred_init(0)
            return session, layout

        def close_layout(session, layout):
            app = main.EMTTranslatorApp(services=session)
            app.root = layout
            app.on_stop()
            Window.remove_widget(layout)

        with tempfile.TemporaryDirectory() as directory:
            root_dir = Path(directory)
            s1, l1 = make_layout(root_dir)
            try:
                self.assertFalse((root_dir / "user_settings.json").exists())
                l1.set_source("syosetu")
                l1._step_arc(1)
                l1._set_toc_source("syosetu")
                l1._step_toc_arc(1)
                l1.toc_screen.set_filter("done")
                l1._set_gallery_arc(8)
                l1._set_gallery_volume(35)
                l1.library_screen.set_filter("completed")
                l1.models_screen.set_filter("custom")
                l1._reader_modal._step_font(3)
            finally:
                close_layout(s1, l1)

            self.assertTrue((root_dir / "user_settings.json").is_file())

            s2, l2 = make_layout(root_dir)
            try:
                self.assertEqual(l2.selected_source, "syosetu")
                self.assertEqual(list(l2.btn_src_syo.btn_color), list(C_PRIMARY_CONTAINER))
                self.assertEqual(l2.arc_input.text, "8")
                self.assertEqual(l2.toc_selected_source, "syosetu")
                self.assertEqual(l2.toc_screen.source_select.text, "Syosetu")
                self.assertEqual(list(l2.btn_toc_syo.btn_color), list(C_PRIMARY))
                self.assertEqual(l2.toc_selected_arc, 8)
                self.assertEqual(l2.toc_arc_lbl.text, "Arc 8")
                self.assertEqual(l2.toc_screen._filter, "done")
                self.assertEqual(l2.toc_screen.btn_toc_filter.text, "Çevrildi")
                self.assertEqual(l2.gallery_selected_arc, 8)
                self.assertEqual(l2.gallery_screen.arc_select.text, "Arc 8")
                self.assertEqual(l2.gallery_selected_volume, 35)
                self.assertEqual(l2.gallery_screen.vol_select.text, "Cilt 35")
                self.assertEqual(l2.library_screen._filter, "completed")
                l2.switch_tab("library")
                self.assertEqual(
                    list(l2.library_screen.filter_buttons["completed"].btn_color),
                    list(C_PRIMARY_CONTAINER),
                )
                self.assertEqual(l2.models_screen._filter, "custom")
                self.assertEqual(
                    list(l2.models_screen.gl_filter_buttons["custom"].btn_color),
                    list(C_PRIMARY_CONTAINER),
                )
                self.assertEqual(l2._reader_modal._font_size, 18)
            finally:
                close_layout(s2, l2)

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

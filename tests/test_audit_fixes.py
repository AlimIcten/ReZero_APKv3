"""Kapsamlı teknik denetim (audit) düzeltmeleri için regresyon testleri."""

import io
import logging
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import patch

from android_native.p4a_hook import ANDROID, after_apk_build, configure_manifest
from src.api_budget import APIBudget
from src.chapter_identity import chapter_sort_key
from src.checkpoint import CheckpointManager
from src.config_schema import model_list
from src.epub_builder import EPUBBuilder
from src.exceptions import CheckpointError, ConfigValidationError, ScrapingError
from src.glossary import Glossary
from src.http_pool import close_all as close_http_pool
from src.logger import RedactingFormatter, redact_sensitive_text
from src.resume import get_resume_target, record_translation_work
from src.scraper import (
    SyosetuScraper,
    _format_interlude_key,
    _validated_source_url,
    format_fixed_turkish_title,
    strip_raw_title_prefix,
)
from src.session import AppSession


class AuditFixesTests(unittest.TestCase):
    def test_strip_raw_title_prefix_preserves_prologue_and_words(self):
        self.assertEqual(strip_raw_title_prefix("Chapter 1: Prologue"), "Prologue")
        self.assertEqual(strip_raw_title_prefix("Bölüm 1: Prolog"), "Prolog")
        self.assertEqual(strip_raw_title_prefix("Chapter 5: Chapters of Fate"), "Chapters of Fate")
        self.assertEqual(strip_raw_title_prefix("Bölüm 2: Bölümler"), "Bölümler")
        self.assertEqual(
            format_fixed_turkish_title("1.5", "Ara Bölüm: Perde Arası"),
            "Ara Bölüm 1.5: Perde Arası",
        )

    def test_syosetu_extract_arc_number_strict_for_chapter_titles(self):
        scraper = SyosetuScraper()
        self.assertEqual(scraper._extract_arc_number("幕間 『１０年前の約束』", allow_bare_digits=False), 0)
        self.assertEqual(scraper._extract_arc_number("２７ 『タイトル』", allow_bare_digits=False), 0)
        self.assertEqual(scraper._extract_arc_number("第十章 ２７", allow_bare_digits=False), 10)
        self.assertEqual(scraper._extract_arc_number("Arc 9 Chapter 1", allow_bare_digits=False), 9)
        self.assertEqual(scraper._extract_arc_number("10", allow_bare_digits=True), 10)

    def test_interlude_keys_stay_strictly_monotonic_past_five(self):
        keys = [_format_interlude_key(12, sub) for sub in range(16)]
        self.assertEqual(keys[:6], ["12.5", "12.6", "12.7", "12.8", "12.9", "12.91"])
        sort_keys = [chapter_sort_key(k) for k in keys]
        self.assertEqual(sort_keys, sorted(sort_keys))
        self.assertEqual(len(set(sort_keys)), len(keys))

    def test_checkpoint_recovers_missing_primary_from_backup_and_rejects_nan(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = CheckpointManager(tmp)
            st = mgr.create_state("arc7_chapter1", ["p1"], chapter_title="T", arc_number=7)
            st.status = "interrupted"
            mgr.save(st)
            st.current_index = 1
            mgr.save(st)  # creates .backup.json

            primary = Path(tmp) / "arc7_chapter1.json"
            primary.unlink()

            recovered = mgr.load("arc7_chapter1")
            self.assertIsNotNone(recovered)
            self.assertTrue(primary.exists())

            primary.unlink()
            interrupted = mgr.list_interrupted()
            self.assertEqual([s.chapter_id for s in interrupted], ["arc7_chapter1"])

            st2 = mgr.create_state("arc7_chapter2", ["p1"], chapter_title="T2", arc_number=7)
            st2.total_duration = float("nan")
            with self.assertRaises(CheckpointError):
                mgr.save(st2)

    def test_model_list_rejects_url_injection(self):
        self.assertEqual(model_list(["gemini-2.5-flash", "gemini-2.0-flash-lite"], "models"), [
            "gemini-2.5-flash",
            "gemini-2.0-flash-lite",
        ])
        for bad in ("../other", "gemini?key=1", "gemini#frag", "models/gemini-2.5-flash"):
            with self.assertRaises(ConfigValidationError):
                model_list([bad], "models")

    def test_logger_redacts_tracebacks_and_header_keys(self):
        secret = "AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz123456"
        self.assertNotIn(secret, redact_sensitive_text(f"x-goog-api-key: {secret}"))
        self.assertNotIn("secretval", redact_sensitive_text("x-goog-api-key=secretval"))

        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(RedactingFormatter("%(message)s"))
        log = logging.getLogger("emt.test.redaction")
        log.handlers[:] = [handler]
        log.setLevel(logging.ERROR)
        log.propagate = False
        try:
            raise RuntimeError(f"failed with {secret}")
        except RuntimeError:
            log.exception("request error")
        output = stream.getvalue()
        self.assertNotIn(secret, output)
        self.assertIn("<redacted-api-key>", output)

    def test_epub_sanitizes_source_url_control_chars_and_ncx_namespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "test.epub"
            builder = EPUBBuilder()
            builder.title = "Test\x00Kitap"
            builder.author = "Yazar"
            builder.add_chapter(
                title="Bölüm 1\x0b",
                paragraphs=["Merhaba\x00Dünya"],
                source_url="javascript:alert(1)",
            )
            builder.build(str(out))
            with zipfile.ZipFile(out, "r") as zf:
                ch_xml = zf.read("OEBPS/chapter_1.xhtml").decode("utf-8")
                ncx_xml = zf.read("OEBPS/toc.ncx").decode("utf-8")
            self.assertNotIn('href="javascript:', ch_xml)
            self.assertNotIn("\x00", ch_xml)
            self.assertNotIn("\x0b", ch_xml)
            self.assertIn("http://www.daisy.org/z3986/2005/ncx/", ncx_xml)
            ET.fromstring(ch_xml)
            ET.fromstring(ncx_xml)

    def test_p4a_hook_sets_storage_maxsdk_service_exported_and_fileprovider(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_rel = root / "src/main/AndroidManifest.xml"
            manifest_rel.parent.mkdir(parents=True, exist_ok=True)
            manifest_xml = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="org.emt.emttranslator">
    <uses-permission android:name="android.permission.READ_EXTERNAL_STORAGE"/>
    <uses-permission android:name="android.permission.WRITE_EXTERNAL_STORAGE"/>
    <application>
        <service android:name="org.emt.background.TranslationForegroundService"/>
        <service android:name="org.emt.emttranslator.ServiceEmtchecker" android:exported="true"/>
    </application>
</manifest>"""
            manifest_rel.write_text(manifest_xml, encoding="utf-8")
            (root / "AndroidManifest.xml").write_text(manifest_xml, encoding="utf-8")

            class _Dist:
                dist_dir = str(root)

            class _Toolchain:
                _dist = _Dist()

            after_apk_build(_Toolchain())
            parsed = ET.parse(manifest_rel).getroot()
            for perm in parsed.findall("./uses-permission"):
                self.assertEqual(perm.get(ANDROID + "maxSdkVersion"), "28")
            checker = next(
                s for s in parsed.findall("./application/service")
                if (s.get(ANDROID + "name") or "").endswith(".ServiceEmtchecker")
            )
            self.assertEqual(checker.get(ANDROID + "exported"), "false")
            provider = parsed.find("./application/provider")
            self.assertIsNotNone(provider)
            self.assertEqual(provider.get(ANDROID + "name"), "org.emt.background.EpubContentProvider")
            self.assertEqual(provider.get(ANDROID + "exported"), "false")
            self.assertEqual(provider.get(ANDROID + "grantUriPermissions"), "true")

    def test_resume_skips_completed_chapter_when_catalog_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            with AppSession(tmp) as session:
                cp = session.checkpoint_manager(session.paths[3])
                for ch in (11, 12):
                    st = cp.create_state(f"arc7_chapter{ch}", ["p1"], chapter_title=f"T{ch}", arc_number=7, source_type="wct")
                    st.translated_paragraphs = ["ç1"]
                    st.translated_chapter_title = f"Bölüm {ch}"
                    st.title_status = "completed"
                    st.text_status = "completed"
                    st.epub_status = "completed"
                    st.export_status = "completed"
                    st.status = "completed"
                    cp.save(st)
                st11 = cp.load("arc7_chapter11")
                record_translation_work(st11, session.paths[1])
                info = get_resume_target(source="wct", services=session)
                self.assertEqual(info.next_chapter_to_translate, "13")

    def test_glossary_user_term_overrides_base_case_insensitively(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "glossary.json"
            base.write_text('{"characters": {"Subaru": "Subaru"}}', encoding="utf-8")
            gl = Glossary(glossary_path=str(base), user_dir=Path(tmp))
            self.assertTrue(gl.add_user_term("subaru", "Natsuki Subaru"))
            ctx = gl.get_compact_context("Subaru ran fast.")
            self.assertIn("subaru=Natsuki Subaru", ctx)
            self.assertNotIn("Subaru=Subaru", ctx)

    def test_untranslated_check_accepts_elongated_onomatopoeia_dialogue(self):
        from src.translator import is_untranslated_output
        line = "Patrasche: [――DODOGYUUUN.]"
        self.assertFalse(is_untranslated_output(line, line, "wct"))
        prose = "Patrasche: [This is definitely untranslated English prose.]"
        self.assertTrue(is_untranslated_output(prose, prose, "wct"))

    def test_source_url_rejects_credentials_and_non_443_port(self):
        self.assertEqual(
            _validated_source_url("https://ncode.syosetu.com/n2267be/1/"),
            "https://ncode.syosetu.com/n2267be/1/",
        )
        with self.assertRaises(ScrapingError):
            _validated_source_url("https://user:pass@ncode.syosetu.com/n2267be/1/")
        with self.assertRaises(ScrapingError):
            _validated_source_url("https://ncode.syosetu.com:8443/n2267be/1/")

    def test_api_budget_clamps_extreme_clock_rollback_and_http_pool_closes(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = [10_000.0]
            budget = APIBudget(Path(tmp), rpm=1, min_delay=2.0, clock=lambda: now[0])
            attempt, wait, unavail = budget.reserve("k1", "m1")
            self.assertIsNotNone(attempt)
            # Extreme backward clock jump (2 hours)
            now[0] -= 7200.0
            attempt2, wait2, unavail2 = budget.reserve("k1", "m1")
            self.assertIsNone(attempt2)
            self.assertFalse(unavail2)
            self.assertLessEqual(wait2, 300.0)
            self.assertGreater(wait2, 0.0)
        close_http_pool()


if __name__ == "__main__":
    unittest.main()

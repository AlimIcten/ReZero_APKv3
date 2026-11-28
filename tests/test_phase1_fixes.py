"""Faz 1 kritik ve yüksek öncelikli düzeltmeler için regresyon testleri (K1-K4, Y1-Y10)."""

import logging
import tempfile
import unittest
import urllib.error
import xml.etree.ElementTree as ET
from pathlib import Path
from threading import Event
from unittest.mock import patch

from android_native.p4a_hook import ANDROID, EPUB_PROVIDER, configure_manifest
from src.api_manager import APIKeyManager, APIKeySlot
from src.checkpoint import TranslationState
from src.exceptions import APIHTTPError, ScrapingError, TranslationCancelledError
from src.gemini_client import parse_numbered_response
from src.glossary import Glossary
from src.logger import EMTLogger, RedactingFormatter
from src.pipeline import _compute_contiguous_index, _sanitize_untranslated_in_state
from src.rate_limiter import RateLimiter
from src.scraper import SyosetuScraper, WCTScraper
from src.toc_manager import TOCManager
from src.translator import GeminiTranslator, is_separator_paragraph, is_untranslated_output
from src.wiki_illustrations import (
    IllustrationItem,
    IllustrationRepository,
    WikiIllustrationClient,
    validate_gallery_url,
)


class Phase1ScraperRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_url_error_is_retried_and_succeeds(self):
        calls = 0

        def fake_fetch(url, user_agent):
            nonlocal calls
            calls += 1
            if calls < 3:
                raise ScrapingError("Bağlantı hatası: geçici kesinti", retryable=True)
            return "<html><body>ok</body></html>"

        scraper = SyosetuScraper(delay_between_requests=0.0, max_retries=3)
        with patch("src.scraper._fetch_url_sync", side_effect=fake_fetch):
            html = await scraper._fetch_page("https://ncode.syosetu.com/n2267be/")
        self.assertIn("ok", html)
        self.assertEqual(calls, 3)

    async def test_permanent_scraping_error_not_retried(self):
        calls = 0

        def fake_fetch(url, user_agent):
            nonlocal calls
            calls += 1
            raise ScrapingError("İzin verilmeyen kaynak URL'si", retryable=False)

        scraper = WCTScraper(delay_between_requests=0.0, max_retries=3)
        with patch("src.scraper._fetch_url_sync", side_effect=fake_fetch):
            with self.assertRaises(ScrapingError):
                await scraper._fetch_html("https://witchculttranslation.com/arc-7/")
        self.assertEqual(calls, 1)

    async def test_fetch_url_sync_marks_urlerror_retryable(self):
        from src.scraper import _fetch_url_sync

        with patch("urllib.request.OpenerDirector.open", side_effect=urllib.error.URLError("timed out")):
            with self.assertRaises(ScrapingError) as ctx:
                _fetch_url_sync("https://ncode.syosetu.com/n2267be/", "test-agent")
        self.assertTrue(ctx.exception.retryable)


class Phase1PartialRetryParsingTests(unittest.TestCase):
    def test_single_pending_index_unnumbered_or_renumbered(self):
        self.assertEqual(
            parse_numbered_response("Subaru başını salladı.", 12, expected_indices=[5]),
            {5: "Subaru başını salladı."},
        )
        self.assertEqual(
            parse_numbered_response("[1] Subaru başını salladı.", 12, expected_indices=[5]),
            {5: "Subaru başını salladı."},
        )

    def test_multi_pending_indices_renumbered_from_one(self):
        parsed = parse_numbered_response(
            "[1] Üçüncü satır.\n[2] Yedinci satır.",
            12,
            expected_indices=[3, 7],
        )
        self.assertEqual(parsed, {3: "Üçüncü satır.", 7: "Yedinci satır."})

    def test_exact_indices_preserved_when_model_keeps_them(self):
        parsed = parse_numbered_response(
            "[7] Yedinci satır.\n[3] Üçüncü satır.",
            12,
            expected_indices=[3, 7],
        )
        self.assertEqual(parsed, {3: "Üçüncü satır.", 7: "Yedinci satır."})


class Phase1FallbackPayloadTests(unittest.IsolatedAsyncioTestCase):
    def _make_response(self, text: str):
        return {
            "candidates": [{"content": {"parts": [{"text": text}]}}],
            "usageMetadata": {"totalTokenCount": 25},
        }

    async def test_pre_scan_uses_fallback_payload_on_400_without_disabling_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = APIKeyManager([APIKeySlot(key="test-key-1", models=["gemma-test"])])
            limiter = RateLimiter(rpm=60, min_delay=0.0)
            g_path = Path(tmp) / "g.json"
            g_path.write_text("{}", encoding="utf-8")
            glossary = Glossary(glossary_path=str(g_path), user_dir=Path(tmp))
            payloads = []

            def fake_post(url, params, payload, timeout):
                payloads.append(payload)
                if "systemInstruction" in payload or "responseMimeType" in payload.get("generationConfig", {}):
                    raise APIHTTPError(400)
                return self._make_response('{"terms": [{"src": "Aldebaran", "tr": "Aldebaran"}]}')

            tr = GeminiTranslator(mgr, limiter, glossary=glossary, post=fake_post)
            paragraphs = [
                "Aldebaran drew his sword in Chaosflame.",
                "Aldebaran smiled while standing near Chaosflame.",
                "Aldebaran walked across Chaosflame silently.",
            ]
            added = await tr.pre_scan_chapter_terms(paragraphs, source_type="wct")
            self.assertEqual(len(payloads), 2)
            self.assertNotIn("systemInstruction", payloads[1])
            self.assertNotIn("responseMimeType", payloads[1]["generationConfig"])
            self.assertNotIn("gemma-test", mgr._disabled_models)
            self.assertTrue(any(s == "Aldebaran" for s, _ in added))

    async def test_toc_title_translation_uses_fallback_payload_on_400(self):
        with tempfile.TemporaryDirectory() as tmp:
            toc = TOCManager(cache_dir=Path(tmp))
            toc.data["wct"]["7"] = {"1": {"orig": "Chapter 1: A New Beginning", "tr": ""}}
            mgr = APIKeyManager([APIKeySlot(key="test-key-1", models=["gemma-test"])])
            payloads = []

            def fake_post(url, params, payload, timeout):
                payloads.append(payload)
                if "systemInstruction" in payload:
                    raise APIHTTPError(400)
                return self._make_response("[1] Yeni Bir Başlangıç")

            with patch("src.rate_limiter._rate_limiter", None), \
                 patch("src.toc_manager.APIKeyManager.from_config", return_value=mgr), \
                 patch("src.toc_manager._post_json_sync", side_effect=fake_post):
                from src.config import Config
                cfg = Config(api_keys=["test-key-1"], models=["gemma-test"])
                cfg.rate_limit.rpm = 60
                cfg.rate_limit.delay_between_requests = 0.0
                cfg.glossary.enabled = False
                count = await toc.translate_missing_titles("wct", 7, cfg)
            self.assertEqual(count, 1)
            self.assertEqual(len(payloads), 2)
            self.assertNotIn("gemma-test", mgr._disabled_models)
            self.assertIn("Yeni Bir Başlangıç", toc.data["wct"]["7"]["1"]["tr"])


class Phase1SeparatorAndGalleryAndSecurityTests(unittest.TestCase):
    def test_long_separator_not_treated_as_untranslated(self):
        sep = "—" * 32
        self.assertTrue(is_separator_paragraph(sep))
        self.assertFalse(is_untranslated_output(sep, sep, "wct"))
        state = TranslationState(
            arc_number=7,
            chapter_id="1",
            source_type="wct",
            total_paragraphs=2,
            original_paragraphs=["Hello world.", sep],
            translated_paragraphs=["Merhaba dünya.", sep],
        )
        self.assertEqual(_sanitize_untranslated_in_state(state), 0)
        self.assertEqual(_compute_contiguous_index(state), 2)

    def test_gallery_refresh_arc_1_passes_global_max_volume(self):
        seen_known_max = []

        class FakeClient(WikiIllustrationClient):
            def discover_arc_volumes(self, arc, *, prev_arc_max=None):
                return [1] if arc == 1 else []

            def discover_available_arcs(self, *, known_max_volume=None):
                seen_known_max.append(known_max_volume)
                return list(range(1, 11))

            def fetch_volume_illustrations(self, volume):
                return [
                    IllustrationItem(
                        volume=volume,
                        filename="Vol1.png",
                        title="Cilt 1 · Kapak",
                        kind="cover",
                        thumb_url="https://static.wikia.nocookie.net/rezero/images/v1.png",
                        full_url="https://static.wikia.nocookie.net/rezero/images/v1_full.png",
                    )
                ]

        with tempfile.TemporaryDirectory() as tmp:
            repo = IllustrationRepository(Path(tmp) / "idx.json", client=FakeClient())
            repo.refresh_arc(1, force=True)
        self.assertEqual(len(seen_known_max), 1)
        self.assertGreaterEqual(seen_known_max[0], 42)

    def test_gallery_url_validation_rejects_non_https_and_foreign_hosts(self):
        self.assertTrue(
            validate_gallery_url("https://static.wikia.nocookie.net/rezero/images/a.png").startswith("https://")
        )
        with self.assertRaises(ValueError):
            validate_gallery_url("http://rezero.fandom.com/api.php")
        with self.assertRaises(ValueError):
            validate_gallery_url("https://evil.example.com/payload.png")
        bad_item = IllustrationItem.from_dict({
            "volume": 1,
            "filename": "x.png",
            "thumb_url": "file:///etc/passwd",
            "full_url": "https://static.wikia.nocookie.net/rezero/images/a.png",
        })
        self.assertIsNone(bad_item)

    def test_console_handler_uses_redacting_formatter(self):
        with tempfile.TemporaryDirectory() as tmp:
            emt_log = EMTLogger(name="test_phase1_redact", log_dir=Path(tmp), isolated=True)
            try:
                stream_handlers = [
                    h for h in emt_log.logger.handlers
                    if type(h) is logging.StreamHandler
                ]
                self.assertEqual(len(stream_handlers), 1)
                self.assertIsInstance(stream_handlers[0].formatter, RedactingFormatter)
            finally:
                emt_log.close()

    def test_p4a_hook_registers_epub_content_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "AndroidManifest.xml"
            manifest.write_text(
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="org.emt.test">\n'
                '  <application>\n'
                '    <service android:name="org.emt.background.TranslationForegroundService"/>\n'
                '  </application>\n'
                '</manifest>\n',
                encoding="utf-8",
            )
            configure_manifest(manifest)
            tree = ET.parse(manifest)
            providers = tree.findall("./application/provider")
            match = [p for p in providers if p.get(ANDROID + "name") == EPUB_PROVIDER]
            self.assertEqual(len(match), 1)
            self.assertEqual(match[0].get(ANDROID + "authorities"), "org.emt.test.epubprovider")
            self.assertEqual(match[0].get(ANDROID + "exported"), "false")
            self.assertEqual(match[0].get(ANDROID + "grantUriPermissions"), "true")


if __name__ == "__main__":
    unittest.main()

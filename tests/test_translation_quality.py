"""Offline unit tests for translation quality upgrades (Faz 1 & Faz 2)."""

import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from src.api_manager import APIKeyManager, APIKeySlot
from src.character_voices import build_character_voice_context
from src.rate_limiter import RateLimiter
from src.translation_qa import (
    find_translation_issue,
    has_partial_english_leak,
    is_severely_truncated,
)
from src.translator import GeminiTranslator


class TranslationQualityUnitTests(unittest.TestCase):
    def test_character_voice_context_injects_only_mentioned_characters(self):
        ctx = build_character_voice_context("Beatrice sighed while Vincent watched silently.")
        self.assertIn("Beatrice:", ctx)
        self.assertIn("Vincent/Abel:", ctx)
        self.assertNotIn("Garfiel:", ctx)
        self.assertNotIn("Roswaal:", ctx)
        self.assertEqual(build_character_voice_context("Rüzgar sessizce esti."), "")

    def test_zero_quota_qa_detects_english_leak_and_truncation_without_false_positives(self):
        self.assertTrue(
            has_partial_english_leak(
                "He could not believe that they were still standing there without saying anything.",
                "Buna inanamıyordu because they were still standing there without saying anything.",
                "wct",
            )
        )
        self.assertFalse(
            has_partial_english_leak(
                "Subaru, Emilia, Beatrice, Garfiel, Otto and Vincent entered the hall.",
                "Subaru, Emilia, Beatrice, Garfiel, Otto ve Vincent salona girdi.",
                "wct",
            )
        )
        long_src = "A" * 240
        self.assertTrue(is_severely_truncated(long_src, "Kısa özet.", "wct"))
        self.assertEqual(find_translation_issue(long_src, "Kısa özet.", "wct"), "truncated_or_summarized")
        self.assertIsNone(
            find_translation_issue(
                "Subaru stepped forward.",
                "Subaru öne doğru bir adım attı.",
                "wct",
            )
        )

    def test_smart_chunking_respects_scene_breaks_and_dialogue(self):
        mgr = APIKeyManager([APIKeySlot("k1", ["m1"])])
        tr = GeminiTranslator(api_manager=mgr, rate_limiter=RateLimiter(rpm=600, min_delay=0.0))
        paragraphs = [
            "Anlatı paragrafı 1",
            "* * *",
            "Anlatı paragrafı 2",
            "Anlatı paragrafı 3",
        ]
        chunks, seps = tr._build_smart_chunks(paragraphs, chunk_size=10)
        self.assertEqual(len(seps), 1)
        self.assertEqual(seps[0][0], 1)
        self.assertEqual(len(chunks), 2)
        self.assertEqual([i for i, _ in chunks[0]], [0])
        self.assertEqual([i for i, _ in chunks[1]], [2, 3])

    def test_sliding_context_passes_previous_translated_lines_between_chunks(self):
        prompts_seen = []

        def fake_post(url, headers, payload, timeout=60.0):
            text = payload["contents"][0]["parts"][0]["text"]
            prompts_seen.append(text)
            if "İlk paragraf" in text:
                out = "[1] Subaru kararlılıkla öne çıktı.\n[2] Beatrice ona bakarak uzun uzun iç çekti ve bekledi."
            else:
                out = "[1] Emilia sessizce başını salladı."
            return {
                "candidates": [{"content": {"parts": [{"text": out}]}}],
                "usageMetadata": {"totalTokenCount": 50},
            }

        mgr = APIKeyManager([APIKeySlot("k1", ["m1"])])
        tr = GeminiTranslator(api_manager=mgr, rate_limiter=RateLimiter(rpm=600, min_delay=0.0), post=fake_post)
        paragraphs = [
            "İlk paragraf: Subaru stepped forward.",
            "İkinci paragraf: Beatrice sighed deeply and waited for him.",
            "* * *",
            "Üçüncü paragraf: Emilia nodded quietly.",
        ]

        results = asyncio.run(tr.translate_batch(paragraphs, source_type="wct"))
        self.assertEqual(len(prompts_seen), 2)
        self.assertNotIn("REFERANS BAĞLAM", prompts_seen[0])
        self.assertIn("REFERANS BAĞLAM", prompts_seen[1])
        self.assertIn("Beatrice ona bakarak", prompts_seen[1])
        self.assertEqual(results[0].translated, "Subaru kararlılıkla öne çıktı.")

    def test_pre_scan_chapter_terms_skips_when_no_frequent_unknowns_and_locks_when_present(self):
        calls = []

        def fake_post(url, headers, payload, timeout=60.0):
            calls.append(payload)
            body = json.dumps({"terms": [{"src": "Zarestia", "tr": "Zarestia"}, {"src": "Kararagi", "tr": "Kararagi"}]})
            return {"candidates": [{"content": {"parts": [{"text": body}]}}]}

        with tempfile.TemporaryDirectory() as tmp:
            from src.glossary import Glossary
            gpath = Path(tmp) / "glossary.json"
            gpath.write_text('{"terms": {"Subaru": "Subaru"}}', encoding="utf-8")
            glossary = Glossary(str(gpath), user_dir=Path(tmp))
            mgr = APIKeyManager([APIKeySlot("k1", ["m1"])])
            tr = GeminiTranslator(api_manager=mgr, rate_limiter=RateLimiter(rpm=600, min_delay=0.0), glossary=glossary, post=fake_post)

            added_empty = asyncio.run(tr.pre_scan_chapter_terms(["Subaru walked alone."], source_type="wct"))
            self.assertEqual(added_empty, [])
            self.assertEqual(len(calls), 0)

            paras = [
                "Zarestia flew above Kararagi.",
                "Zarestia watched Kararagi calmly.",
                "Zarestia smiled over Kararagi again.",
            ]
            added = asyncio.run(tr.pre_scan_chapter_terms(paras, source_type="wct"))
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(added), 2)
            self.assertTrue(glossary.has_term("Zarestia"))
            self.assertTrue(glossary.has_term("Kararagi"))


if __name__ == "__main__":
    unittest.main()

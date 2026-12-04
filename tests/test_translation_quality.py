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
    normalize_turkish_punctuation,
    sanitize_short_english_leaks,
)
from src.scraper import format_fixed_turkish_title, strip_raw_title_prefix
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

    def test_syosetu_english_dialogue_leak_preserves_intentional_english_and_interjections(self):
        # Unintended English opener on pure Japanese dialogue is caught
        self.assertTrue(
            has_partial_english_leak(
                "「そうよね！　一回失敗したことを何回やっても無駄よね。」",
                '"That’s right! Zaten bir kez çuvalladığın şeyi defalarca yapsan da sonuç aynı olur."',
                "syosetu",
            )
        )
        self.assertEqual(
            find_translation_issue("「そうね！」", '"That\'s right! Tam da on ikiden!"', "syosetu"),
            "partial_english_leak",
        )
        # Interjections like Tch / Tsk are allowed
        self.assertFalse(has_partial_english_leak("「――っ」", '"—Tch."', "syosetu"))
        self.assertFalse(has_partial_english_leak("「ちっ」", '"Tsk, yine olmadı."', "syosetu"))
        # Intentional English written in the Japanese original (Latin or Katakana) is preserved
        self.assertFalse(
            has_partial_english_leak(
                "「ザッツライト！　まさにその通りさ！」",
                '"That\'s right! Tam olarak öyle!"',
                "syosetu",
            )
        )
        self.assertFalse(
            has_partial_english_leak(
                "「That's right! まさにその通りさ！」",
                '"That\'s right! Tam olarak öyle!"',
                "syosetu",
            )
        )
        self.assertEqual(
            sanitize_short_english_leaks(
                "「そうね！」",
                '"That\'s right! Tam da on ikiden!"',
                "syosetu",
            ),
            '"Aynen öyle! Tam da on ikiden!"',
        )

    def test_stubborn_english_leak_receives_retry_hint_and_never_stalls_chunk(self):
        seen_prompts = []

        def fake_post(url, headers, payload, timeout=60.0):
            seen_prompts.append(payload["contents"][0]["parts"][0]["text"])
            # Model stubbornly repeats "That's right!" on every attempt
            out = '[1] "That\'s right! Tam da on ikiden!"'
            return {
                "candidates": [{"content": {"parts": [{"text": out}]}}],
                "usageMetadata": {"totalTokenCount": 40},
            }

        mgr = APIKeyManager([APIKeySlot("k1", ["m1"])])
        tr = GeminiTranslator(api_manager=mgr, rate_limiter=RateLimiter(rpm=600, min_delay=0.0), post=fake_post)
        results = asyncio.run(tr.translate_batch(["「そうね！　それが大正解！」"], source_type="syosetu"))
        self.assertEqual(len(seen_prompts), 3)
        self.assertIn("ÖNEMLİ DÜZELTME", seen_prompts[1])
        self.assertEqual(results[0].translated, '"Aynen öyle! Tam da on ikiden!"')

    def test_turkish_punctuation_normalization_cleans_jp_quotes_and_dashes(self):
        self.assertEqual(
            normalize_turkish_punctuation("「Karar kriterlerinin açıklanmasıdır.」"),
            '"Karar kriterlerinin açıklanmasıdır."',
        )
        self.assertEqual(
            normalize_turkish_punctuation("――Evet, durumu gizli tutmuştum."),
            "—Evet, durumu gizli tutmuştum.",
        )
        self.assertEqual(
            normalize_turkish_punctuation("Arbalest――'in o eski hali"),
            "Arbalest'in o eski hali",
        )
        self.assertEqual(normalize_turkish_punctuation("* * *"), "* * *")

    def test_nested_japanese_title_brackets_peel_cleanly_without_stray_quote(self):
        self.assertEqual(
            strip_raw_title_prefix("第十章４３　『『割り物』クラリッサ』"),
            "『割り物』クラリッサ",
        )
        self.assertEqual(
            strip_raw_title_prefix("第十章４１　『君の価値は』"),
            "君の価値は",
        )
        formatted = format_fixed_turkish_title("43", 'Karışık İçecekler』Clarissa')
        self.assertNotIn("』", formatted)
        self.assertEqual(formatted, "Bölüm 43: Karışık İçecekler Clarissa")
        balanced = format_fixed_turkish_title("43", '"Kırılgan" Clarissa')
        self.assertEqual(balanced, 'Bölüm 43: "Kırılgan" Clarissa')


if __name__ == "__main__":
    unittest.main()

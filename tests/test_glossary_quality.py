"""Regression tests for glossary hygiene, safe pre-processing, and auto-learning guardrails."""

import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from src.api_manager import APIKeyManager, APIKeySlot
from src.glossary import Glossary, is_valid_glossary_term
from src.rate_limiter import RateLimiter
from src.translator import GeminiTranslator
from tools.clean_glossary import GLOSSARY_PATH, audit_glossary_data
from tools.expand_glossary import (
    _validate_final_entry,
    parse_batch_translation_response,
)


class GlossaryQualityGuardrailTests(unittest.TestCase):
    def test_production_glossary_passes_audit_with_zero_issues(self):
        data = json.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))
        issues = audit_glossary_data(data)
        total = sum(len(v) for v in issues.values())
        self.assertEqual(total, 0, f"glossary.json denetim bulguları: {issues}")

        # Bilinen eski hataların temizlenmiş / düzeltilmiş olduğunu doğrula
        terms = data.get("terms", {})
        self.assertNotIn("割り物", terms)
        self.assertNotIn("最も", terms)
        self.assertNotIn("殺人は", terms)
        self.assertNotIn("人差し指", data.get("characters", {}))
        self.assertEqual(terms.get("虚飾の魔女"), "Kibirbazlık Cadısı")
        self.assertEqual(terms.get("傲慢の魔女"), "Kibir Cadısı")
        self.assertEqual(terms.get("星食"), "Yıldız Tutulması")
        self.assertEqual(terms.get("Witch of Gluttony"), "Oburluk Cadısı")
        self.assertEqual(terms.get("モロー子爵"), "Vikont Moreau")

    def test_safe_pre_process_skips_terms_category_but_keeps_entities_and_compact_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            gpath = Path(tmp) / "glossary.json"
            gpath.write_text(
                json.dumps(
                    {
                        "characters": {"スバル": "Subaru"},
                        "locations": {"帝都ルプガナ": "Lupgana İmparatorluk Başkenti"},
                        "abilities": {"陽剣": "Yang Kılıcı"},
                        "terms": {"白羊": "Beyaz Koç"},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            gl = Glossary(str(gpath), user_dir=Path(tmp))
            text = "スバルは帝都ルプガナで陽剣と白羊を見た。"
            # Varsayılan (geriye uyumlu) tüm kategorileri işaretler
            self.assertIn("<<Beyaz Koç>>", gl.pre_process(text))
            # safe_only=True yalnız kesin özel isim kategorilerini işaretler, terms'e dokunmaz
            safe = gl.pre_process(text, safe_only=True)
            self.assertIn("<<Subaru>>", safe)
            self.assertIn("<<Lupgana İmparatorluk Başkenti>>", safe)
            self.assertIn("<<Yang Kılıcı>>", safe)
            self.assertNotIn("<<Beyaz Koç>>", safe)
            self.assertIn("白羊", safe)
            # terms yine sistem promptu rehberinde (get_compact_context) görünmeye devam eder
            self.assertIn("白羊=Beyaz Koç", gl.get_compact_context(text))

    def test_strict_auto_validator_blocks_common_jp_words_and_bad_targets(self):
        for bad_src, bad_tr in [
            ("割り物", "Karışık içki"),
            ("無音", "Sessizlik"),
            ("迷子", "Kayıp Çocuk"),
            ("決壊", "Çöküş"),
            ("花嫁", "Gelin"),
            ("殺人は", "Cinayet..."),
            ("ハリベル", "Halibelテスト"),
            ("Aldebaran", "Aldebaran..."),
            ("アル・", "Al"),
            ("・アル", "Al"),
            ("ーテスト", "Test"),
        ]:
            self.assertFalse(
                is_valid_glossary_term(bad_src, bad_tr, strict_auto=True),
                f"Reddedilmeliydi: {bad_src} => {bad_tr}",
            )

        for ok_src, ok_tr in [
            ("陽剣", "Yang Kılıcı"),
            ("ハリベル", "Halibel"),
            ("剣聖の加護", "Kılıç Azizi İlahi Koruması"),
            ("カペラ・エメラダ・ルグニカ", "Capella Emerada Lugunica"),
            ("Jamal Aurélie", "Jamal Aurélie"),
            ("Sirius Romanée-Conti", "Sirius Romanée-Conti"),
        ]:
            self.assertTrue(
                is_valid_glossary_term(ok_src, ok_tr, strict_auto=True),
                f"Kabul edilmeliydi: {ok_src} => {ok_tr}",
            )

    def test_auto_glossary_guarantees_per_candidate_context_and_filters_confidence(self):
        seen_prompts = []

        def fake_post(url, headers, payload, timeout=60.0):
            seen_prompts.append(payload["contents"][0]["parts"][0]["text"])
            body = json.dumps(
                {
                    "terms": [
                        {"src": "Zarestia", "tr": "Zarestia", "category": "character", "confidence": "high"},
                        {"src": "Kararagi", "tr": "Kararagi", "category": "location", "confidence": "medium"},
                        {"src": "Lugunica", "tr": "Lugunica", "category": "common", "confidence": "high"},
                        {"src": "Vollachia", "tr": "Vollachia", "category": "location", "confidence": "high", "keep": False},
                    ]
                }
            )
            return {"candidates": [{"content": {"parts": [{"text": body}]}}]}

        with tempfile.TemporaryDirectory() as tmp:
            gpath = Path(tmp) / "glossary.json"
            gpath.write_text('{"terms": {"Subaru": "Subaru"}}', encoding="utf-8")
            gl = Glossary(str(gpath), user_dir=Path(tmp))
            mgr = APIKeyManager([APIKeySlot("k1", ["m1"])])
            tr = GeminiTranslator(mgr, RateLimiter(rpm=600, min_delay=0.0), glossary=gl, post=fake_post)

            # İlk 15 paragrafta sadece Zarestia geçsin; sonraki paragraflarda Kararagi geçsin
            orig = [f"Zarestia moved swiftly in scene {i}." for i in range(15)] + [
                "Kararagi merchants arrived at the eastern harbor.",
                "Kararagi trade routes were bustling at dawn.",
                "Kararagi remained calm under the evening sky.",
            ]
            trans = [f"Zarestia sahne {i} içinde hızla ilerledi." for i in range(15)] + [
                "Kararagi tüccarları doğu limanına ulaştı.",
                "Kararagi ticaret yolları şafakta hareketliydi.",
                "Kararagi akşam göğü altında sakindi.",
            ]

            added = asyncio.run(tr.extract_new_glossary_terms(orig, trans, source_type="wct"))
            self.assertEqual(len(seen_prompts), 1)
            # İkinci aday (Kararagi) için de gerçek bağlam cümlesi prompta girmiş olmalı
            self.assertIn("Kararagi merchants arrived", seen_prompts[0])
            # Yalnız confidence=high + keep!=False + izinli kategori (Zarestia) kabul edilmeli
            self.assertEqual(added, [("Zarestia", "Zarestia")])

    def test_single_syosetu_bracket_occurrence_does_not_bypass_min_freq(self):
        with tempfile.TemporaryDirectory() as tmp:
            gpath = Path(tmp) / "glossary.json"
            gpath.write_text("{}", encoding="utf-8")
            gl = Glossary(str(gpath), user_dir=Path(tmp))
            mgr = APIKeyManager([APIKeySlot("k1", ["m1"])])
            tr = GeminiTranslator(mgr, RateLimiter(rpm=600, min_delay=0.0), glossary=gl)
            cands = tr._mine_frequent_unknown_candidates(
                ["スバルは『セシルス』と呟いた。"], source_type="syosetu", min_freq=2
            )
            self.assertEqual(cands, [])

    def test_katakana_trailing_long_vowel_is_preserved_during_mining(self):
        with tempfile.TemporaryDirectory() as tmp:
            gpath = Path(tmp) / "glossary.json"
            gpath.write_text("{}", encoding="utf-8")
            gl = Glossary(str(gpath), user_dir=Path(tmp))
            mgr = APIKeyManager([APIKeySlot("k1", ["m1"])])
            tr = GeminiTranslator(mgr, RateLimiter(rpm=600, min_delay=0.0), glossary=gl)
            cands = tr._mine_frequent_unknown_candidates(
                ["クーゲルシュライバーが動いた。", "クーゲルシュライバーは巨大な城だった。"],
                source_type="syosetu",
                min_freq=2,
            )
            self.assertIn("クーゲルシュライバー", cands)
            self.assertNotIn("クーゲルシュライバ", cands)

    def test_long_katakana_name_is_not_sliced_at_12_chars(self):
        with tempfile.TemporaryDirectory() as tmp:
            gpath = Path(tmp) / "glossary.json"
            gpath.write_text("{}", encoding="utf-8")
            gl = Glossary(str(gpath), user_dir=Path(tmp))
            mgr = APIKeyManager([APIKeySlot("k1", ["m1"])])
            tr = GeminiTranslator(mgr, RateLimiter(rpm=600, min_delay=0.0), glossary=gl)
            cands = tr._mine_frequent_unknown_candidates(
                [
                    "カペラ・エメラダ・ルグニカが笑った。",
                    "カペラ・エメラダ・ルグニカは手を広げた。",
                ],
                source_type="syosetu",
                min_freq=2,
            )
            self.assertIn("カペラ・エメラダ・ルグニカ", cands)
            self.assertNotIn("カペラ・エメラダ・ルグニ", cands)

    def test_expand_glossary_parser_and_validator(self):
        raw = json.dumps(
            {
                "items": [
                    {"id": 0, "keep": True, "cat": "characters", "tr": "Heinkel", "confidence": "high"},
                    {"id": 1, "keep": False, "cat": "terms", "tr": "Karışık içki", "confidence": "high"},
                    {"id": 2, "keep": True, "cat": "terms", "tr": "Şüpheli", "confidence": "medium"},
                ]
            }
        )
        parsed = parse_batch_translation_response(raw)
        self.assertEqual(parsed, {0: {"tr": "Heinkel", "cat": "characters"}})
        self.assertFalse(_validate_final_entry("モロー子爵", "Viscount Moreau", "terms", strict_auto=True))
        self.assertTrue(_validate_final_entry("モロー子爵", "Vikont Moreau", "terms", strict_auto=True))
        # Tek kelimelik İngilizce adaya çok kelimelik tamlama basılmasını engelle
        self.assertFalse(_validate_final_entry("Crystal", "Kristal Saray", "locations", strict_auto=True))
        self.assertTrue(_validate_final_entry("Crystal Palace", "Kristal Saray", "locations", strict_auto=True))


if __name__ == "__main__":
    unittest.main()

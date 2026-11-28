"""
EMT Translator - Kapsamlı Stres ve Yeni Özellik Doğrulama Paketi (v3.6)
Test Edilen Modüller:
1. 4 Katmanlı Self-Learning (Kendi Kendine Öğrenen) Sözlük Güvenlik Duvarı
2. Frekans Barajlı Aday Madenciliği ve Otomatik Öğrenme (extract_new_glossary_terms)
3. Yüksek Performanslı Glossary (Tek-geçişli Regex) ve Kullanıcı Sözlüğü (user_glossary.json)
4. APIKeyManager Katı Öncelik Sırası, Kota (429) ve Model Yoğunluk (503) Fallback Rotasyonu
5. Kalıcı Model Sıralaması, RPM Hız Sınırı, Canlı ETA Hesaplayıcı ve Android Arka Plan Yöneticisi
6. CheckpointManager Bozuk Dosya Kurtarma (Backup Recovery) ve Toplu Sıfırlama
7. TranslationPipeline Uçtan Uca Çeviri, Oto-Sözlük Entegrasyonu ve EPUB Üretimi
"""

import os

# Kivy'nin unittest argümanlarını (-v vb.) yutmasını engelle
os.environ["KIVY_NO_ARGS"] = "1"

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


async def inline_to_thread(func, /, *args, **kwargs):
    """Run mocked I/O without executor sockets in restricted offline tests."""
    return func(*args, **kwargs)

ROOT_DIR = Path(__file__).resolve().parent.parent
LIBS_DIR = ROOT_DIR / "libs"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if LIBS_DIR.exists() and str(LIBS_DIR) not in sys.path:
    sys.path.insert(0, str(LIBS_DIR))

from src.android_notify import AndroidBackgroundManager, get_background_manager
from src.api_manager import APIKeyManager
from src.checkpoint import CheckpointManager
from src.config import (
    APIKeyEntry,
    Config,
    GlossaryConfig,
    OutputConfig,
    RateLimitConfig,
    ScrapingConfig,
    SourceConfig,
    load_user_settings,
    save_user_models,
    save_user_rpm,
)
from src.glossary import Glossary, is_valid_glossary_term
from src.pipeline import TranslationPipeline, _format_eta
from src.rate_limiter import RateLimiter
from src.scraper import Chapter
from src.translator import GeminiTranslator


class TestEMTStressAndFeatures(unittest.IsolatedAsyncioTestCase):
    """EMT Translator çekirdek ve yeni kullanıcı dostu özellikler test paketi."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_path = Path(self.temp_dir.name)
        self.cp_dir = self.base_path / "checkpoints"
        self.epub_dir = self.base_path / "output"
        self.log_dir = self.base_path / "logs"
        self.cp_dir.mkdir(parents=True, exist_ok=True)
        self.epub_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {}, clear=False).start()
        paths = (self.base_path, self.base_path, self.epub_dir, self.cp_dir, self.log_dir)
        patch("src.config.get_platform_paths", return_value=paths).start()
        patch("src.pipeline.get_platform_paths", return_value=paths).start()
        patch("src.config._load_env_file").start()
        patch("src.config._config", None).start()
        patch("src.glossary._glossary", None).start()
        patch("src.rate_limiter._rate_limiter", None).start()
        patch("asyncio.to_thread", new=inline_to_thread).start()
        patch("socket.create_connection", side_effect=AssertionError("Testlerde ağ erişimi yasak")).start()

        self.glossary_file = self.base_path / "glossary.json"
        sample_glossary = {
            "meta": {"preserve_honorifics": True, "version": "5.6"},
            "characters": {
                "Subaru Natsuki": "Subaru Natsuki",
                "ナツキ・スバル": "Subaru Natsuki",
                "スバル": "Subaru",
                "Vincent Vollachia": "Vincent Vollachia",
                "ヴィンセント・ヴォラキア": "Vincent Vollachia",
            },
            "locations": {
                "Lupgana": "Lupgana",
                "ルプガナ": "Lupgana",
            },
            "abilities": {
                "Return by Death": "Ölümden Dönüş",
                "死に戻り": "Ölümden Dönüş",
            },
            "terms": {
                "Divine General": "İlahi General",
                "神将": "İlahi General",
            },
            "honorifics": {
                "-sama": "-sama",
                "様": "-sama",
            },
        }
        self.glossary_file.write_text(
            json.dumps(sample_glossary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _make_test_config(self) -> Config:
        models = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
        return Config(
            api_keys=[
                APIKeyEntry(key="AIzaSyTestKey1_XXXX", models=models),
                APIKeyEntry(key="AIzaSyTestKey2_YYYY", models=models),
            ],
            models=models,
            source=SourceConfig(default_source="wct", auto_fallback=True),
            rate_limit=RateLimitConfig(rpm=60, delay_between_requests=0.01),
            scraping=ScrapingConfig(delay_between_pages=0.01, max_retries=2),
            output=OutputConfig(
                epub_dir=str(self.epub_dir),
                checkpoint_dir=str(self.cp_dir),
                log_dir=str(self.log_dir),
            ),
            glossary=GlossaryConfig(
                enabled=True,
                path=str(self.glossary_file),
                preserve_honorifics=True,
            ),
        )

    def test_01_self_learning_validator_blocks_sentences_and_junk(self):
        """Güvenlik duvarı diyalog cümlelerini, ünlemleri ve sıradan kelimeleri kesin olarak reddetmeli."""
        self.assertTrue(is_valid_glossary_term("Halibel", "Halibel", strict_auto=True))
        self.assertTrue(is_valid_glossary_term("ハリベル", "Halibel", strict_auto=True))
        self.assertTrue(is_valid_glossary_term("陽剣", "Yang Kılıcı", strict_auto=True))
        self.assertTrue(is_valid_glossary_term("Nine Divine Generals", "Dokuz İlahi General", strict_auto=True))
        self.assertTrue(is_valid_glossary_term("剣聖の加護", "Kılıç Azizi İlahi Koruması", strict_auto=True))

        self.assertFalse(is_valid_glossary_term("――馬鹿なことを言うのはやめなさい", "Aptalca konuşma", strict_auto=True))
        self.assertFalse(is_valid_glossary_term("お前、面白い女だな", "İlginç kadınsın", strict_auto=True))
        self.assertFalse(is_valid_glossary_term("坊ちゃん、死なないでくださいよ", "Genç efendi ölmeyin", strict_auto=True))
        self.assertFalse(is_valid_glossary_term("ええと、わたしは『白羊", "Şey ben Beyaz Koç", strict_auto=True))
        self.assertFalse(is_valid_glossary_term("――ッ！ 死ねええええッッ！！", "Öl!", strict_auto=True))

        self.assertFalse(is_valid_glossary_term("お前", "Sen", strict_auto=True))
        self.assertFalse(is_valid_glossary_term("強い", "Güçlü", strict_auto=True))
        self.assertFalse(is_valid_glossary_term("magic", "Büyü", strict_auto=True))
        self.assertFalse(is_valid_glossary_term("Tree", "Ağaç", strict_auto=True))
        self.assertFalse(is_valid_glossary_term("Generals of", "-nin Generalleri", strict_auto=True))
        self.assertFalse(is_valid_glossary_term("Spiritual Arts User and", "Ruh Kullanıcısı ve", strict_auto=True))

    async def test_02_auto_glossary_mining_and_learning(self):
        """En az 2 kez geçen yeni terimler yakalanmalı, doğrulanmalı ve user_glossary.json'a kaydedilmeli."""
        cfg = self._make_test_config()
        with patch("src.glossary.get_platform_paths") as mock_paths:
            mock_paths.return_value = (self.base_path, self.base_path, self.epub_dir, self.cp_dir, self.log_dir)
            glossary = Glossary(str(self.glossary_file))
            api_mgr = APIKeyManager.from_config(cfg)
            limiter = RateLimiter(rpm=120, min_delay=0.0)
            translator = GeminiTranslator(api_manager=api_mgr, rate_limiter=limiter, glossary=glossary)

            orig_paras = [
                "In the city, Halibel looked up at the sky alongside the Stargazer.",
                "Everyone knew Halibel was feared, and the Stargazer spoke quietly to SinglePassName.",
            ]
            tr_paras = [
                "Şehirde Halibel, Yıldız Gözlemcisi ile birlikte gökyüzüne baktı.",
                "Herkes Halibel'den korkulduğunu biliyordu ve Yıldız Gözlemcisi sessizce konuştu.",
            ]

            candidates = translator._mine_frequent_unknown_candidates(orig_paras, source_type="wct", min_freq=2)
            self.assertIn("Halibel", candidates)
            self.assertIn("Stargazer", candidates)
            self.assertNotIn("SinglePassName", candidates)

            fake_gemini_resp = {
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": json.dumps({
                                "terms": [
                                    {"src": "Halibel", "tr": "Halibel"},
                                    {"src": "Stargazer", "tr": "Yıldız Gözlemcisi"},
                                    {"src": "SinglePassName", "tr": "TekSeferlik"},
                                    {"src": "Generals of", "tr": "Generalleri"},
                                ]
                            })
                        }]
                    }
                }]
            }

            with patch("src.translator._post_json_sync", return_value=fake_gemini_resp):
                learned = await translator.extract_new_glossary_terms(
                    original_paragraphs=orig_paras,
                    translated_paragraphs=tr_paras,
                    source_type="wct",
                )

            learned_dict = dict(learned)
            self.assertEqual(learned_dict.get("Halibel"), "Halibel")
            self.assertEqual(learned_dict.get("Stargazer"), "Yıldız Gözlemcisi")
            self.assertNotIn("SinglePassName", learned_dict)
            self.assertNotIn("Generals of", learned_dict)

            self.assertTrue(glossary.has_term("Halibel"))
            user_gl_file = self.base_path / "user_glossary.json"
            self.assertTrue(user_gl_file.exists())

    def test_03_glossary_single_pass_regex_and_custom_terms(self):
        """Tek-geçişli Japonca Regex etiketleme, temizleme ve özel terim ekleme/silme kusursuz çalışmalı."""
        with patch("src.glossary.get_platform_paths") as mock_paths:
            mock_paths.return_value = (self.base_path, self.base_path, self.epub_dir, self.cp_dir, self.log_dir)
            gl = Glossary(str(self.glossary_file))

            raw_jp = "ナツキ・スバルはルプガナで死に戻りを経験した。"
            pre = gl.pre_process(raw_jp)
            self.assertIn("<<Subaru Natsuki>>", pre)
            self.assertIn("<<Lupgana>>", pre)
            self.assertIn("<<Ölümden Dönüş>>", pre)

            post = gl.post_process(pre)
            self.assertEqual(post, "Subaru NatsukiはLupganaでÖlümden Dönüşを経験した。")

            self.assertTrue(gl.add_user_term("Yang Sword", "Yang Kılıcı"))
            ctx = gl.get_compact_context("Vincent Vollachia drew the Yang Sword in Lupgana.")
            self.assertIn("Vincent Vollachia=Vincent Vollachia", ctx)
            self.assertIn("Yang Sword=Yang Kılıcı", ctx)
            self.assertIn("Lupgana=Lupgana", ctx)

            self.assertTrue(gl.remove_user_term("Yang Sword"))
            self.assertFalse(gl.has_term("Yang Sword"))

    def test_04_user_models_rpm_eta_and_android_manager(self):
        """RPM kaydı, model öncelik listesi, ETA formatlayıcı ve Android yöneticisi hatasız çalışmalı."""
        self.assertEqual(_format_eta(45), "~45 sn")
        self.assertEqual(_format_eta(135), "~2 dk 15 sn")
        self.assertEqual(_format_eta(3900), "~1 sa 5 dk")

        with patch("src.config.get_platform_paths") as mock_paths:
            mock_paths.return_value = (self.base_path, self.base_path, self.epub_dir, self.cp_dir, self.log_dir)

            custom_models = ["gemini-4.0-flash-lite", "gemini-3.5-flash-lite"]
            self.assertTrue(save_user_models(custom_models))

            self.assertTrue(save_user_rpm(24))
            settings = load_user_settings()
            self.assertEqual(settings.get("rpm"), 24)

        bg = get_background_manager()
        self.assertIsInstance(bg, AndroidBackgroundManager)
        self.assertTrue(bg.is_battery_optimization_ignored())
        bg.acquire_locks()
        bg.update_progress_notification("Test Başlık", "Test İçerik", current=50, total=100)
        bg.finish_notification("Tamamlandı", "Bitti", success=True)
        bg.release_locks()

    def test_05_checkpoint_recovery_and_delete_all(self):
        """Bozuk checkpoint dosyası yedekten (.backup.json) kurtarılmalı ve toplu silme çalışmalı."""
        cp = CheckpointManager(str(self.cp_dir))
        state = cp.create_state("arc7_chapter5", ["Paragraf 1", "Paragraf 2"], chapter_title="Test")
        cp.save(state)
        state.translated_paragraphs[0] = "Çeviri 1"
        state.current_index = 1
        cp.save(state)  # Bu işlem ilk geçerli kaydı .backup.json olarak yedekler

        # Ana dosyayı boz (Corrupt JSON)
        main_file = self.cp_dir / "arc7_chapter5.json"
        main_file.write_text("{bozuk_json_데이터", encoding="utf-8")

        recovered = cp.load("arc7_chapter5")
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.chapter_id, "arc7_chapter5")

        deleted_count = cp.delete_all()
        self.assertEqual(deleted_count, 1)
        self.assertEqual(len(cp.list_all()), 0)

    async def test_06_pipeline_end_to_end_and_epub_generation(self):
        """Pipeline bölümü indirmeli, çevirmeli, oto-sözlüğü çalıştırmalı ve geçerli EPUB üretmeli."""
        cfg = self._make_test_config()

        fake_chapter = Chapter(
            index=1,
            title="The Emperor's Way",
            arc_title="Arc 7",
            arc_number=7,
            paragraphs=[
                "Vincent Vollachia stood atop the Crystal Palace in Lupgana.",
                "* * *",
                "Subaru Natsuki spoke with the Divine General.",
            ],
            url="https://witchculttranslation.com/test",
            source_type="wct",
        )

        def fake_post_json(url, params, payload, timeout=90.0):
            user_text = payload["contents"][0]["parts"][0]["text"]
            if "Sadece aşağıdaki başlığı" in user_text:
                out = "İmparatorun Yolu"
            elif "Aday Terimler" in user_text:
                out = json.dumps({"terms": []})
            else:
                lines = []
                for line in user_text.splitlines():
                    if line.startswith("["):
                        idx_str = line.split("]")[0] + "]"
                        lines.append(f"{idx_str} Türkçe çeviri satırı.")
                out = "\n".join(lines)

            return {
                "candidates": [{"content": {"parts": [{"text": out}]}}],
                "usageMetadata": {"totalTokenCount": 120},
            }

        with patch("src.glossary.get_platform_paths") as mock_paths:
            mock_paths.return_value = (self.base_path, self.base_path, self.epub_dir, self.cp_dir, self.log_dir)
            pipeline = TranslationPipeline(config=cfg)

            with patch.object(pipeline, "_fetch_from_source", return_value=fake_chapter):
                with patch("src.translator._post_json_sync", side_effect=fake_post_json):
                    ok = await pipeline.translate_chapter(
                        chapter_index=1,
                        relative_index=1,
                        arc_number=7,
                        source="wct",
                    )
                    self.assertTrue(ok)

        state = pipeline.checkpoint.load("arc7_chapter1")
        self.assertIsNotNone(state)
        self.assertTrue(state.is_complete)
        self.assertEqual(state.translated_chapter_title, "Bölüm 1: İmparatorun Yolu")

        expected_epub = self.epub_dir / "ReZero_WCT_Arc7_Chap1.epub"
        self.assertTrue(expected_epub.exists())
        self.assertGreater(expected_epub.stat().st_size, 500)



    async def test_07_interludes_update_checker_and_toc_cache(self):
        """X.5 ara bölüm numaralandırması, yeni bölüm takipçisi ve kalıcı başlık önbelleği doğru çalışmalı."""
        from src.toc_manager import TOCManager
        from src.update_checker import check_for_new_chapters, get_local_progress

        cfg = self._make_test_config()
        cp = CheckpointManager(str(self.cp_dir))
        st = cp.create_state("arc10_chapter11", ["Paragraf 1"], chapter_title="Test 11", arc_number=10)
        st.translated_chapter_title = 'Bölüm 11: Deneme'
        st.translated_paragraphs = ["Çeviri 1"]
        st.current_index = 1
        cp.mark_completed(st)

        with patch("src.update_checker.get_config", return_value=cfg), \
             patch("src.config.get_platform_paths") as mock_paths:
            mock_paths.return_value = (self.base_path, self.base_path, self.epub_dir, self.cp_dir, self.log_dir)

            prog = get_local_progress(cfg)
            self.assertEqual(prog.active_arc, 10)
            self.assertEqual(prog.last_completed_chapter, "11")
            self.assertEqual(prog.next_chapter_to_translate, "12")

            from src.toc_manager import TOCEntry
            from src.release_tracker import ReleaseTracker
            ReleaseTracker(self.base_path).observe({'wct': (10,['11']), 'syosetu': (10,['11'])})
            publications = {source: [TOCEntry(10,k,k,source_type=source) for k in ('11','11.5')] for source in ('wct','syosetu')}
            with patch('src.update_checker.refresh_catalogs_sync', return_value=publications):
                res1 = check_for_new_chapters(target_arc=10)
                self.assertTrue(res1.has_new_wct)
                self.assertTrue(res1.has_new_syosetu)
                self.assertEqual(res1.recommended_chapter, '11.5')
                self.assertEqual(get_local_progress(cfg).next_chapter_to_translate, '12')  # No implicit browse-cache mutation.

            toc_mgr = TOCManager(cache_dir=self.base_path)
            toc_mgr.data["syosetu"]["10"] = {
                "1": {"orig": "第十章１ 『始まり』", "tr": "Bölüm 1: Başlangıç", "url": "https://ncode.syosetu.com/n2267be/1/", "date": ""},
                "1.5": {"orig": "第十章 幕間 『幕間タイトル』", "tr": "", "url": "https://ncode.syosetu.com/n2267be/2/", "date": ""},
            }
            toc_mgr.save()

            fake_resp = {
                "candidates": [{"content": {"parts": [{"text": "[1] Ara Bölüm: Perde Arası"}]}}],
                "usageMetadata": {"totalTokenCount": 30},
            }
            with patch("src.toc_manager._post_json_sync", return_value=fake_resp):
                translated_cnt = await toc_mgr.translate_missing_titles("syosetu", 10, config=cfg)
                self.assertEqual(translated_cnt, 1)

            entries = toc_mgr.get_cached_entries("syosetu", 10)
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0].translated_title, "Bölüm 1: Başlangıç")
            self.assertEqual(entries[1].chapter_key, "1.5")
            self.assertEqual(entries[1].translated_title, "Ara Bölüm 1.5: Perde Arası")


if __name__ == "__main__":
    unittest.main()

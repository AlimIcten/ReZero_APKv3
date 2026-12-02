"""Offline unit tests for src.glossary_sync (GlossarySyncManager & helpers)."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import unittest

from src.character_voices import build_character_voice_context, reload_character_voices
from src.glossary_sync import (
    DEFAULT_SYNC_INTERVAL_SECONDS,
    GlossarySyncManager,
    format_countdown,
)
from src.session import AppSession


@dataclass
class _FakeChapter:
    paragraphs: list
    title: str = ""
    index: int = 0
    arc_number: int = 10
    chapter_key: str = ""


@dataclass
class _FakeChapterInfo:
    index: int
    arc_number: int
    chapter_key: str
    title: str = ""


class _FakeWCTScraper:
    def __init__(self, tocs: dict, chapters: dict, *, fail_arcs=None):
        self.tocs = tocs
        self.chapters = chapters
        self.fail_arcs = set(fail_arcs or ())
        self.fetched_tocs = []
        self.fetched_chapters = []

    async def fetch_arc_toc(self, arc_number: int, *, force_refresh: bool = False):
        self.fetched_tocs.append(arc_number)
        if arc_number in self.fail_arcs:
            raise TimeoutError(f"WCT arc {arc_number} timeout")
        if arc_number not in self.tocs:
            raise RuntimeError(f"WCT arc {arc_number} not found")
        return dict(self.tocs[arc_number])

    async def get_chapter(self, arc_number: int, chapter_number):
        key = str(chapter_number)
        self.fetched_chapters.append((arc_number, key))
        return self.chapters[(arc_number, key)]


class _FakeSyosetuScraper:
    def __init__(self, arc_lists: dict, chapters: dict, *, fail_all: bool = False):
        self.arc_lists = arc_lists
        self.chapters = chapters
        self.fail_all = fail_all
        self.fetched_arcs = []
        self.fetched_indices = []

    async def get_chapter_list_for_arc(self, target_arc: int):
        self.fetched_arcs.append(target_arc)
        if self.fail_all:
            raise TimeoutError("Syosetu timeout")
        return list(self.arc_lists.get(target_arc, []))

    async def get_chapter_content(self, chapter_index: int):
        self.fetched_indices.append(chapter_index)
        if self.fail_all:
            raise TimeoutError("Syosetu timeout")
        return self.chapters[chapter_index]


class _FakeGeminiClient:
    def __init__(self, responder):
        self.responder = responder
        self.calls = []

    async def generate(self, key_config, payload, *, cancel_event=None, timeout=90.0, fallback_payload=None):
        user_text = payload["contents"][0]["parts"][0]["text"]
        batch = json.loads(user_text)
        self.calls.append(batch)
        items = self.responder(batch)
        return {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"text": json.dumps({"items": items}, ensure_ascii=False)}
                        ]
                    },
                }
            ]
        }

    async def pause_before_retry(self, attempt, cancel_event=None):
        return None


_SAMPLE_MOS_HTML = """
<html><body>
<h1>Character Index</h1>
<h2>Vollachia</h2>
<h4>Zarestia Kararagi</h4>
<p>Name in Japanese: ザレスティア</p>
<p>Japanese Speech Quirks:</p>
<p>First person pronoun – あたし</p>
<p>English Speech Quirks:</p>
<p>Arch, teasing tone.</p>
<h1>Glossary</h1>
<h2>Terms</h2>
<h3>Organizations</h3>
<table>
  <tr><th>Japanese</th><th>English</th><th>Used For</th><th>Notes</th></tr>
  <tr><td>星詠み</td><td>Stargazer</td><td>Title</td><td>Prophetic observer</td></tr>
  <tr><td>剣聖</td><td>Sword Saint</td><td>Title</td><td>Astrea epithet</td></tr>
  <tr><td>紅瑠璃城</td><td>Crimson Lapis Castle</td><td>Location</td><td>Imperial fortress</td></tr>
  <tr><td>黒蛇の毒</td><td>Black Serpent Venom</td><td>Ability</td><td>Cursed poison</td></tr>
</table>
</body></html>
"""


def _make_base_glossary(path: Path) -> None:
    payload = {
        "meta": {"preserve_honorifics": True},
        "characters": {
            "Subaru": "Subaru",
            "スバル": "Subaru",
        },
        "locations": {
            "Lupgana": "Lupgana",
        },
        "abilities": {},
        "terms": {
            # Conflict with Stargazer in MoS:
            "星詠み": "Yıldız Okuyucu",
            "Stargazer": "Yıldız Gözlemcisi",
            # Bridge EN -> JP (Sword Saint exists, 剣聖 missing):
            "Sword Saint": "Kılıç Azizi",
            # Bridge JP -> EN (紅瑠璃城 exists, Crimson Lapis Castle missing):
            "紅瑠璃城": "Kızıl Lacivert Kale",
        },
        "honorifics": {},
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class TestGlossarySync(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.glossary_path = self.root / "glossary.json"
        _make_base_glossary(self.glossary_path)
        paths = (
            self.root,
            self.root,
            self.root / "output",
            self.root / "checkpoints",
            self.root / "logs",
        )
        self.session = AppSession(paths=paths, environment={})
        self.now = 1_700_000_000.0

    def tearDown(self):
        try:
            reload_character_voices(None)
        except Exception:
            pass
        self._tmp.cleanup()

    def _clock(self) -> float:
        return self.now

    def test_format_countdown_and_weekly_timer(self):
        self.assertEqual(format_countdown(0, 0.0), "İlk tarama bekliyor")
        self.assertEqual(format_countdown(0, 100.0), "Şimdi hazır")
        self.assertEqual(format_countdown(-5, 100.0), "Şimdi hazır")
        self.assertEqual(format_countdown(6 * 86400 + 5 * 3600, 100.0), "6g 5s")
        self.assertEqual(format_countdown(3 * 3600 + 15 * 60, 100.0), "3s 15dk")
        self.assertEqual(format_countdown(12 * 60, 100.0), "12dk")
        self.assertEqual(format_countdown(20, 100.0), "1dk")

        wct = _FakeWCTScraper(tocs={10: {"1": "u1", "2": "u2"}}, chapters={})
        syo = _FakeSyosetuScraper(
            arc_lists={10: [_FakeChapterInfo(501, 10, "1"), _FakeChapterInfo(502, 10, "2")]},
            chapters={},
        )
        mgr = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (None, etag, True),
            wct_scraper_factory=lambda: wct,
            syosetu_scraper_factory=lambda: syo,
            clock=self._clock,
        )

        st0 = mgr.get_status()
        self.assertTrue(st0.is_due)
        self.assertEqual(st0.countdown_text, "İlk tarama bekliyor")

        res1 = mgr.sync_now(force=False)
        self.assertTrue(res1.ran)
        self.assertTrue(res1.baseline_initialized)

        # 3 days later -> not due yet
        self.now += 3 * 86400
        self.assertFalse(mgr.should_sync())
        st_mid = mgr.get_status()
        self.assertEqual(st_mid.countdown_text, "4g 0s")

        res_skip = mgr.sync_now(force=False)
        self.assertFalse(res_skip.ran)
        self.assertIn("zamanı henüz gelmedi", res_skip.summary_text)

        # Force overrides timer
        res_force = mgr.sync_now(force=True)
        self.assertTrue(res_force.ran)

        # 7 days after last sync -> due again
        self.now += DEFAULT_SYNC_INTERVAL_SECONDS
        self.assertTrue(mgr.should_sync())
        self.assertEqual(mgr.get_status().countdown_text, "Şimdi hazır")

    def test_first_run_baseline_init_without_back_scanning(self):
        wct = _FakeWCTScraper(
            tocs={
                9: {"1": "u9-1", "50": "u9-50"},
                10: {"1": "u10-1", "10": "u10-10", "11.5": "u10-11.5"},
            },
            chapters={},
        )
        syo = _FakeSyosetuScraper(
            arc_lists={
                9: [_FakeChapterInfo(450, 9, "50")],
                10: [
                    _FakeChapterInfo(501, 10, "1"),
                    _FakeChapterInfo(510, 10, "10"),
                    _FakeChapterInfo(511, 10, "11"),
                ],
            },
            chapters={},
        )
        mgr = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (None, etag, True),
            wct_scraper_factory=lambda: wct,
            syosetu_scraper_factory=lambda: syo,
            clock=self._clock,
        )

        res = mgr.sync_now(force=True)
        self.assertTrue(res.ran)
        self.assertTrue(res.baseline_initialized)
        self.assertEqual(res.scanned_wct_chapters, 0)
        self.assertEqual(res.scanned_syosetu_chapters, 0)
        self.assertEqual(wct.fetched_chapters, [])
        self.assertEqual(syo.fetched_indices, [])
        self.assertEqual(res.status.wct_cursor, {"arc": 10, "chapter_key": "11.5"})
        self.assertEqual(
            res.status.syosetu_cursor,
            {"arc": 10, "chapter_index": 511, "chapter_key": "11"},
        )

    def test_incremental_five_chapter_scan_wct_and_syosetu(self):
        self.session.save_user_api_key("test-api-key-123")
        self.session.save_user_models(["gemini-2.5-flash"])

        # Step A: Baseline at Arc 10 Ch 10 / idx 510
        wct_base = _FakeWCTScraper(tocs={10: {"10": "u10"}}, chapters={})
        syo_base = _FakeSyosetuScraper(arc_lists={10: [_FakeChapterInfo(510, 10, "10")]}, chapters={})
        mgr_base = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (None, etag, True),
            wct_scraper_factory=lambda: wct_base,
            syosetu_scraper_factory=lambda: syo_base,
            clock=self._clock,
        )
        mgr_base.sync_now(force=True)

        # Step B: 5 new chapters arrive on both WCT and Syosetu
        wct_keys = ["11", "11.5", "12", "13", "14"]
        wct_tocs = {10: {"10": "u10", **{k: f"u{k}" for k in wct_keys}}}
        wct_chapters = {
            (10, k): _FakeChapter(
                paragraphs=[
                    "The warrior invoked Divine Protection of Windward against the shadows.",
                    "Everyone spoke of Valgren Citadel and Divine Protection of Windward.",
                ],
                arc_number=10,
                chapter_key=k,
            )
            for k in wct_keys
        }
        syo_infos = [_FakeChapterInfo(510, 10, "10")] + [
            _FakeChapterInfo(510 + i, 10, str(10 + i)) for i in range(1, 6)
        ]
        syo_chapters = {
            510 + i: _FakeChapter(
                paragraphs=[
                    "騎士は『蒼炎の加護』を発動し、ヴァルグレン要塞の門を守った。",
                    "ヴァルグレン要塞の奥から『蒼炎の加護』の気配が漂う。",
                ],
                arc_number=10,
                index=510 + i,
                chapter_key=str(10 + i),
            )
            for i in range(1, 6)
        }

        def _responder(batch):
            out = []
            for item in batch:
                en = item.get("en", "")
                jp = item.get("jp", "")
                if en == "Divine Protection of Windward":
                    out.append({"id": item["id"], "keep": True, "cat": "abilities", "tr": "Rüzgaraltı İlahi Koruması", "confidence": "high"})
                elif en == "Valgren Citadel":
                    out.append({"id": item["id"], "keep": True, "cat": "locations", "tr": "Valgren Kalesi", "confidence": "high"})
                elif jp == "蒼炎の加護":
                    out.append({"id": item["id"], "keep": True, "cat": "abilities", "tr": "Mavi Alev İlahi Koruması", "confidence": "high"})
                elif jp == "ヴァルグレン要塞":
                    out.append({"id": item["id"], "keep": True, "cat": "locations", "tr": "Valgren Hisarı", "confidence": "high"})
                else:
                    out.append({"id": item["id"], "keep": False})
            return out

        fake_client = _FakeGeminiClient(_responder)
        wct_inc = _FakeWCTScraper(tocs=wct_tocs, chapters=wct_chapters)
        syo_inc = _FakeSyosetuScraper(arc_lists={10: syo_infos}, chapters=syo_chapters)

        mgr_inc = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (None, etag, True),
            wct_scraper_factory=lambda: wct_inc,
            syosetu_scraper_factory=lambda: syo_inc,
            gemini_client_factory=lambda api_mgr, lim: fake_client,
            clock=self._clock,
        )

        res = mgr_inc.sync_now(force=True)
        self.assertTrue(res.ran)
        self.assertFalse(res.baseline_initialized)
        self.assertEqual(res.scanned_wct_chapters, 5)
        self.assertEqual(res.scanned_syosetu_chapters, 5)
        self.assertEqual(wct_inc.fetched_chapters, [(10, k) for k in wct_keys])
        self.assertEqual(syo_inc.fetched_indices, [511, 512, 513, 514, 515])
        self.assertGreaterEqual(res.added_terms, 4)
        self.assertEqual(res.status.wct_cursor, {"arc": 10, "chapter_key": "14"})
        self.assertEqual(
            res.status.syosetu_cursor,
            {"arc": 10, "chapter_index": 515, "chapter_key": "15"},
        )

        glossary = self.session.get_glossary()
        self.assertEqual(glossary.user_custom_terms.get("Divine Protection of Windward"), "Rüzgaraltı İlahi Koruması")
        self.assertEqual(glossary.user_custom_terms.get("Valgren Citadel"), "Valgren Kalesi")
        self.assertEqual(glossary.user_custom_terms.get("蒼炎の加護"), "Mavi Alev İlahi Koruması")
        self.assertEqual(glossary.user_custom_terms.get("ヴァルグレン要塞"), "Valgren Hisarı")

    def test_cross_arc_progression(self):
        self.session.save_user_api_key("test-api-key-123")
        self.session.save_user_models(["gemini-2.5-flash"])

        # Initialize baseline at Arc 10 Ch 20 / idx 520
        mgr_init = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (None, etag, True),
            wct_scraper_factory=lambda: _FakeWCTScraper(tocs={10: {"20": "u20"}}, chapters={}),
            syosetu_scraper_factory=lambda: _FakeSyosetuScraper(
                arc_lists={10: [_FakeChapterInfo(520, 10, "20")]}, chapters={}
            ),
            clock=self._clock,
        )
        mgr_init.sync_now(force=True)

        # Now Arc 10 has Ch 21 AND Arc 11 has Ch 1, Ch 2
        wct = _FakeWCTScraper(
            tocs={
                10: {"20": "u20", "21": "u21"},
                11: {"1": "u11-1", "2": "u11-2"},
            },
            chapters={
                (10, "21"): _FakeChapter(paragraphs=["A quiet epilogue in Lupgana."]),
                (11, "1"): _FakeChapter(paragraphs=["Arc eleven opens quietly."]),
                (11, "2"): _FakeChapter(paragraphs=["Another quiet scene."]),
            },
        )
        syo = _FakeSyosetuScraper(
            arc_lists={
                10: [_FakeChapterInfo(520, 10, "20"), _FakeChapterInfo(521, 10, "21")],
                11: [_FakeChapterInfo(522, 11, "1"), _FakeChapterInfo(523, 11, "2")],
            },
            chapters={
                521: _FakeChapter(paragraphs=["静かな幕引きだった。"], arc_number=10, index=521),
                522: _FakeChapter(paragraphs=["新たな章が始まった。"], arc_number=11, index=522),
                523: _FakeChapter(paragraphs=["旅は続く。"], arc_number=11, index=523),
            },
        )

        mgr = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (None, etag, True),
            wct_scraper_factory=lambda: wct,
            syosetu_scraper_factory=lambda: syo,
            clock=self._clock,
        )
        res = mgr.sync_now(force=True)
        self.assertTrue(res.ran)
        self.assertEqual(res.scanned_wct_chapters, 3)
        self.assertEqual(res.scanned_syosetu_chapters, 3)
        self.assertEqual(wct.fetched_chapters, [(10, "21"), (11, "1"), (11, "2")])
        self.assertEqual(syo.fetched_indices, [521, 522, 523])
        self.assertEqual(res.status.wct_cursor, {"arc": 11, "chapter_key": "2"})
        self.assertEqual(
            res.status.syosetu_cursor,
            {"arc": 11, "chapter_index": 523, "chapter_key": "2"},
        )

    def test_mos_voice_sync_and_deterministic_bridges_zero_quota(self):
        # No API key -> zero-quota MoS voices & bridges must still apply!
        calls = []

        def _fetcher(etag):
            calls.append(etag)
            if etag == '"v1"':
                return None, '"v1"', True
            return _SAMPLE_MOS_HTML, '"v1"', False

        wct = _FakeWCTScraper(tocs={10: {"1": "u1"}}, chapters={})
        syo = _FakeSyosetuScraper(arc_lists={10: [_FakeChapterInfo(501, 10, "1")]}, chapters={})

        mgr = GlossarySyncManager(
            self.session,
            mos_fetcher=_fetcher,
            wct_scraper_factory=lambda: wct,
            syosetu_scraper_factory=lambda: syo,
            clock=self._clock,
        )
        res = mgr.sync_now(force=True)
        self.assertTrue(res.ran)
        self.assertEqual(res.updated_voices, 1)
        self.assertTrue(mgr.user_voices_path.is_file())
        self.assertIn("Zarestia Kararagi", build_character_voice_context("Zarestia Kararagi laughed softly."))

        # Deterministic bridges added: 剣聖 -> Kılıç Azizi and Crimson Lapis Castle -> Kızıl Lacivert Kale
        glossary = self.session.get_glossary()
        self.assertEqual(glossary.user_custom_terms.get("剣聖"), "Kılıç Azizi")
        self.assertEqual(glossary.user_custom_terms.get("Crimson Lapis Castle"), "Kızıl Lacivert Kale")
        self.assertEqual(res.added_terms, 2)
        self.assertIn("API anahtarı tanımlı olmadığı için", res.skipped_ai_reason)

        # Second sync with ETag 304 -> skips re-parsing MoS
        res2 = mgr.sync_now(force=True)
        self.assertTrue(res2.ran)
        self.assertEqual(calls, ["", '"v1"'])
        self.assertEqual(res2.updated_voices, 0)

    def test_ai_conflict_resolution_and_mos_missing(self):
        self.session.save_user_api_key("test-api-key-123")
        self.session.save_user_models(["gemini-2.5-flash"])

        def _responder(batch):
            out = []
            for item in batch:
                if item["type"] == "conflict" and item["en"] == "Stargazer":
                    out.append({
                        "id": item["id"],
                        "keep": True,
                        "cat": "terms",
                        "tr": "Yıldız Gözlemcisi",
                        "confidence": "high",
                    })
                elif item["type"] == "mos_missing" and item["en"] == "Black Serpent Venom":
                    out.append({
                        "id": item["id"],
                        "keep": True,
                        "cat": "abilities",
                        "tr": "Kara Yılan Zehri",
                        "confidence": "high",
                    })
            return out

        fake_client = _FakeGeminiClient(_responder)
        mgr = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (_SAMPLE_MOS_HTML, '"v2"', False),
            wct_scraper_factory=lambda: _FakeWCTScraper(tocs={10: {"1": "u1"}}, chapters={}),
            syosetu_scraper_factory=lambda: _FakeSyosetuScraper(
                arc_lists={10: [_FakeChapterInfo(501, 10, "1")]}, chapters={}
            ),
            gemini_client_factory=lambda api_mgr, lim: fake_client,
            clock=self._clock,
        )
        res = mgr.sync_now(force=True)
        self.assertTrue(res.ran)
        self.assertEqual(res.resolved_conflicts, 1)
        self.assertEqual(len(fake_client.calls), 1)

        glossary = self.session.get_glossary()
        # Both JP and EN now share the single canonical Turkish translation
        self.assertEqual(glossary.user_custom_terms.get("星詠み"), "Yıldız Gözlemcisi")
        self.assertEqual(glossary.user_custom_terms.get("Stargazer"), "Yıldız Gözlemcisi")
        # Missing MoS pair added for both JP and EN
        self.assertEqual(glossary.user_custom_terms.get("黒蛇の毒"), "Kara Yılan Zehri")
        self.assertEqual(glossary.user_custom_terms.get("Black Serpent Venom"), "Kara Yılan Zehri")

    def test_missing_api_key_preserves_unvetted_cursors_until_key_added(self):
        # Baseline init without API key
        mgr_base = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (None, etag, True),
            wct_scraper_factory=lambda: _FakeWCTScraper(tocs={10: {"1": "u1"}}, chapters={}),
            syosetu_scraper_factory=lambda: _FakeSyosetuScraper(
                arc_lists={10: [_FakeChapterInfo(501, 10, "1")]}, chapters={}
            ),
            clock=self._clock,
        )
        res_base = mgr_base.sync_now(force=True)
        self.assertEqual(res_base.status.wct_cursor, {"arc": 10, "chapter_key": "1"})
        self.assertEqual(res_base.status.syosetu_cursor, {"arc": 10, "chapter_index": 501, "chapter_key": "1"})

        # New chapters arrive while API key is still missing
        wct_new = _FakeWCTScraper(
            tocs={10: {"1": "u1", "2": "u2"}},
            chapters={
                (10, "2"): _FakeChapter(
                    paragraphs=[
                        "They entered Obsidian Spire together.",
                        "Obsidian Spire loomed over the desert.",
                    ]
                )
            },
        )
        syo_new = _FakeSyosetuScraper(
            arc_lists={10: [_FakeChapterInfo(501, 10, "1"), _FakeChapterInfo(502, 10, "2")]},
            chapters={
                502: _FakeChapter(
                    paragraphs=[
                        "黒曜の監視塔が砂漠に聳えていた。",
                        "黒曜の監視塔へ急ぐ。",
                    ]
                )
            },
        )

        mgr_no_key = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (None, etag, True),
            wct_scraper_factory=lambda: wct_new,
            syosetu_scraper_factory=lambda: syo_new,
            clock=self._clock,
        )
        res_no_key = mgr_no_key.sync_now(force=True)
        self.assertTrue(res_no_key.ran)
        self.assertEqual(res_no_key.scanned_wct_chapters, 1)
        self.assertEqual(res_no_key.scanned_syosetu_chapters, 1)
        self.assertIn("API anahtarı", res_no_key.skipped_ai_reason)
        # Cursors MUST NOT advance because chapters were not vetted by AI!
        self.assertEqual(res_no_key.status.wct_cursor, {"arc": 10, "chapter_key": "1"})
        self.assertEqual(res_no_key.status.syosetu_cursor, {"arc": 10, "chapter_index": 501, "chapter_key": "1"})

        # Now user adds an API key -> same chapters get vetted and cursors advance
        self.session.save_user_api_key("valid-key-999")
        self.session.save_user_models(["gemini-2.5-flash"])
        fake_client = _FakeGeminiClient(
            lambda batch: [
                {
                    "id": item["id"],
                    "keep": True,
                    "cat": "locations",
                    "tr": "Obsidyen Kule" if item.get("en") else "Obsidyen Gözetleme Kulesi",
                    "confidence": "high",
                }
                for item in batch
            ]
        )
        mgr_with_key = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (None, etag, True),
            wct_scraper_factory=lambda: wct_new,
            syosetu_scraper_factory=lambda: syo_new,
            gemini_client_factory=lambda api_mgr, lim: fake_client,
            clock=self._clock,
        )
        res_with_key = mgr_with_key.sync_now(force=True)
        self.assertTrue(res_with_key.ran)
        self.assertEqual(res_with_key.skipped_ai_reason, "")
        self.assertEqual(res_with_key.status.wct_cursor, {"arc": 10, "chapter_key": "2"})
        self.assertEqual(res_with_key.status.syosetu_cursor, {"arc": 10, "chapter_index": 502, "chapter_key": "2"})
        self.assertGreaterEqual(res_with_key.added_terms, 2)

    def test_partial_network_failure_resilience(self):
        # Syosetu times out, but MoS and WCT still succeed and persist!
        wct = _FakeWCTScraper(tocs={10: {"1": "u1", "2": "u2"}}, chapters={})
        syo = _FakeSyosetuScraper(arc_lists={}, chapters={}, fail_all=True)

        mgr = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (_SAMPLE_MOS_HTML, '"v3"', False),
            wct_scraper_factory=lambda: wct,
            syosetu_scraper_factory=lambda: syo,
            clock=self._clock,
        )
        res = mgr.sync_now(force=True)
        self.assertTrue(res.ran)
        self.assertEqual(res.updated_voices, 1)
        self.assertEqual(res.added_terms, 2)  # deterministic MoS bridges
        self.assertEqual(res.status.wct_cursor, {"arc": 10, "chapter_key": "2"})
        self.assertIsNone(res.status.syosetu_cursor)

    def test_concurrent_sync_guard(self):
        mgr = GlossarySyncManager(
            self.session,
            mos_fetcher=lambda etag: (None, etag, True),
            wct_scraper_factory=lambda: _FakeWCTScraper(tocs={10: {"1": "u1"}}, chapters={}),
            syosetu_scraper_factory=lambda: _FakeSyosetuScraper(arc_lists={10: [_FakeChapterInfo(501, 10, "1")]}, chapters={}),
            clock=self._clock,
        )
        mgr._run_lock.acquire()
        try:
            res = mgr.sync_now(force=True)
            self.assertFalse(res.ran)
            self.assertIn("zaten sürüyor", res.summary_text)
        finally:
            mgr._run_lock.release()


if __name__ == "__main__":
    unittest.main()

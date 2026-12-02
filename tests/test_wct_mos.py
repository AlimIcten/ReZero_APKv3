"""Unit tests for the WCT Manual of Style HTML parser and glossary comparator."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib import error as urllib_error

from src.wct_mos import (
    CharacterVoiceEntry,
    build_character_voices_payload,
    fetch_wct_mos_html,
)
from tools.sync_wct_mos import (
    MoSEntry,
    compare_mos_with_glossary,
    export_character_voices_json,
    parse_wct_character_index,
    parse_wct_mos_html,
)

_SAMPLE_MOS_HTML = """
<html><body>
<h1>Glossary</h1>
<h2>Terms</h2>
<h3>Abilities</h3>
<h3>Magics</h3>
<table>
  <tr><td>Japanese</td><td>English TL</td><td>Notes</td></tr>
  <tr><td>コル・レオニス</td><td>Cor Leonis</td><td>Subaru's Authority</td></tr>
  <tr><td>シャマク</td><td>Shamak</td><td></td></tr>
</table>
<h3>Titles</h3>
<table>
  <tr><td>Japanese</td><td>English translation</td><td>Used for</td><td>Notes</td></tr>
  <tr><td>大賢人</td><td>Great Sage</td><td>Flugel</td><td>Used exclusively by Shaula</td></tr>
  <tr><td>魔獣</td><td>Witchbeast</td><td></td><td></td></tr>
</table>
<h2>Locations</h2>
<h3>Lugunica</h3>
<table>
  <tr><td>Japanese</td><td>English TL</td></tr>
  <tr><td>エリオール大森林</td><td>Great Forest of Elior</td></tr>
</table>
</body></html>
"""


class WCTManualOfStyleTests(unittest.TestCase):
    def test_parse_wct_mos_html_extracts_sections_categories_and_notes(self):
        entries = parse_wct_mos_html(_SAMPLE_MOS_HTML)
        self.assertEqual(len(entries), 5)
        by_en = {e.en: e for e in entries}
        self.assertEqual(by_en["Cor Leonis"].category, "abilities")
        self.assertEqual(by_en["Cor Leonis"].jp, "コル・レオニス")
        self.assertEqual(by_en["Great Sage"].category, "terms")
        self.assertEqual(by_en["Great Sage"].used_for, "Flugel")
        self.assertIn("Shaula", by_en["Great Sage"].notes)
        self.assertEqual(by_en["Great Forest of Elior"].category, "locations")

    def test_compare_classifies_matches_conflicts_bridges_and_missing(self):
        entries = parse_wct_mos_html(_SAMPLE_MOS_HTML)
        glossary = {
            "characters": {},
            "locations": {"エリオール大森林": "Elior Büyük Ormanı"},
            "abilities": {"Cor Leonis": "Cor Leonis", "シャマク": "Shamak", "Shamak": "Shamak"},
            "terms": {"魔獣": "Büyülü Canavar", "Witchbeast": "Cadı Canavarı"},
            "honorifics": {},
        }
        report = compare_mos_with_glossary(entries, glossary)
        self.assertEqual(report["matched_both_count"], 1)  # Shamak
        self.assertEqual(report["conflicts_count"], 1)  # 魔獣 vs Witchbeast
        self.assertEqual(report["bridge_add_jp_count"], 1)  # コル・レオニス (kept whole, not split on ・)
        self.assertEqual(report["bridge_add_jp"][0]["add_key"], "コル・レオニス")
        self.assertEqual(report["bridge_add_en_count"], 1)  # Great Forest of Elior
        self.assertEqual(report["missing_both_count"], 1)  # Great Sage

    def test_parse_character_index_filters_placeholders_and_loads_into_runtime(self):
        sample_char_html = """
        <html><body>
        <h1>Character Index</h1>
        <h2>Lugunica</h2>
        <h3>Emilia Camp</h3>
        <h4>Annerose Miload</h4>
        <p>Name in Japanese: アンネローゼ・ミロード</p>
        <p>English speech quirks:</p>
        <li>No contractions</li>
        <li>Polite and formal speech</li>
        <p>Notes:</p>
        <li>Refers to Emilia with Emilly</li>
        <h4>Placeholder Guy (WIP)</h4>
        <p>English speech quirks:</p>
        <li>X</li>
        <li>Y</li>
        </body></html>
        """
        parsed = parse_wct_character_index(sample_char_html)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0].name, "Annerose Miload")
        self.assertIn("Annerose", parsed[0].triggers)
        self.assertIn("アンネローゼ", parsed[0].triggers)
        self.assertIn("Polite and formal speech", parsed[0].note)

        # Verify runtime character_voices loads >100 total profiles and matches WCT characters
        from src.character_voices import ALL_CHARACTER_VOICE_PROFILES, build_character_voice_context
        self.assertGreater(len(ALL_CHARACTER_VOICE_PROFILES), 100)
        ctx = build_character_voice_context("Annerose smiled politely and spoke to Berstetz.")
        self.assertIn("Annerose Miload:", ctx)
        self.assertIn("Berstetz Fondalfon:", ctx)
        # Curated Turkish profile for Subaru must remain primary (not overwritten by English MoS)
        ctx_subaru = build_character_voice_context("Subaru chuckled.")
        self.assertIn("Modern, samimi", ctx_subaru)

    def test_fetch_wct_mos_html_handles_304_not_modified_and_etag(self):
        captured_requests = []

        def fake_urlopen_304(req, timeout=20.0, context=None):
            captured_requests.append(req)
            raise urllib_error.HTTPError(
                url=req.full_url,
                code=304,
                msg="Not Modified",
                hdrs={},
                fp=io.BytesIO(b""),
            )

        with mock.patch("src.wct_mos.urllib_request.urlopen", side_effect=fake_urlopen_304):
            html_text, resp_etag, not_modified = fetch_wct_mos_html(
                url="https://example.test/mos",
                etag='"etag-123"',
            )
        self.assertIsNone(html_text)
        self.assertEqual(resp_etag, '"etag-123"')
        self.assertTrue(not_modified)
        self.assertEqual(captured_requests[0].get_header("If-none-match"), '"etag-123"')

        class _FakeResp:
            headers = {"ETag": '"etag-456"'}

            def read(self):
                return b"<html><body>OK</body></html>"

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        with mock.patch("src.wct_mos.urllib_request.urlopen", return_value=_FakeResp()):
            html_text, resp_etag, not_modified = fetch_wct_mos_html(
                url="https://example.test/mos",
                etag='"etag-123"',
            )
        self.assertEqual(html_text, "<html><body>OK</body></html>")
        self.assertEqual(resp_etag, '"etag-456"')
        self.assertFalse(not_modified)

    def test_export_character_voices_json_writes_atomically_and_cleans_temp_on_error(self):
        entries = [
            CharacterVoiceEntry(
                name="Zeta",
                triggers=("Zeta",),
                note="Zeta: Calm and terse.",
                group="Test Group",
                jp_name="ゼータ",
            ),
            CharacterVoiceEntry(
                name="Alpha",
                triggers=("Alpha", "アルファ"),
                note="Alpha: Formal tone.",
                group="Test Group",
                jp_name="アルファ",
            ),
        ]
        expected_payload = build_character_voices_payload(entries)
        self.assertEqual([c["name"] for c in expected_payload["characters"]], ["Alpha", "Zeta"])

        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / "user_character_voices.json"
            payload = export_character_voices_json(entries, dest)
            self.assertEqual(payload, expected_payload)
            self.assertTrue(dest.is_file())
            self.assertEqual(json.loads(dest.read_text(encoding="utf-8")), expected_payload)
            # No leftover temp files in destination directory
            self.assertEqual(list(Path(tmpdir).iterdir()), [dest])

            # Simulate atomic replace failure and verify temp file cleanup + original file intact
            with mock.patch("src.wct_mos.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    export_character_voices_json(entries[:1], dest)
            self.assertEqual(list(Path(tmpdir).iterdir()), [dest])
            self.assertEqual(json.loads(dest.read_text(encoding="utf-8")), expected_payload)

    def test_reload_character_voices_overlays_user_json_without_overriding_curated(self):
        from src import character_voices

        baseline_count = character_voices.reload_character_voices(None)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                user_json = Path(tmpdir) / character_voices.USER_VOICES_FILENAME
                entries = [
                    # Attempt to override curated Turkish profiles (must be ignored)
                    CharacterVoiceEntry(
                        name="Subaru",
                        triggers=("Subaru", "Barusu"),
                        note="Subaru: OVERRIDDEN ENGLISH NOTE",
                    ),
                    CharacterVoiceEntry(
                        name="Emilia",
                        triggers=("Emilia",),
                        note="Emilia: OVERRIDDEN ENGLISH NOTE",
                    ),
                    # Override a non-curated bundled character (user JSON wins over bundled JSON)
                    CharacterVoiceEntry(
                        name="Annerose Miload",
                        triggers=("Annerose Miload", "Annerose", "アンネローゼ"),
                        note="Annerose Miload: User-synced aristocratic voice.",
                    ),
                    # Add a brand new character dynamically
                    CharacterVoiceEntry(
                        name="Valgren Testchar",
                        triggers=("Valgren", "ヴァルグレン"),
                        note="Valgren Testchar: Booming ancient dragon tone.",
                    ),
                ]
                export_character_voices_json(entries, user_json)

                new_count = character_voices.reload_character_voices(user_json)
                self.assertEqual(new_count, baseline_count + 1)
                self.assertEqual(character_voices._ACTIVE_USER_VOICES_PATH, user_json)

                ctx = character_voices.build_character_voice_context(
                    "Subaru and Emilia met Valgren alongside Annerose."
                )
                # Curated Turkish profiles remain primary
                self.assertIn("Modern, samimi", ctx)
                self.assertIn("Nazik, yumuşak", ctx)
                self.assertNotIn("OVERRIDDEN ENGLISH NOTE", ctx)
                # User JSON overrides bundled JSON and adds new characters
                self.assertIn("Annerose Miload: User-synced aristocratic voice.", ctx)
                self.assertIn("Valgren Testchar: Booming ancient dragon tone.", ctx)
        finally:
            restored_count = character_voices.reload_character_voices(None)
            self.assertEqual(restored_count, baseline_count)
            self.assertIsNone(character_voices._ACTIVE_USER_VOICES_PATH)


if __name__ == "__main__":
    unittest.main()

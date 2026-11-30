"""Unit tests for the WCT Manual of Style HTML parser and glossary comparator."""

import unittest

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


if __name__ == "__main__":
    unittest.main()

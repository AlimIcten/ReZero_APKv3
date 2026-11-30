"""Unit tests for the WCT Manual of Style HTML parser and glossary comparator."""

import unittest

from tools.sync_wct_mos import (
    MoSEntry,
    compare_mos_with_glossary,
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


if __name__ == "__main__":
    unittest.main()

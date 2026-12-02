#!/usr/bin/env python3
"""Parse and audit Witch Cult Translations' public Manual of Style against glossary.json.

Usage:
    .buildenv/bin/python tools/sync_wct_mos.py --report /tmp/emt-wct-mos.json
    .buildenv/bin/python tools/sync_wct_mos.py --html-file /tmp/mos.html --report /tmp/emt-wct-mos.json
    .buildenv/bin/python tools/sync_wct_mos.py --sync-voices --report /tmp/emt-wct-mos.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import List, Optional

os.environ.setdefault("KIVY_NO_ARGS", "1")
os.environ.setdefault("KIVY_NO_CONSOLELOG", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.wct_mos import (
    CharacterVoiceEntry,
    MoSEntry,
    WCT_MOS_URL,
    build_character_voices_payload,
    compare_mos_with_glossary,
    export_character_voices_json,
    fetch_wct_mos_html,
    parse_wct_character_index,
    parse_wct_mos_html,
)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Audit WCT Manual of Style against glossary.json and sync character voices")
    parser.add_argument("--html-file", type=Path, default=None, help="Read saved MoS HTML instead of fetching")
    parser.add_argument("--glossary", type=Path, default=ROOT / "glossary.json")
    parser.add_argument("--voices-out", type=Path, default=ROOT / "character_voices.json")
    parser.add_argument("--sync-voices", action="store_true", help="Export WCT Character Index profiles into character_voices.json")
    parser.add_argument("--report", type=Path, default=None, help="Write JSON comparison report to path")
    args = parser.parse_args(argv)

    if args.html_file is not None:
        raw_html = args.html_file.read_text(encoding="utf-8", errors="replace")
    else:
        fetched_html, _etag, _not_modified = fetch_wct_mos_html()
        raw_html = fetched_html or ""

    entries = parse_wct_mos_html(raw_html)
    glossary = json.loads(args.glossary.read_text(encoding="utf-8"))
    report = compare_mos_with_glossary(entries, glossary)

    if args.sync_voices:
        voices = parse_wct_character_index(raw_html)
        export_character_voices_json(voices, args.voices_out)
        report["synced_character_voices"] = len(voices)

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {k: v for k, v in report.items() if not isinstance(v, list)}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


__all__ = [
    "WCT_MOS_URL",
    "MoSEntry",
    "CharacterVoiceEntry",
    "fetch_wct_mos_html",
    "parse_wct_mos_html",
    "parse_wct_character_index",
    "compare_mos_with_glossary",
    "build_character_voices_payload",
    "export_character_voices_json",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Parse and audit Witch Cult Translations' public Manual of Style against glossary.json.

Usage:
    .buildenv/bin/python tools/sync_wct_mos.py --report /tmp/emt-wct-mos.json
    .buildenv/bin/python tools/sync_wct_mos.py --html-file /tmp/mos.html --report /tmp/emt-wct-mos.json
    .buildenv/bin/python tools/sync_wct_mos.py --apply-bridge --dry-run
"""

from __future__ import annotations

import argparse
import html as html_mod
import json
import os
import re
import sys

os.environ.setdefault("KIVY_NO_ARGS", "1")
os.environ.setdefault("KIVY_NO_CONSOLELOG", "1")
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib import request as urllib_request

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.tls import create_verified_context

WCT_MOS_URL = (
    "https://docs.google.com/document/d/e/"
    "2PACX-1vTdk5zfpajh-8Gir4dale6WOFauq9xucmRA0jUDvv63TRDXMe6-e7fc6DLJOiaY6w/pub"
)

_TOKEN_RE = re.compile(r"<(h[1-3]|table)\b[^>]*>.*?</\1>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_ROW_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.S | re.I)
_WS_RE = re.compile(r"\s+")
_JP_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")

_GLOSSARY_CATS = ("characters", "locations", "abilities", "terms", "honorifics")


@dataclass(frozen=True)
class MoSEntry:
    section: str
    subsection: str
    category: str
    jp: str
    en: str
    used_for: str = ""
    notes: str = ""


def _clean_html_text(raw: str) -> str:
    # Preserve line breaks from <br> / </p> as separator before collapsing whitespace.
    text = re.sub(r"<br\s*/?>|</p>", " / ", raw, flags=re.I)
    text = html_mod.unescape(_TAG_RE.sub("", text))
    text = _WS_RE.sub(" ", text).strip()
    text = re.sub(r"^(?:\s*/\s*)+|(?:\s*/\s*)+$", "", text).strip()
    return text


def _map_category(section: str, subsection: str) -> str:
    sec = section.lower()
    sub = subsection.lower()
    if sec == "locations" or sub in ("lugunica", "vollachia", "kararagi", "gusteko") and sec == "locations":
        return "locations"
    if sub in ("magics", "authorities", "divine protections"):
        return "abilities"
    if sub == "honorifics":
        return "honorifics"
    if sec in ("lugunica", "vollachia", "kararagi", "gusteko", "witch shit idk") or sub == "nicknames & monikers":
        return "characters"
    return "terms"


def _split_variants(text: str) -> List[str]:
    """Split comma/slash separated glossary variants while keeping parenthetical notes intact."""
    if not text:
        return []
    # Strip trailing parenthetical explanations like "(lit. ...)"
    cleaned = re.sub(r"\s*\([^)]*\)\s*", " ", text).strip()
    parts = re.split(r"[,、/]|(?:\s+or\s+)", cleaned)
    out = []
    for part in parts:
        p = part.strip(" \"'“”‘’『』「」[]")
        if p and len(p) >= 2 and p.lower() not in ("n/a", "none", "tbd", "-"):
            out.append(p)
    return list(dict.fromkeys(out))


def parse_wct_mos_html(raw_html: str) -> List[MoSEntry]:
    """Extract all structured JP/EN glossary table entries from the published WCT MoS HTML."""
    entries: List[MoSEntry] = []
    h1 = ""
    h2 = ""
    h3 = ""

    for match in _TOKEN_RE.finditer(raw_html):
        tag = match.group(1).lower()
        chunk = match.group(0)
        if tag == "h1":
            h1 = _clean_html_text(chunk)
            h2 = ""
            h3 = ""
            continue
        if tag == "h2":
            h2 = _clean_html_text(chunk)
            h3 = ""
            continue
        if tag == "h3":
            h3 = _clean_html_text(chunk)
            continue
        if tag != "table":
            continue

        # Skip formatting/backup tables outside Glossary & Character Index.
        if h1.lower() not in ("glossary", "character index") and "copypaste" in h2.lower():
            continue

        rows = _ROW_RE.findall(chunk)
        if len(rows) < 2:
            continue
        headers = [_clean_html_text(c).lower() for c in _CELL_RE.findall(rows[0])]
        if not headers:
            continue

        jp_idx = next((i for i, h in enumerate(headers) if "japanese" in h or h == "jp"), None)
        en_idx = next((i for i, h in enumerate(headers) if "english" in h or "tl" in h), None)
        if jp_idx is None or en_idx is None:
            continue
        used_idx = next((i for i, h in enumerate(headers) if "used" in h or "character" in h), None)
        notes_idx = next((i for i, h in enumerate(headers) if "note" in h), None)

        cat = _map_category(h2, h3)
        for row_html in rows[1:]:
            cells = [_clean_html_text(c) for c in _CELL_RE.findall(row_html)]
            if len(cells) <= max(jp_idx, en_idx):
                continue
            jp = cells[jp_idx].strip()
            en = cells[en_idx].strip()
            if not jp and not en:
                continue
            used_for = cells[used_idx].strip() if (used_idx is not None and used_idx < len(cells)) else ""
            notes = cells[notes_idx].strip() if (notes_idx is not None and notes_idx < len(cells)) else ""
            entries.append(
                MoSEntry(
                    section=h2 or h1,
                    subsection=h3 or h2 or h1,
                    category=cat,
                    jp=jp,
                    en=en,
                    used_for=used_for,
                    notes=notes,
                )
            )
    return entries


def fetch_wct_mos_html(url: str = WCT_MOS_URL, timeout: float = 20.0) -> str:
    req = urllib_request.Request(url, headers={"User-Agent": "EMT-Translator/MoS-Sync"})
    ctx = create_verified_context()
    with urllib_request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _index_glossary(glossary: Dict[str, Dict[str, str]]) -> Tuple[Dict[str, Tuple[str, str, str]], Dict[str, Tuple[str, str, str]]]:
    """Return (exact_map, lower_map) mapping source_term -> (category, exact_key, tr_value)."""
    exact: Dict[str, Tuple[str, str, str]] = {}
    lower: Dict[str, Tuple[str, str, str]] = {}
    for cat in _GLOSSARY_CATS:
        bucket = glossary.get(cat, {})
        if not isinstance(bucket, dict):
            continue
        for k, v in bucket.items():
            exact[k] = (cat, k, str(v))
            lower[k.lower()] = (cat, k, str(v))
    return exact, lower


def compare_mos_with_glossary(entries: List[MoSEntry], glossary: Dict[str, Dict[str, str]]) -> Dict[str, object]:
    """Compare MoS entries against glossary.json and classify bridges, conflicts, and missing pairs."""
    exact_map, lower_map = _index_glossary(glossary)

    matched_both = []
    conflicts = []
    bridge_add_jp = []
    bridge_add_en = []
    missing_both = []

    for entry in entries:
        jp_variants = _split_variants(entry.jp) if _JP_CHAR_RE.search(entry.jp) else []
        en_variants = _split_variants(entry.en)

        jp_hits = [exact_map[v] for v in jp_variants if v in exact_map]
        en_hits = [lower_map[v.lower()] for v in en_variants if v.lower() in lower_map]

        if jp_hits and en_hits:
            jp_tr = jp_hits[0][2]
            en_tr = en_hits[0][2]
            if jp_tr.strip().lower() != en_tr.strip().lower():
                conflicts.append({
                    "subsection": entry.subsection,
                    "jp": jp_hits[0][1],
                    "jp_tr": jp_tr,
                    "en": en_hits[0][1],
                    "en_tr": en_tr,
                    "notes": entry.notes,
                })
            else:
                matched_both.append(asdict(entry))
        elif en_hits and jp_variants:
            cat, en_key, tr_val = en_hits[0]
            for jp_v in jp_variants:
                if jp_v not in exact_map:
                    bridge_add_jp.append({
                        "category": cat,
                        "add_key": jp_v,
                        "tr": tr_val,
                        "from_key": en_key,
                        "subsection": entry.subsection,
                        "notes": entry.notes,
                    })
        elif jp_hits and en_variants:
            cat, jp_key, tr_val = jp_hits[0]
            for en_v in en_variants:
                if en_v.lower() not in lower_map:
                    bridge_add_en.append({
                        "category": cat,
                        "add_key": en_v,
                        "tr": tr_val,
                        "from_key": jp_key,
                        "subsection": entry.subsection,
                        "notes": entry.notes,
                    })
        else:
            missing_both.append(asdict(entry))

    return {
        "total_mos_entries": len(entries),
        "matched_both_count": len(matched_both),
        "conflicts_count": len(conflicts),
        "bridge_add_jp_count": len(bridge_add_jp),
        "bridge_add_en_count": len(bridge_add_en),
        "missing_both_count": len(missing_both),
        "conflicts": conflicts,
        "bridge_add_jp": bridge_add_jp,
        "bridge_add_en": bridge_add_en,
        "missing_both": missing_both,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Audit WCT Manual of Style against glossary.json")
    parser.add_argument("--html-file", type=Path, default=None, help="Read saved MoS HTML instead of fetching")
    parser.add_argument("--glossary", type=Path, default=ROOT / "glossary.json")
    parser.add_argument("--report", type=Path, default=None, help="Write JSON comparison report to path")
    args = parser.parse_args(argv)

    raw_html = (
        args.html_file.read_text(encoding="utf-8", errors="replace")
        if args.html_file is not None
        else fetch_wct_mos_html()
    )
    entries = parse_wct_mos_html(raw_html)
    glossary = json.loads(args.glossary.read_text(encoding="utf-8"))
    report = compare_mos_with_glossary(entries, glossary)

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {k: v for k, v in report.items() if not isinstance(v, list)}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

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


@dataclass(frozen=True)
class CharacterVoiceEntry:
    name: str
    triggers: Tuple[str, ...]
    note: str
    group: str = ""
    jp_name: str = ""


_H4_RE = re.compile(r"<h4\b[^>]*>(.*?)</h4>", re.S | re.I)
_BLOCK_LINE_RE = re.compile(r"<(?:p|li)\b[^>]*>(.*?)</(?:p|li)>", re.S | re.I)
_NON_NAME_TRIGGERS = frozenset({
    "the", "and", "old", "man", "boy", "girl", "king", "queen", "lord", "lady",
    "sir", "mad", "red", "blue", "black", "white", "big", "little", "great",
    "witch", "dragon", "spirit", "knight", "emperor", "general", "copy", "copies",
    "wip", "arc", "none", "unknown", "other", "others", "unnamed", "chief",
    "captain", "master", "child", "father", "mother", "sister", "brother",
})
_NOISE_QUIRK_PREFIXES = (
    "first person pronoun",
    "second person pronoun",
    "third person pronoun",
    "japanese speech quirks",
    "english speech quirks",
    "name in japanese",
    "notes",
    "tbd",
    "wip",
    "n/a",
)


def _clean_character_title(raw: str) -> str:
    txt = _clean_html_text(raw)
    # Remove trailing (WIP), (Arc 7), (Copy/ies) annotations for canonical name
    txt = re.sub(r"\s*\((?:WIP|Arc\s*\d+[^)]*|Copy/ies)\)\s*", " ", txt, flags=re.I)
    txt = _WS_RE.sub(" ", txt).strip(" /-–—")
    return txt


def _build_character_triggers(name: str, jp_name: str) -> Tuple[str, ...]:
    triggers: List[str] = []
    # Split slash-separated aliases like "Louis Arneb / Spica"
    for alias in re.split(r"\s*/\s*", name):
        clean_alias = re.sub(r"\s*\([^)]*\)\s*", " ", alias).strip(" \"'“”")
        if len(clean_alias) >= 3 and clean_alias.lower() not in _NON_NAME_TRIGGERS:
            triggers.append(clean_alias)
        # Add first name if distinctive enough (>= 4 chars)
        parts = [p.strip(".,\"'“”") for p in clean_alias.split() if p.strip(".,\"'“”")]
        if len(parts) >= 2:
            first = parts[0]
            if len(first) >= 4 and first.lower() not in _NON_NAME_TRIGGERS:
                triggers.append(first)
            # For Japanese order like "Natsuki Subaru", also consider second token
            last = parts[-1]
            if len(last) >= 4 and last.lower() not in _NON_NAME_TRIGGERS and first.lower() in ("natsuki", "karsten", "astrea", "mathers"):
                triggers.append(last)

    if jp_name:
        clean_jp = re.sub(r"\s*\([^)]*\)\s*", " ", jp_name).strip()
        for jp_alias in re.split(r"[,、/]", clean_jp):
            jp_a = jp_alias.strip(" \"'“”『』「」")
            if len(jp_a) >= 2 and _JP_CHAR_RE.search(jp_a):
                triggers.append(jp_a)
                if "・" in jp_a:
                    first_jp = jp_a.split("・", 1)[0].strip()
                    if len(first_jp) >= 3:
                        triggers.append(first_jp)

    return tuple(dict.fromkeys(triggers))


def parse_wct_character_index(raw_html: str) -> List[CharacterVoiceEntry]:
    """Parse all H4 character voice profiles from WCT Manual of Style's Character Index."""
    marker = raw_html.rfind("Character Index")
    if marker == -1:
        return []
    section_html = raw_html[marker:]

    entries: List[CharacterVoiceEntry] = []
    seen_names = set()

    # Track current h2/h3 group alongside h4 character blocks
    heading_re = re.compile(r"<(h[2-4])\b[^>]*>(.*?)</\1>", re.S | re.I)
    matches = list(heading_re.finditer(section_html))
    cur_h2 = ""
    cur_h3 = ""

    for idx, match in enumerate(matches):
        tag = match.group(1).lower()
        title = _clean_html_text(match.group(2))
        if tag == "h2":
            cur_h2 = title
            cur_h3 = ""
            continue
        if tag == "h3":
            cur_h3 = title
            continue
        if tag != "h4" or not title:
            continue

        canonical = _clean_character_title(title)
        if not canonical or canonical.lower() in seen_names:
            continue

        block_start = match.end()
        block_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(section_html)
        block_html = section_html[block_start:block_end]

        lines = []
        for raw_line in _BLOCK_LINE_RE.findall(block_html):
            clean = _clean_html_text(raw_line)
            if clean:
                lines.append(clean)

        jp_name = ""
        mode = ""
        jp_quirks: List[str] = []
        en_quirks: List[str] = []
        notes: List[str] = []

        for line in lines:
            low = line.lower().strip()
            if low.startswith("name in japanese:"):
                jp_name = line.split(":", 1)[1].strip()
                continue
            if low.startswith("japanese speech quirks"):
                mode = "jp"
                continue
            if low.startswith("english speech quirks"):
                mode = "en"
                continue
            if low.startswith("notes"):
                mode = "notes"
                rest = line.split(":", 1)[1].strip() if ":" in line else ""
                if rest:
                    notes.append(rest)
                continue

            # Skip empty template lines like 'Second person pronoun/s – “”' or placeholder X/Y
            if re.search(r'[–—-]\s*[“""]?\s*[”""]?$', line):
                continue
            if low in ("n/a", "none", "tbd", "wip", "-", "x", "y", "z", "?", "???") or len(line.strip(" .,-")) <= 2:
                continue

            if mode == "en":
                en_quirks.append(line)
            elif mode == "notes":
                notes.append(line)
            elif mode == "jp":
                # Keep pronoun/catchphrase lines that actually contain content
                if "pronoun" in low:
                    val = re.split(r"[–—:-]", line, maxsplit=1)[-1].strip(" “”\"'")
                    if val and _JP_CHAR_RE.search(val):
                        jp_quirks.append(f"{line.split('–')[0].strip()}: {val}")
                elif not low.startswith(_NOISE_QUIRK_PREFIXES):
                    jp_quirks.append(line)

        # Build concise, high-signal voice guideline (max ~220 chars)
        guidance_parts: List[str] = []
        for q in en_quirks[:4]:
            if len(q) <= 120:
                guidance_parts.append(q)
        for n in notes[:3]:
            if len(n) <= 120 and any(
                kw in n.lower()
                for kw in ("refer", "call", "speak", "speech", "polite", "formal", "rude", "archaic", "tone", "accent", "pronoun", "manner", "voice", "address")
            ):
                guidance_parts.append(n)
        if not guidance_parts and jp_quirks:
            guidance_parts.extend(jp_quirks[:2])

        if not guidance_parts:
            continue

        triggers = _build_character_triggers(canonical, jp_name)
        if not triggers:
            continue

        joined = "; ".join(dict.fromkeys(guidance_parts))
        if len(joined) > 220:
            joined = joined[:217].rstrip(" ;,") + "…"
        note_text = f"{canonical}: {joined}"

        seen_names.add(canonical.lower())
        entries.append(
            CharacterVoiceEntry(
                name=canonical,
                triggers=triggers,
                note=note_text,
                group=cur_h3 or cur_h2,
                jp_name=jp_name,
            )
        )
    return entries


def export_character_voices_json(entries: List[CharacterVoiceEntry], dest_path: Path) -> Dict[str, object]:
    """Write deterministic character_voices.json payload for runtime loading."""
    ordered = sorted(entries, key=lambda e: e.name.lower())
    payload = {
        "schema_version": 1,
        "source": "WCT Manual of Style (Character Index)",
        "characters": [
            {
                "name": e.name,
                "triggers": list(e.triggers),
                "note": e.note,
                "group": e.group,
                "jp_name": e.jp_name,
            }
            for e in ordered
        ],
    }
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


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
    parser = argparse.ArgumentParser(description="Audit WCT Manual of Style against glossary.json and sync character voices")
    parser.add_argument("--html-file", type=Path, default=None, help="Read saved MoS HTML instead of fetching")
    parser.add_argument("--glossary", type=Path, default=ROOT / "glossary.json")
    parser.add_argument("--voices-out", type=Path, default=ROOT / "character_voices.json")
    parser.add_argument("--sync-voices", action="store_true", help="Export WCT Character Index profiles into character_voices.json")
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


if __name__ == "__main__":
    raise SystemExit(main())

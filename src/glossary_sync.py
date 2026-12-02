"""App-embedded weekly & manual Glossary + Character Voice synchronization manager.

Synchronizes:
1. Witch Cult Translations Manual of Style (zero-quota):
   - Character Index -> atomic ``user_character_voices.json`` + live reload
   - Glossary tables -> deterministic single-language bridges, plus conflicts & missing pairs
2. Incremental new chapters from WCT (EN) and Syosetu (JP):
   - Baseline initialization on first run without back-scanning older arcs
   - Strictly forward cursor-based scanning (including cross-arc progression)
   - Self-contained EN/JP context-backed candidate extraction
3. Gemini AI decision & conflict resolution:
   - Vets new chapter candidates and resolves JP/EN MoS conflicts to a single canonical Turkish term
   - Gracefully skips AI step when no API key is configured, without advancing unvetted chapter cursors
"""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import threading
import time
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from .api_manager import APIKeyManager
from .chapter_identity import chapter_sort_key
from .character_voices import USER_VOICES_FILENAME, reload_character_voices
from .exceptions import APIBudgetError, APIHTTPError, RateLimitError, TranslationCancelledError
from .gemini_client import GeminiClient, extract_text
from .glossary import AUTO_STOPWORDS_EN, AUTO_STOPWORDS_JP, is_valid_glossary_term
from .logger import get_logger
from .scraper import SyosetuScraper, WCTScraper
from .state_file import StateFile
from .wct_mos import (
    WCT_MOS_URL,
    compare_mos_with_glossary,
    export_character_voices_json,
    fetch_wct_mos_html,
    parse_wct_character_index,
    parse_wct_mos_html,
)

DEFAULT_SYNC_INTERVAL_SECONDS = 7 * 24 * 3600
GLOSSARY_SYNC_STATE_SCHEMA = 1
STATE_FILENAME = "glossary_sync_state.json"
MAX_CHAPTERS_PER_SOURCE_PER_RUN = 25

_AI_BATCH_SIZE = 25
_MAX_AI_CHAPTER_CANDIDATES = 120
_GLOSSARY_CATS = ("characters", "locations", "abilities", "terms", "honorifics")

# Self-contained EN/JP chapter candidate extraction regexes (no tools/ imports)
_WCT_SPECIAL_RE = re.compile(
    r"(?<![A-Za-zÀ-ÖØ-öø-ÿ'\-’])\b((?:Divine Protection of|Authority of|Sin Archbishop of|Book of|Sword|Great|Sacred|"
    r"Imperial|Nine Divine|Prime|Star|Witch of|Dragon|Spirit|General|Emperor|Observer|"
    r"Stargazer|Shudrak|Shudraq|Vollachia|Vollachian|Kararagi|Lugunica|Lugunican|Gusteko|Gustekan|"
    r"House|Kingdom of|Empire of|City of|Order of|Knight of|Witch Cult|Dragonkin)"
    r"[A-Za-zÀ-ÖØ-öø-ÿ'\-]*(?:\s+(?:of|the|van|von|de|[A-Z][a-zÀ-ÖØ-öø-ÿ'\-]+)){0,4})\b"
)
_WCT_PROPER_MULTI_RE = re.compile(
    r"(?<![A-Za-zÀ-ÖØ-öø-ÿ'\-’])\b([A-Z][a-zÀ-ÖØ-öø-ÿ'’]{2,16}"
    r"(?:\s+(?:van|von|de|of|the|[A-Z][a-zÀ-ÖØ-öø-ÿ'’]{2,16})){1,3})\b"
)
_WCT_PROPER_SINGLE_RE = re.compile(r"(?<![A-Za-zÀ-ÖØ-öø-ÿ'\-’])\b([A-Z][a-zÀ-ÖØ-öø-ÿ]{3,16})\b(?![\-’'])")

_JP_BRACKET_RE = re.compile(r"『([^』]{2,14})』")
_JP_KATAKANA_RE = re.compile(r"[\u30a1-\u30faー・]{3,14}")
_JP_KANJI_DOMAIN_RE = re.compile(
    r"([\u30a1-\u30faー\u4e00-\u9fff]{1,8}の?(?:の加護|の権能|の大罪司教|の魔女|神将|剣聖|剣鬼|剣狼|陽剣|魔剣|聖女|魔女教|"
    r"騎士団|帝国|王国|公爵|伯爵|子爵|男爵|将軍|皇子|皇女|族長|族|教会|監視塔|要塞|城塞))"
)

_EXTRA_EN_STOPWORDS: Set[str] = {
    "that", "this", "these", "those", "there", "their", "they", "them", "then",
    "what", "when", "where", "which", "while", "whose", "whom", "with", "within",
    "without", "would", "could", "should", "might", "must", "shall", "will",
    "have", "been", "being", "were", "your", "ours", "hers", "himself", "herself",
    "itself", "themselves", "myself", "yourself", "someone", "anyone", "everyone",
    "nobody", "nothing", "something", "anything", "everything", "somewhere",
    "nowhere", "everywhere", "somehow", "anyhow", "anyway", "besides", "beyond",
    "despite", "except", "inside", "outside", "towards", "toward", "through",
    "throughout", "underneath", "against", "across", "along", "among", "around",
    "behind", "beneath", "beside", "between", "during", "following", "including",
    "regarding", "since", "until", "unless", "whereas", "whether", "though",
    "although", "because", "before", "after", "still", "never", "always", "often",
    "sometimes", "usually", "almost", "already", "enough", "quite", "rather",
    "really", "actually", "perhaps", "maybe", "suddenly", "finally", "meanwhile",
    "however", "therefore", "moreover", "furthermore", "otherwise", "instead",
    "indeed", "anyways", "well", "wait", "stop", "look", "listen", "come", "here",
    "yeah", "okay", "sure", "fine", "good", "great", "right", "wrong", "true",
    "false", "sorry", "please", "thank", "thanks", "hello", "goodbye", "hey",
    "translation", "translator", "proofreader", "editor", "edited", "translated",
    "previous", "chapter", "interlude", "prologue", "epilogue", "summary", "credit",
    "credits", "patreon", "discord", "twitter", "reddit", "support", "release",
    "witch", "cult", "translations", "english", "japanese", "turkish", "volume",
    "light", "novel", "web", "series", "author", "tappei", "nagatsuki",
}

_AI_SYSTEM_PROMPT = """Sen "Re:Zero kara Hajimeru Isekai Seikatsu" serisi konusunda uzman Baş Terminoloji Editörüsün.
Sana JSON dizisi halinde üç tür öğe verilebilir:
1. "type": "chapter_candidate" -> Yeni WCT (EN) veya Syosetu (JP) bölümlerinden bağlam cümleleriyle çıkarılmış aday terimler.
2. "type": "conflict" -> WCT Manual of Style'a göre aynı kavrama denk gelen JP ve EN anahtarlarının mevcut sözlükte farklı Türkçe karşılıkları var. Hem JP hem EN için TEK kanonik Türkçe karşılık ("tr") belirle.
3. "type": "mos_missing" -> WCT Manual of Style'da bulunan ancak mevcut sözlükte henüz yer almayan JP/EN terim çiftleri.

KESİN RET KURALLARI ("keep": false yap — şüphen varsa reddet):
- Sıradan günlük Japonca/İngilizce kelimeleri, fiilleri, sıfatları, zamirleri, cümle parçalarını ve genel kavramları ASLA kabul etme.
- Aday terim bağlamdaki daha uzun bir özel ismin yarım parçasıysa KESİNLİKLE "keep": false yap.
- Özel karakter isimlerini Türkçeleştirme, standart Romaji/İngilizce yazılışını koru.
- Türkçe karşılıkta ASLA Japonca karakter veya çevrilmemiş İngilizce unvan bırakma.
- Kanonik Re:Zero Türkçe terminolojisine sadık kal (İlahi Koruma, Otorite, Günah Başpiskoposu, İlahi General, Kılıç Azizi, Cadı Tarikatı, Büyülü Canavar, Metia vb.).

ÇIKTI FORMATI (YALNIZCA geçerli JSON nesnesi):
{"items": [{"id": 0, "keep": true, "cat": "characters|locations|abilities|terms", "tr": "...", "confidence": "high|medium|low"}]}
Reddedilenler için {"id": 1, "keep": false} yazabilir veya atlayabilirsin."""


@dataclass(frozen=True)
class GlossarySyncStatus:
    last_sync_at: float
    next_sync_at: float
    seconds_remaining: int
    is_due: bool
    countdown_text: str
    wct_cursor: Optional[Dict[str, object]]
    syosetu_cursor: Optional[Dict[str, object]]
    last_summary: Dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class GlossarySyncResult:
    ran: bool
    baseline_initialized: bool = False
    added_terms: int = 0
    resolved_conflicts: int = 0
    updated_voices: int = 0
    scanned_wct_chapters: int = 0
    scanned_syosetu_chapters: int = 0
    skipped_ai_reason: str = ""
    error: str = ""
    summary_text: str = ""
    status: Optional[GlossarySyncStatus] = None


def format_countdown(seconds_remaining: float, last_sync_at: float) -> str:
    """Format remaining time until next weekly glossary sync in Turkish."""
    if last_sync_at <= 0:
        return "İlk tarama bekliyor"
    if seconds_remaining <= 0:
        return "Şimdi hazır"
    secs = int(seconds_remaining)
    if secs >= 86400:
        days = secs // 86400
        hours = (secs % 86400) // 3600
        return f"{days}g {hours}s"
    if secs >= 3600:
        hours = secs // 3600
        mins = (secs % 3600) // 60
        return f"{hours}s {mins}dk"
    mins = secs // 60
    return f"{max(1, mins)}dk"


def _default_state() -> Dict[str, object]:
    return {
        "schema_version": GLOSSARY_SYNC_STATE_SCHEMA,
        "last_sync_at": 0.0,
        "mos_etag": "",
        "mos_hash": "",
        "wct_cursor": None,
        "syosetu_cursor": None,
        "last_summary": {},
    }


def _validate_state(data: object) -> None:
    if not isinstance(data, dict):
        raise ValueError("glossary_sync_state.json geçerli bir sözlük olmalı")
    version = data.get("schema_version")
    if type(version) is not int or version != GLOSSARY_SYNC_STATE_SCHEMA:
        raise ValueError(f"Desteklenmeyen glossary_sync_state şeması: {version}")
    last_sync = data.get("last_sync_at", 0.0)
    if not isinstance(last_sync, (int, float)) or isinstance(last_sync, bool) or last_sync < 0:
        raise ValueError("Geçersiz last_sync_at değeri")
    wct_cur = data.get("wct_cursor")
    if wct_cur is not None:
        if (
            not isinstance(wct_cur, dict)
            or type(wct_cur.get("arc")) is not int
            or not isinstance(wct_cur.get("chapter_key"), str)
            or not wct_cur["chapter_key"].strip()
        ):
            raise ValueError("Geçersiz wct_cursor")
    syo_cur = data.get("syosetu_cursor")
    if syo_cur is not None:
        if (
            not isinstance(syo_cur, dict)
            or type(syo_cur.get("arc")) is not int
            or type(syo_cur.get("chapter_index")) is not int
            or not isinstance(syo_cur.get("chapter_key"), str)
            or not syo_cur["chapter_key"].strip()
        ):
            raise ValueError("Geçersiz syosetu_cursor")
    last_summary = data.get("last_summary")
    if last_summary is not None and not isinstance(last_summary, dict):
        raise ValueError("Geçersiz last_summary")


def _extract_context_window(paragraph: str, term: str, radius: int = 85) -> str:
    text = (paragraph or "").strip()
    if not text:
        return ""
    pos = text.find(term)
    if pos < 0:
        pos = text.lower().find(term.lower())
    if pos < 0 or len(text) <= radius * 2:
        return text[:180]
    start = max(0, pos - radius)
    end = min(len(text), pos + len(term) + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end].strip()}{suffix}"


def _is_candidate_precheck_ok(term: str) -> bool:
    clean = term.strip()
    if not clean:
        return False
    low = clean.lower()
    if low in AUTO_STOPWORDS_EN or low in _EXTRA_EN_STOPWORDS:
        return False
    if clean in AUTO_STOPWORDS_JP:
        return False
    return is_valid_glossary_term(clean, "Geçerli", strict_auto=True)


def extract_wct_candidates_from_chapter(
    paragraphs: Sequence[str],
    existing_keys_lower: Set[str],
) -> Dict[str, Tuple[int, str, List[str], bool]]:
    """Extract (freq, default_cat, contexts, is_priority) from a WCT EN chapter."""
    counts: Counter = Counter()
    cats: Dict[str, str] = {}
    contexts: Dict[str, List[str]] = defaultdict(list)
    priority: Dict[str, bool] = {}

    def _record(raw_phrase: str, para: str, default_cat: str, is_priority: bool) -> None:
        phrase = raw_phrase.strip(" .,:;\"'“”‘’()[]")
        low_p = phrase.lower()
        if low_p.startswith(("the ", "a ", "an ", "in ", "on ", "of ")):
            phrase = phrase.split(" ", 1)[1].strip()
            low_p = phrase.lower()
        if not phrase or low_p in existing_keys_lower:
            return
        if not _is_candidate_precheck_ok(phrase):
            return
        counts[phrase] += 1
        cats.setdefault(phrase, default_cat)
        if is_priority:
            priority[phrase] = True
        if len(contexts[phrase]) < 3:
            win = _extract_context_window(para, phrase)
            if win and win not in contexts[phrase]:
                contexts[phrase].append(win)

    for para in paragraphs:
        if not para or len(para) < 8:
            continue
        for m in _WCT_SPECIAL_RE.findall(para):
            cat = "abilities" if ("Protection" in m or "Authority" in m) else "terms"
            _record(m, para, cat, True)
        for m in _WCT_PROPER_MULTI_RE.findall(para):
            _record(m, para, "terms", True)
        inner = para[1:] if len(para) > 1 else ""
        for match in _WCT_PROPER_SINGLE_RE.finditer(inner):
            start_pos = match.start()
            prev_slice = inner[max(0, start_pos - 3) : start_pos]
            if re.search(r'[.!?:"“『「\n]\s*$', prev_slice):
                continue
            _record(match.group(1), para, "characters", False)

    return {k: (cnt, cats[k], contexts[k], priority.get(k, False)) for k, cnt in counts.items()}


def extract_syosetu_candidates_from_chapter(
    paragraphs: Sequence[str],
    existing_keys_lower: Set[str],
) -> Dict[str, Tuple[int, str, List[str], bool]]:
    """Extract (freq, default_cat, contexts, is_priority) from a Syosetu JP chapter."""
    counts: Counter = Counter()
    cats: Dict[str, str] = {}
    contexts: Dict[str, List[str]] = defaultdict(list)
    priority: Dict[str, bool] = {}

    def _record(raw_term: str, para: str, default_cat: str, is_priority: bool) -> None:
        # Never strip trailing katakana prolongation mark 'ー' (e.g. オットー).
        term = raw_term.lstrip("・ー \u3000").rstrip("・ \u3000")
        if not term or term.lower() in existing_keys_lower:
            return
        if not _is_candidate_precheck_ok(term):
            return
        counts[term] += 1
        cats.setdefault(term, default_cat)
        if is_priority:
            priority[term] = True
        if len(contexts[term]) < 3:
            win = _extract_context_window(para, term)
            if win and win not in contexts[term]:
                contexts[term].append(win)

    for para in paragraphs:
        if not para or len(para) < 4:
            continue
        seen_in_para: Set[str] = set()
        for m in _JP_BRACKET_RE.findall(para):
            cat = "abilities" if ("加護" in m or "権能" in m or "剣" in m) else "terms"
            key = m.lstrip("・ー \u3000").rstrip("・ \u3000")
            if key and key not in seen_in_para:
                seen_in_para.add(key)
                _record(key, para, cat, True)
        for m in _JP_KANJI_DOMAIN_RE.findall(para):
            cat = "abilities" if ("加護" in m or "権能" in m) else (
                "locations" if m.endswith(("帝国", "王国", "監視塔", "要塞", "城塞")) else "terms"
            )
            key = m.lstrip("・ー \u3000").rstrip("・ \u3000")
            if key and key not in seen_in_para:
                seen_in_para.add(key)
                _record(key, para, cat, True)
        for m in _JP_KATAKANA_RE.findall(para):
            key = m.lstrip("・ー \u3000").rstrip("・ \u3000")
            if key and key not in seen_in_para:
                seen_in_para.add(key)
                _record(key, para, "characters", True)

    return {k: (cnt, cats[k], contexts[k], priority.get(k, False)) for k, cnt in counts.items()}


def _aggregate_chapter_candidates(
    per_chapter_maps: List[Dict[str, Tuple[int, str, List[str], bool]]],
    source_lang: str,
) -> List[Dict[str, object]]:
    """Apply adaptive frequency/chapter thresholds and return candidate dicts."""
    scanned_count = len(per_chapter_maps)
    if scanned_count == 0:
        return []

    total_freq: Counter = Counter()
    chapter_hits: Counter = Counter()
    cats: Dict[str, str] = {}
    contexts: Dict[str, List[str]] = defaultdict(list)
    priority: Dict[str, bool] = {}

    for ch_map in per_chapter_maps:
        for term, (cnt, cat, ctxs, is_prio) in ch_map.items():
            total_freq[term] += cnt
            chapter_hits[term] += 1
            cats.setdefault(term, cat)
            if is_prio:
                priority[term] = True
            for c in ctxs:
                if len(contexts[term]) < 3 and c not in contexts[term]:
                    contexts[term].append(c)

    selected: List[Dict[str, object]] = []
    for term, freq in total_freq.items():
        ch_count = chapter_hits[term]
        if scanned_count <= 3:
            if freq < 2:
                continue
        else:
            if ch_count < 2 and freq < 3:
                continue
        item: Dict[str, object] = {
            "type": "chapter_candidate",
            "en": term if source_lang == "en" else "",
            "jp": term if source_lang == "jp" else "",
            "cat": cats.get(term, "terms"),
            "freq": freq,
            "chapters": ch_count,
            "contexts": contexts[term][:3],
            "_priority": priority.get(term, False),
        }
        selected.append(item)

    selected.sort(
        key=lambda x: (int(x["chapters"]), int(x["freq"]), 1 if x.get("_priority") else 0),
        reverse=True,
    )
    for item in selected:
        item.pop("_priority", None)
    return selected


def _build_combined_glossary_dict(glossary) -> Dict[str, Dict[str, str]]:
    """Build category-bucketed dict combining built-in and user glossary terms."""
    if hasattr(glossary, "_refresh_user_terms"):
        try:
            glossary._refresh_user_terms()
        except Exception:
            pass
    combined: Dict[str, Dict[str, str]] = {
        cat: dict(getattr(glossary, "terms", {}).get(cat, {}))
        for cat in _GLOSSARY_CATS
    }
    lower_loc: Dict[str, Tuple[str, str]] = {}
    for cat, bucket in combined.items():
        for k in bucket:
            lower_loc[k.lower()] = (cat, k)

    user_terms = getattr(glossary, "user_custom_terms", {}) or {}
    for src_k, tr_v in user_terms.items():
        s_clean = str(src_k).strip()
        t_clean = str(tr_v).strip()
        if not s_clean or not t_clean:
            continue
        existing = lower_loc.get(s_clean.lower())
        if existing is not None:
            old_cat, old_key = existing
            if old_key != s_clean:
                combined[old_cat].pop(old_key, None)
            combined[old_cat][s_clean] = t_clean
            lower_loc[s_clean.lower()] = (old_cat, s_clean)
        else:
            combined["terms"][s_clean] = t_clean
            lower_loc[s_clean.lower()] = ("terms", s_clean)
    return combined


def _collect_existing_keys_lower(glossary) -> Set[str]:
    combined = _build_combined_glossary_dict(glossary)
    keys: Set[str] = set()
    for bucket in combined.values():
        for k in bucket:
            keys.add(k.lower())
    return keys


def _parse_ai_json_items(raw_text: str) -> List[Dict[str, object]]:
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if not match:
            return []
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            return []
    if isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
        return [item for item in parsed["items"] if isinstance(item, dict)]
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    return []


class GlossarySyncManager:
    """Manages weekly & manual WCT MoS, character voice, and incremental chapter glossary sync."""

    def __init__(
        self,
        session,
        *,
        interval_seconds: int = DEFAULT_SYNC_INTERVAL_SECONDS,
        mos_fetcher=None,
        wct_scraper_factory=None,
        syosetu_scraper_factory=None,
        gemini_client_factory=None,
        clock: Callable[[], float] = time.time,
    ):
        self.session = session
        self._data_dir = Path(session.paths[1])
        self._interval_seconds = max(1, int(interval_seconds))
        self._mos_fetcher = mos_fetcher
        self._wct_scraper_factory = wct_scraper_factory
        self._syosetu_scraper_factory = syosetu_scraper_factory
        self._gemini_client_factory = gemini_client_factory
        self._clock = clock
        self._run_lock = threading.Lock()
        self._state_file = StateFile(
            self._data_dir / STATE_FILENAME,
            _default_state,
            _validate_state,
        )
        self.logger = getattr(session, "logger", None) or get_logger()

    @property
    def user_voices_path(self) -> Path:
        return self._data_dir / USER_VOICES_FILENAME

    def _build_status(self, state: Dict[str, object], now: float) -> GlossarySyncStatus:
        last_sync_at = float(state.get("last_sync_at") or 0.0)
        if last_sync_at <= 0:
            next_sync_at = 0.0
            remaining_raw = 0.0
            seconds_remaining = 0
            is_due = True
        else:
            next_sync_at = last_sync_at + float(self._interval_seconds)
            remaining_raw = next_sync_at - now
            seconds_remaining = max(0, int(remaining_raw))
            is_due = now >= next_sync_at

        wct_cur = state.get("wct_cursor")
        syo_cur = state.get("syosetu_cursor")
        last_summary = state.get("last_summary")
        return GlossarySyncStatus(
            last_sync_at=last_sync_at,
            next_sync_at=next_sync_at,
            seconds_remaining=seconds_remaining,
            is_due=is_due,
            countdown_text=format_countdown(remaining_raw, last_sync_at),
            wct_cursor=dict(wct_cur) if isinstance(wct_cur, dict) else None,
            syosetu_cursor=dict(syo_cur) if isinstance(syo_cur, dict) else None,
            last_summary=dict(last_summary) if isinstance(last_summary, dict) else {},
        )

    def get_status(self, now: Optional[float] = None) -> GlossarySyncStatus:
        current_now = float(self._clock() if now is None else now)
        state = self._state_file.read()
        return self._build_status(state, current_now)

    def should_sync(self, now: Optional[float] = None) -> bool:
        return self.get_status(now=now).is_due

    def _notify(self, progress_cb: Optional[Callable[[str], None]], message: str) -> None:
        if progress_cb is not None:
            try:
                progress_cb(message)
            except Exception:
                pass

    def _available_arcs(self, source: str) -> List[int]:
        try:
            toc_mgr = self.session.get_toc_manager()
            arcs = toc_mgr.get_available_arcs(source)
            if arcs:
                return sorted(int(a) for a in arcs if int(a) >= 1)
        except Exception:
            pass
        return [10]

    def _create_wct_scraper(self, cancel_event: Optional[threading.Event]):
        if self._wct_scraper_factory is not None:
            return self._wct_scraper_factory()
        cfg = self.session.get_config()
        src_cfg = getattr(cfg, "source", None)
        return WCTScraper(
            base_url=getattr(src_cfg, "wct_base_url", None),
            delay_between_requests=0.5,
            max_retries=2,
            cancel_event=cancel_event,
            log=self.logger,
        )

    def _create_syosetu_scraper(self, cancel_event: Optional[threading.Event]):
        if self._syosetu_scraper_factory is not None:
            return self._syosetu_scraper_factory()
        return SyosetuScraper(
            delay_between_requests=0.5,
            max_retries=2,
            cancel_event=cancel_event,
            log=self.logger,
        )

    def sync_now(
        self,
        force: bool = False,
        progress_cb: Optional[Callable[[str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> GlossarySyncResult:
        if not self._run_lock.acquire(blocking=False):
            return GlossarySyncResult(
                ran=False,
                summary_text="Tarama zaten sürüyor.",
                status=self.get_status(),
            )
        try:
            current_now = float(self._clock())
            initial_state = self._state_file.read()
            status_before = self._build_status(initial_state, current_now)
            if not force and not status_before.is_due:
                return GlossarySyncResult(
                    ran=False,
                    summary_text="Haftalık tarama zamanı henüz gelmedi.",
                    status=status_before,
                )
            return asyncio.run(
                self._sync_async(
                    initial_state=initial_state,
                    progress_cb=progress_cb,
                    cancel_event=cancel_event,
                )
            )
        finally:
            self._run_lock.release()

    async def _sync_async(
        self,
        *,
        initial_state: Dict[str, object],
        progress_cb: Optional[Callable[[str], None]],
        cancel_event: Optional[threading.Event],
    ) -> GlossarySyncResult:
        glossary = self.session.get_glossary()
        errors: List[str] = []

        mos_etag = str(initial_state.get("mos_etag") or "")
        mos_hash = str(initial_state.get("mos_hash") or "")
        wct_cursor: Optional[Dict[str, object]] = (
            dict(initial_state["wct_cursor"])
            if isinstance(initial_state.get("wct_cursor"), dict)
            else None
        )
        syosetu_cursor: Optional[Dict[str, object]] = (
            dict(initial_state["syosetu_cursor"])
            if isinstance(initial_state.get("syosetu_cursor"), dict)
            else None
        )

        baseline_initialized = False
        added_terms = 0
        resolved_conflicts = 0
        updated_voices = 0
        scanned_wct_chapters = 0
        scanned_syosetu_chapters = 0
        skipped_ai_reason = ""

        mos_conflicts: List[Dict[str, object]] = []
        mos_missing: List[Dict[str, object]] = []

        # ---------- STEP 1: WCT Manual of Style (zero-quota) ----------
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError()
        self._notify(progress_cb, "WCT Manual of Style kontrol ediliyor...")
        try:
            req_etag = mos_etag if self.user_voices_path.is_file() else ""
            if self._mos_fetcher is not None:
                raw_html, resp_etag, not_modified = await asyncio.to_thread(
                    self._mos_fetcher, req_etag
                )
            else:
                raw_html, resp_etag, not_modified = await asyncio.to_thread(
                    fetch_wct_mos_html, WCT_MOS_URL, 20.0, req_etag
                )

            if not not_modified and raw_html:
                new_hash = hashlib.sha256(raw_html.encode("utf-8", errors="replace")).hexdigest()
                mos_hash = new_hash
                if resp_etag:
                    mos_etag = resp_etag

                voice_entries = parse_wct_character_index(raw_html)
                if voice_entries:
                    self._data_dir.mkdir(parents=True, exist_ok=True)
                    export_character_voices_json(voice_entries, self.user_voices_path)
                    reload_character_voices(self.user_voices_path)
                    updated_voices = len(voice_entries)

                mos_entries = parse_wct_mos_html(raw_html)
                if mos_entries:
                    combined_dict = _build_combined_glossary_dict(glossary)
                    mos_diff = compare_mos_with_glossary(mos_entries, combined_dict)

                    bridge_pairs: List[Tuple[str, str]] = []
                    for bridge_key in ("bridge_add_jp", "bridge_add_en"):
                        for item in mos_diff.get(bridge_key) or []:
                            if not isinstance(item, dict):
                                continue
                            k = str(item.get("add_key") or "").strip()
                            tr = str(item.get("tr") or "").strip()
                            if k and tr and is_valid_glossary_term(k, tr, strict_auto=True):
                                bridge_pairs.append((k, tr))

                    if bridge_pairs:
                        saved_bridges = glossary.add_user_terms(bridge_pairs, strict_auto=True)
                        added_terms += len(saved_bridges)

                    mos_conflicts = list(mos_diff.get("conflicts") or [])
                    mos_missing = list(mos_diff.get("missing_both") or [])
        except TranslationCancelledError:
            raise
        except Exception as exc:
            self.logger.warning(f"WCT MoS taraması başarısız: {exc}")
            errors.append(f"MoS: {exc}")

        # Refresh existing keys after Step 1 bridge additions
        existing_keys_lower = _collect_existing_keys_lower(glossary)

        # ---------- STEP 2: Incremental New Chapters (WCT EN + Syosetu JP) ----------
        wct_per_chapter_cands: List[Dict[str, Tuple[int, str, List[str], bool]]] = []
        syo_per_chapter_cands: List[Dict[str, Tuple[int, str, List[str], bool]]] = []
        pending_wct_cursor: Optional[Dict[str, object]] = None
        pending_syosetu_cursor: Optional[Dict[str, object]] = None
        wct_baseline_cursor: Optional[Dict[str, object]] = None
        syo_baseline_cursor: Optional[Dict[str, object]] = None

        # 2a. WCT EN
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError()
        self._notify(progress_cb, "WCT yeni bölümler kontrol ediliyor...")
        try:
            wct_scraper = self._create_wct_scraper(cancel_event)
            if hasattr(wct_scraper, "__aenter__"):
                await wct_scraper.__aenter__()
            try:
                if wct_cursor is None:
                    wct_baseline_cursor = await self._init_wct_baseline(wct_scraper)
                    if wct_baseline_cursor is not None:
                        baseline_initialized = True
                else:
                    (
                        wct_per_chapter_cands,
                        scanned_wct_chapters,
                        pending_wct_cursor,
                        wct_err,
                    ) = await self._scan_wct_incremental(
                        wct_scraper,
                        wct_cursor,
                        existing_keys_lower,
                        cancel_event=cancel_event,
                        progress_cb=progress_cb,
                    )
                    if wct_err:
                        errors.append(f"WCT: {wct_err}")
            finally:
                if hasattr(wct_scraper, "__aexit__"):
                    await wct_scraper.__aexit__(None, None, None)
        except TranslationCancelledError:
            raise
        except Exception as exc:
            self.logger.warning(f"WCT bölüm taraması başarısız: {exc}")
            errors.append(f"WCT: {exc}")

        # 2b. Syosetu JP
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError()
        self._notify(progress_cb, "Syosetu yeni bölümler kontrol ediliyor...")
        try:
            syo_scraper = self._create_syosetu_scraper(cancel_event)
            if hasattr(syo_scraper, "__aenter__"):
                await syo_scraper.__aenter__()
            try:
                if syosetu_cursor is None:
                    syo_baseline_cursor = await self._init_syosetu_baseline(syo_scraper)
                    if syo_baseline_cursor is not None:
                        baseline_initialized = True
                else:
                    (
                        syo_per_chapter_cands,
                        scanned_syosetu_chapters,
                        pending_syosetu_cursor,
                        syo_err,
                    ) = await self._scan_syosetu_incremental(
                        syo_scraper,
                        syosetu_cursor,
                        existing_keys_lower,
                        cancel_event=cancel_event,
                        progress_cb=progress_cb,
                    )
                    if syo_err:
                        errors.append(f"Syosetu: {syo_err}")
            finally:
                if hasattr(syo_scraper, "__aexit__"):
                    await syo_scraper.__aexit__(None, None, None)
        except TranslationCancelledError:
            raise
        except Exception as exc:
            self.logger.warning(f"Syosetu bölüm taraması başarısız: {exc}")
            errors.append(f"Syosetu: {exc}")

        wct_candidates = _aggregate_chapter_candidates(wct_per_chapter_cands, "en")
        syo_candidates = _aggregate_chapter_candidates(syo_per_chapter_cands, "jp")
        chapter_candidates = (wct_candidates + syo_candidates)[:_MAX_AI_CHAPTER_CANDIDATES]

        # ---------- STEP 3: Gemini AI Decision & Conflict Resolution ----------
        ai_items: List[Dict[str, object]] = []
        next_id = 0

        for conflict in mos_conflicts:
            jp_k = str(conflict.get("jp") or "").strip()
            en_k = str(conflict.get("en") or "").strip()
            if not jp_k or not en_k:
                continue
            ai_items.append({
                "id": next_id,
                "type": "conflict",
                "jp": jp_k,
                "jp_tr": str(conflict.get("jp_tr") or "").strip(),
                "en": en_k,
                "en_tr": str(conflict.get("en_tr") or "").strip(),
                "subsection": str(conflict.get("subsection") or "").strip(),
                "notes": str(conflict.get("notes") or "").strip(),
            })
            next_id += 1

        for missing in mos_missing:
            jp_k = str(missing.get("jp") or "").strip()
            en_k = str(missing.get("en") or "").strip()
            valid_jp = jp_k if (jp_k and _is_candidate_precheck_ok(jp_k)) else ""
            valid_en = en_k if (en_k and _is_candidate_precheck_ok(en_k)) else ""
            if not valid_jp and not valid_en:
                continue
            ai_items.append({
                "id": next_id,
                "type": "mos_missing",
                "jp": valid_jp,
                "en": valid_en,
                "cat": str(missing.get("category") or "terms").strip(),
                "notes": str(missing.get("notes") or "").strip(),
            })
            next_id += 1

        for cand in chapter_candidates:
            cand_entry = dict(cand)
            cand_entry["id"] = next_id
            ai_items.append(cand_entry)
            next_id += 1

        ai_succeeded = True
        has_unvetted_chapter_work = bool(chapter_candidates)

        if ai_items:
            cfg = self.session.get_config()
            api_keys = (
                getattr(cfg, "api_keys", None)
                or getattr(getattr(cfg, "api", None), "keys", None)
                or []
            )
            if not api_keys:
                skipped_ai_reason = "API anahtarı tanımlı olmadığı için yapay zeka karar adımı atlandı."
                ai_succeeded = False
            else:
                if cancel_event and cancel_event.is_set():
                    raise TranslationCancelledError()
                self._notify(progress_cb, f"Yapay zeka {len(ai_items)} terim adayını değerlendiriyor...")
                try:
                    ai_added, ai_resolved = await self._run_ai_vetting(
                        ai_items=ai_items,
                        cfg=cfg,
                        glossary=glossary,
                        cancel_event=cancel_event,
                    )
                    added_terms += ai_added
                    resolved_conflicts += ai_resolved
                except TranslationCancelledError:
                    raise
                except Exception as exc:
                    self.logger.warning(f"Yapay zeka terim karar adımı başarısız: {exc}")
                    errors.append(f"AI: {exc}")
                    ai_succeeded = False

        # ---------- Cursor update rules ----------
        # Baseline cursors are always persisted.
        if wct_baseline_cursor is not None:
            wct_cursor = wct_baseline_cursor
        elif pending_wct_cursor is not None:
            # Advance only if chapter candidates were vetted (or none needed AI vetting)
            if ai_succeeded or not wct_candidates:
                wct_cursor = pending_wct_cursor

        if syo_baseline_cursor is not None:
            syosetu_cursor = syo_baseline_cursor
        elif pending_syosetu_cursor is not None:
            if ai_succeeded or not syo_candidates:
                syosetu_cursor = pending_syosetu_cursor

        # Note: if unvetted chapter work existed and AI didn't run, ensure cursors did not advance
        if has_unvetted_chapter_work and not ai_succeeded:
            if wct_candidates and wct_baseline_cursor is None:
                wct_cursor = (
                    dict(initial_state["wct_cursor"])
                    if isinstance(initial_state.get("wct_cursor"), dict)
                    else None
                )
            if syo_candidates and syo_baseline_cursor is None:
                syosetu_cursor = (
                    dict(initial_state["syosetu_cursor"])
                    if isinstance(initial_state.get("syosetu_cursor"), dict)
                    else None
                )

        finished_now = float(self._clock())
        made_progress = bool(
            baseline_initialized
            or updated_voices
            or added_terms
            or resolved_conflicts
            or scanned_wct_chapters
            or scanned_syosetu_chapters
        )
        total_failure = bool(errors) and not made_progress
        effective_last_sync_at = (
            float(initial_state.get("last_sync_at") or 0.0)
            if total_failure
            else finished_now
        )
        error_text = " | ".join(errors)
        summary_dict: Dict[str, object] = {
            "baseline_initialized": baseline_initialized,
            "added_terms": added_terms,
            "resolved_conflicts": resolved_conflicts,
            "updated_voices": updated_voices,
            "scanned_wct_chapters": scanned_wct_chapters,
            "scanned_syosetu_chapters": scanned_syosetu_chapters,
            "skipped_ai_reason": skipped_ai_reason,
            "error": error_text,
        }

        self._data_dir.mkdir(parents=True, exist_ok=True)

        def _commit_state(data: Dict[str, object]) -> None:
            data["schema_version"] = GLOSSARY_SYNC_STATE_SCHEMA
            data["last_sync_at"] = effective_last_sync_at
            data["mos_etag"] = mos_etag
            data["mos_hash"] = mos_hash
            data["wct_cursor"] = wct_cursor
            data["syosetu_cursor"] = syosetu_cursor
            data["last_summary"] = summary_dict

        self._state_file.update(_commit_state, cancel_event=cancel_event)
        updated_status = self.get_status(now=finished_now)

        summary_text = self._format_summary_text(
            baseline_initialized=baseline_initialized,
            added_terms=added_terms,
            resolved_conflicts=resolved_conflicts,
            updated_voices=updated_voices,
            scanned_wct_chapters=scanned_wct_chapters,
            scanned_syosetu_chapters=scanned_syosetu_chapters,
            skipped_ai_reason=skipped_ai_reason,
            error_text=error_text,
        )
        return GlossarySyncResult(
            ran=True,
            baseline_initialized=baseline_initialized,
            added_terms=added_terms,
            resolved_conflicts=resolved_conflicts,
            updated_voices=updated_voices,
            scanned_wct_chapters=scanned_wct_chapters,
            scanned_syosetu_chapters=scanned_syosetu_chapters,
            skipped_ai_reason=skipped_ai_reason,
            error=error_text,
            summary_text=summary_text,
            status=updated_status,
        )

    async def _init_wct_baseline(self, scraper) -> Optional[Dict[str, object]]:
        arcs = self._available_arcs("wct")
        latest_known = max(arcs) if arcs else 10
        candidates = [latest_known + 1, latest_known]
        if latest_known > 1:
            candidates.append(latest_known - 1)
        for arc_num in candidates:
            try:
                toc = await scraper.fetch_arc_toc(arc_num)
                if toc:
                    sorted_keys = sorted(toc.keys(), key=chapter_sort_key)
                    return {"arc": int(arc_num), "chapter_key": str(sorted_keys[-1])}
            except TranslationCancelledError:
                raise
            except Exception:
                continue
        return None

    async def _init_syosetu_baseline(self, scraper) -> Optional[Dict[str, object]]:
        arcs = self._available_arcs("syosetu")
        latest_known = max(arcs) if arcs else 10
        candidates = [latest_known + 1, latest_known]
        if latest_known > 1:
            candidates.append(latest_known - 1)
        for arc_num in candidates:
            try:
                infos = await scraper.get_chapter_list_for_arc(arc_num)
                if infos:
                    sorted_infos = sorted(infos, key=lambda c: int(c.index))
                    latest = sorted_infos[-1]
                    ch_key = str(getattr(latest, "chapter_key", "") or latest.index)
                    return {
                        "arc": int(getattr(latest, "arc_number", None) or arc_num),
                        "chapter_index": int(latest.index),
                        "chapter_key": ch_key,
                    }
            except TranslationCancelledError:
                raise
            except Exception:
                continue
        return None

    async def _scan_wct_incremental(
        self,
        scraper,
        cursor: Dict[str, object],
        existing_keys_lower: Set[str],
        *,
        cancel_event: Optional[threading.Event],
        progress_cb: Optional[Callable[[str], None]],
    ) -> Tuple[List[Dict[str, Tuple[int, str, List[str], bool]]], int, Optional[Dict[str, object]], str]:
        cur_arc = int(cursor["arc"])
        cur_key = str(cursor["chapter_key"])
        cur_sort = chapter_sort_key(cur_key)

        to_scan: List[Tuple[int, str]] = []
        toc_current = await scraper.fetch_arc_toc(cur_arc)
        if toc_current:
            for k in sorted(toc_current.keys(), key=chapter_sort_key):
                if chapter_sort_key(k) > cur_sort:
                    to_scan.append((cur_arc, str(k)))

        # Probe next arc in case a new arc started
        try:
            toc_next = await scraper.fetch_arc_toc(cur_arc + 1)
            if toc_next:
                for k in sorted(toc_next.keys(), key=chapter_sort_key):
                    to_scan.append((cur_arc + 1, str(k)))
        except TranslationCancelledError:
            raise
        except Exception:
            pass

        to_scan = to_scan[:MAX_CHAPTERS_PER_SOURCE_PER_RUN]
        per_chapter: List[Dict[str, Tuple[int, str, List[str], bool]]] = []
        last_cursor: Optional[Dict[str, object]] = None
        err_msg = ""

        for idx, (arc_num, ch_key) in enumerate(to_scan, start=1):
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            self._notify(progress_cb, f"WCT Arc {arc_num} Bölüm {ch_key} taranıyor ({idx}/{len(to_scan)})...")
            try:
                chapter = await scraper.get_chapter(arc_num, ch_key)
                paragraphs = getattr(chapter, "paragraphs", None) or []
                per_chapter.append(extract_wct_candidates_from_chapter(paragraphs, existing_keys_lower))
                last_cursor = {"arc": int(arc_num), "chapter_key": str(ch_key)}
            except TranslationCancelledError:
                raise
            except Exception as exc:
                err_msg = f"Arc {arc_num} Bölüm {ch_key}: {exc}"
                break

        return per_chapter, len(per_chapter), last_cursor, err_msg

    async def _scan_syosetu_incremental(
        self,
        scraper,
        cursor: Dict[str, object],
        existing_keys_lower: Set[str],
        *,
        cancel_event: Optional[threading.Event],
        progress_cb: Optional[Callable[[str], None]],
    ) -> Tuple[List[Dict[str, Tuple[int, str, List[str], bool]]], int, Optional[Dict[str, object]], str]:
        cur_arc = int(cursor["arc"])
        cur_idx = int(cursor["chapter_index"])

        to_scan = []
        seen_indices: Set[int] = set()

        infos_current = await scraper.get_chapter_list_for_arc(cur_arc)
        for ch in sorted(infos_current or [], key=lambda c: int(c.index)):
            ch_idx = int(ch.index)
            if ch_idx > cur_idx and ch_idx not in seen_indices:
                seen_indices.add(ch_idx)
                to_scan.append((cur_arc, ch))

        # Probe next arc in case a new arc started
        try:
            infos_next = await scraper.get_chapter_list_for_arc(cur_arc + 1)
            for ch in sorted(infos_next or [], key=lambda c: int(c.index)):
                ch_idx = int(ch.index)
                if ch_idx > cur_idx and ch_idx not in seen_indices:
                    seen_indices.add(ch_idx)
                    to_scan.append((cur_arc + 1, ch))
        except TranslationCancelledError:
            raise
        except Exception:
            pass

        to_scan = to_scan[:MAX_CHAPTERS_PER_SOURCE_PER_RUN]
        per_chapter: List[Dict[str, Tuple[int, str, List[str], bool]]] = []
        last_cursor: Optional[Dict[str, object]] = None
        err_msg = ""

        for idx, (arc_num, ch_info) in enumerate(to_scan, start=1):
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            ch_index = int(ch_info.index)
            ch_key = str(getattr(ch_info, "chapter_key", "") or ch_index)
            self._notify(progress_cb, f"Syosetu Arc {arc_num} Bölüm {ch_key} taranıyor ({idx}/{len(to_scan)})...")
            try:
                chapter = await scraper.get_chapter_content(ch_index)
                paragraphs = getattr(chapter, "paragraphs", None) or []
                per_chapter.append(extract_syosetu_candidates_from_chapter(paragraphs, existing_keys_lower))
                resolved_arc = int(getattr(ch_info, "arc_number", None) or arc_num)
                last_cursor = {
                    "arc": resolved_arc,
                    "chapter_index": ch_index,
                    "chapter_key": ch_key,
                }
            except TranslationCancelledError:
                raise
            except Exception as exc:
                err_msg = f"Arc {arc_num} Bölüm {ch_key}: {exc}"
                break

        return per_chapter, len(per_chapter), last_cursor, err_msg

    async def _run_ai_vetting(
        self,
        *,
        ai_items: List[Dict[str, object]],
        cfg,
        glossary,
        cancel_event: Optional[threading.Event],
    ) -> Tuple[int, int]:
        api_mgr = APIKeyManager.from_config(cfg, directory=self._data_dir, log=self.logger)
        limiter = self.session.rate_limiter
        if self._gemini_client_factory is not None:
            client = self._gemini_client_factory(api_mgr, limiter)
        else:
            client = GeminiClient(api_mgr, limiter, post=getattr(self.session, "post_json", None))

        by_id: Dict[int, Dict[str, object]] = {int(item["id"]): item for item in ai_items}
        new_term_pairs: List[Tuple[str, str]] = []
        conflict_pairs: List[Tuple[str, str]] = []
        resolved_conflict_ids: Set[int] = set()

        for start in range(0, len(ai_items), _AI_BATCH_SIZE):
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            batch = ai_items[start : start + _AI_BATCH_SIZE]
            user_prompt = json.dumps(batch, ensure_ascii=False)
            payload = {
                "system_instruction": {"parts": [{"text": _AI_SYSTEM_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": 0.1,
                    "responseMimeType": "application/json",
                },
            }
            fallback_payload = {
                "system_instruction": {"parts": [{"text": _AI_SYSTEM_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": 0.1},
            }

            raw_response = await self._generate_with_retry(
                client=client,
                api_mgr=api_mgr,
                payload=payload,
                fallback_payload=fallback_payload,
                cancel_event=cancel_event,
            )
            response_text = extract_text(raw_response)
            decisions = _parse_ai_json_items(response_text)

            for dec in decisions:
                if dec.get("keep") is not True:
                    continue
                if str(dec.get("confidence") or "").strip().lower() != "high":
                    continue
                tr = str(dec.get("tr") or "").strip()
                if not tr:
                    continue
                try:
                    item_id = int(dec.get("id"))
                except (TypeError, ValueError):
                    continue
                orig = by_id.get(item_id)
                if orig is None:
                    continue

                item_type = str(orig.get("type") or "")
                if item_type == "conflict":
                    jp_k = str(orig.get("jp") or "").strip()
                    en_k = str(orig.get("en") or "").strip()
                    pair_valid = False
                    if jp_k and is_valid_glossary_term(jp_k, tr, strict_auto=False):
                        conflict_pairs.append((jp_k, tr))
                        pair_valid = True
                    if en_k and is_valid_glossary_term(en_k, tr, strict_auto=False):
                        conflict_pairs.append((en_k, tr))
                        pair_valid = True
                    if pair_valid:
                        resolved_conflict_ids.add(item_id)
                else:
                    jp_k = str(orig.get("jp") or "").strip()
                    en_k = str(orig.get("en") or "").strip()
                    if jp_k and is_valid_glossary_term(jp_k, tr, strict_auto=True):
                        new_term_pairs.append((jp_k, tr))
                    if en_k and is_valid_glossary_term(en_k, tr, strict_auto=True):
                        new_term_pairs.append((en_k, tr))

        added_count = 0
        if new_term_pairs:
            saved_new = glossary.add_user_terms(new_term_pairs, strict_auto=True)
            added_count += len(saved_new)

        resolved_count = 0
        if conflict_pairs:
            # Already validated with strict_auto=True above; strict_auto=False allows overwriting
            # conflicting built-in/user entries so JP and EN converge to the canonical Turkish term.
            saved_conflicts = glossary.add_user_terms(conflict_pairs, strict_auto=False)
            if saved_conflicts:
                resolved_count = len(resolved_conflict_ids)

        return added_count, resolved_count

    async def _generate_with_retry(
        self,
        *,
        client,
        api_mgr,
        payload: Dict[str, object],
        fallback_payload: Dict[str, object],
        cancel_event: Optional[threading.Event],
    ) -> Dict[str, object]:
        max_attempts = max(3, len(getattr(api_mgr, "model_configs", []) or []) * 2)
        last_exc: Optional[Exception] = None
        for attempt in range(max_attempts):
            if cancel_event and cancel_event.is_set():
                raise TranslationCancelledError()
            key_cfg = None
            if hasattr(api_mgr, "get_next_async"):
                key_cfg = await api_mgr.get_next_async(
                    is_fallback=(attempt > 0),
                    cancel_event=cancel_event,
                )
            elif hasattr(api_mgr, "get_next"):
                key_cfg = api_mgr.get_next(is_fallback=(attempt > 0))
            else:
                configs = getattr(api_mgr, "model_configs", []) or []
                key_cfg = configs[0] if configs else None
            if key_cfg is None:
                raise RuntimeError("Kullanılabilir API anahtarı/modeli bulunamadı.")
            try:
                return await client.generate(
                    key_cfg,
                    payload,
                    cancel_event=cancel_event,
                    timeout=90.0,
                    fallback_payload=fallback_payload,
                )
            except TranslationCancelledError:
                raise
            except (RateLimitError, APIBudgetError, APIHTTPError) as exc:
                last_exc = exc
                if hasattr(api_mgr, "rotate_key"):
                    try:
                        api_mgr.rotate_key()
                    except Exception:
                        pass
                if attempt + 1 < max_attempts and hasattr(client, "pause_before_retry"):
                    await client.pause_before_retry(attempt, cancel_event=cancel_event)
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < max_attempts and hasattr(client, "pause_before_retry"):
                    await client.pause_before_retry(attempt, cancel_event=cancel_event)
        raise last_exc or RuntimeError("Gemini AI yanıtı alınamadı.")

    @staticmethod
    def _format_summary_text(
        *,
        baseline_initialized: bool,
        added_terms: int,
        resolved_conflicts: int,
        updated_voices: int,
        scanned_wct_chapters: int,
        scanned_syosetu_chapters: int,
        skipped_ai_reason: str,
        error_text: str,
    ) -> str:
        parts: List[str] = []
        if baseline_initialized:
            parts.append("İlk tarama başlangıç noktası kaydedildi")
        if updated_voices:
            parts.append(f"{updated_voices} karakter üslubu güncellendi")
        if added_terms:
            parts.append(f"{added_terms} yeni terim eklendi")
        if resolved_conflicts:
            parts.append(f"{resolved_conflicts} çakışma çözüldü")
        total_chapters = scanned_wct_chapters + scanned_syosetu_chapters
        if total_chapters:
            parts.append(
                f"{total_chapters} yeni bölüm tarandı (WCT: {scanned_wct_chapters}, Syosetu: {scanned_syosetu_chapters})"
            )
        if skipped_ai_reason:
            parts.append(skipped_ai_reason)
        if error_text:
            parts.append(f"Kısmi hata: {error_text}")
        if not parts:
            return "Sözlük ve karakter üslupları güncel."
        return ". ".join(parts) + "."


__all__ = [
    "DEFAULT_SYNC_INTERVAL_SECONDS",
    "GLOSSARY_SYNC_STATE_SCHEMA",
    "STATE_FILENAME",
    "USER_VOICES_FILENAME",
    "MAX_CHAPTERS_PER_SOURCE_PER_RUN",
    "GlossarySyncStatus",
    "GlossarySyncResult",
    "GlossarySyncManager",
    "format_countdown",
    "extract_wct_candidates_from_chapter",
    "extract_syosetu_candidates_from_chapter",
]

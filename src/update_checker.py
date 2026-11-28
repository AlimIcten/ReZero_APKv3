"""
EMT Translator - Komikku Tarzı Hızlı Yeni Bölüm & Ara Bölüm (X.5) Kontrolcüsü
Hem normal bölümleri (Örn: 37) hem de ara bölümleri (Örn: 0, 11.5, 37.5) takip eder.
"""

import re
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin

from .checkpoint import CheckpointManager
from .catalog_refresh import refresh_catalogs_sync
from .chapter_identity import ChapterKey, chapter_sort_key, split_chapter_id
from .config import Config, get_config, load_user_settings, save_user_setting
from .exceptions import TranslationCancelledError
from .logger import get_logger
from .scraper import (
    SyosetuScraper,
    WCTScraper,
    _fetch_url_sync,
    extract_syosetu_chapter_number,
    normalize_chapter_key,
)

from bs4 import BeautifulSoup

logger = get_logger()

CHECK_INTERVAL_OPTIONS: Tuple[Tuple[int, str], ...] = (
    (0, "Kapalı"),
    (6, "6 Saatte 1"),
    (12, "12 Saatte 1"),
    (24, "Günde 1"),
    (48, "2 Günde 1"),
    (168, "Haftada 1"),
)


@dataclass
class LocalProgressInfo:
    active_arc: int = 10
    last_completed_chapter: str = "0"
    last_worked_chapter: str = "0"
    next_chapter_to_translate: str = "1"
    preferred_source: str = "wct"
    catalog_complete: bool = False
    all_catalog_completed: bool = False
    completed_keys: Tuple[str, ...] = ()
    has_local_progress: bool = False
    resume_from_arc: int = 0
    resume_incomplete: bool = False


@dataclass
class UpdateCheckResult:
    arc_number: int = 10
    local_completed: str = "0"
    wct_latest: str = "0"
    syosetu_latest: str = "0"
    syosetu_latest_title: str = ""
    has_new_wct: bool = False
    has_new_syosetu: bool = False
    notification_title: str = ""
    notification_body: str = ""
    recommended_arc: int = 10
    recommended_chapter: str = "1"
    recommended_source: str = "wct"
    catalog_warnings: Tuple[str, ...] = ()
    local_source: str = 'wct'
    wct_arc: int = 0
    syosetu_arc: int = 0
    pending_count: int = 0


def get_interval_label(hours: int) -> str:
    for h, label in CHECK_INTERVAL_OPTIONS:
        if h == hours:
            return label
    return f"{hours} Saatte 1" if hours > 0 else "Kapalı"


def _next_logical_key(current_key: str, available_remote_keys: Optional[List[str]] = None) -> str:
    current = ChapterKey.parse(current_key)
    if available_remote_keys:
        sorted_remote = sorted(set(available_remote_keys), key=chapter_sort_key)
        for rk in sorted_remote:
            if chapter_sort_key(rk) > current.sort_key:
                # A latest-only cache must not jump over ordinary chapters.
                return rk if ChapterKey.parse(rk).number == current.number else str(current.number + 1)
    return str(current.number + 1)


def get_local_progress(config: Optional[Config] = None, target_arc: Optional[int] = None,
                       source: Optional[str] = None, *, services=None) -> LocalProgressInfo:
    cfg = config or (services.get_config() if services is not None else get_config())
    cp_mgr = (services.checkpoint_manager(cfg.output.checkpoint_dir) if services is not None
              else CheckpointManager(cfg.output.checkpoint_dir))
    states = cp_mgr.list_summaries()
    settings = services.load_user_settings() if services is not None else load_user_settings()

    saved_arc = int(settings.get("last_active_arc", 0))
    best_arc = saved_arc if saved_arc > 0 else 7
    preferred_source = source or cfg.source.default_source or "wct"
    if source is not None and source not in {'wct', 'syosetu'}:
        raise ValueError('Kaynak wct veya syosetu olmalı')

    filtered_states = [s for s in states if s.source_type == source] if source else states
    if filtered_states:
        latest_st = filtered_states[0]
        identity = split_chapter_id(latest_st.chapter_id)
        if identity:
            best_arc = identity[0]
        elif latest_st.arc_number > 0:
            best_arc = latest_st.arc_number
        if not source and latest_st.source_type in ("wct", "syosetu"):
            preferred_source = latest_st.source_type

    if target_arc is not None and target_arc > 0:
        best_arc = target_arc
    from .config import get_platform_paths
    from .toc_manager import TOCManager
    toc = services.get_toc_manager() if services is not None else TOCManager(cache_dir=get_platform_paths()[1])
    target_states = []
    for state in states:
        identity = split_chapter_id(state.chapter_id)
        if identity and identity[0] == best_arc:
            target_states.append((state.chapter_key or identity[1], state))
    if target_states and target_states[0][1].source_type in {"wct", "syosetu"}:
        preferred_source = target_states[0][1].source_type
    preferred_source = source or preferred_source
    if preferred_source not in {'wct', 'syosetu'}:
        raise ValueError('Kaynak wct veya syosetu olmalı')
    target_states = [(key, state) for key, state in target_states if state.source_type == preferred_source]
    max_comp_key = max((key for key, state in target_states if state.is_complete), key=chapter_sort_key, default='0')
    max_work_key = max((key for key, _ in target_states), key=chapter_sort_key, default='0')
    remote_keys = settings.get(f'cached_remote_keys_{preferred_source}_arc{best_arc}', [])
    if not isinstance(remote_keys, list):
        remote_keys = []

    completed_keys = {key for key, state in target_states if state.is_complete}
    known_keys = {key for key, _ in target_states}
    known_keys.update(entry.chapter_key for entry in toc.get_cached_entries(preferred_source, best_arc))
    aliases = {}
    for exact, state in target_states:
        stored = split_chapter_id(state.chapter_id)[1]
        if stored != exact:
            aliases.setdefault(stored, set()).add(exact)
    remote_hint_keys = set()
    for raw in remote_keys:
        try:
            key = normalize_chapter_key(raw)
        except ValueError:
            continue
        # Reinterpret only an evidenced legacy alias, and never displace a
        # separately known numeric chapter from the local/source catalog.
        if key not in known_keys and len(aliases.get(key, ())) == 1:
            key = next(iter(aliases[key]))
        known_keys.add(key)
        remote_hint_keys.add(key)
    missing_keys = known_keys - completed_keys

    catalog_keys = toc.get_catalog_keys(preferred_source, best_arc)
    catalog_complete = catalog_keys is not None
    all_completed = False
    if catalog_keys is not None:
        active = set(catalog_keys)
        unfinished = {key for key, state in target_states if not state.is_complete}
        missing_keys = (active - completed_keys) | unfinished
        newer_hints = {key for key in remote_hint_keys if chapter_sort_key(key) > chapter_sort_key(catalog_keys[-1])}
        if newer_hints:
            catalog_complete = False
            missing_keys.add(_next_logical_key(catalog_keys[-1], list(newer_hints)))
        all_completed = catalog_complete and not missing_keys

    # Infer holes only inside local history; an existing import starting at 11
    # should still resume at 12 rather than invent missing chapters 1..10.
    local_numbers = sorted({ChapterKey.parse(key).number for key, _ in target_states
                            if not ChapterKey.parse(key).suffix and ChapterKey.parse(key).number >= 1})
    if catalog_keys is None and local_numbers:
        candidate = local_numbers[0]
        while str(candidate) in completed_keys:
            candidate += 1
        missing_keys.add(str(candidate))
    elif catalog_keys is None and target_states:
        missing_keys.add(_next_logical_key(max_comp_key, sorted(known_keys, key=chapter_sort_key)))
    elif catalog_keys is None:
        missing_keys.add("1")
    next_ch = min(missing_keys, key=chapter_sort_key, default='')

    return LocalProgressInfo(
        active_arc=best_arc,
        last_completed_chapter=max_comp_key,
        last_worked_chapter=max_work_key,
        next_chapter_to_translate=next_ch,
        preferred_source=preferred_source,
        catalog_complete=catalog_complete,
        all_catalog_completed=all_completed,
        completed_keys=tuple(sorted(completed_keys, key=chapter_sort_key)),
        has_local_progress=bool(target_states),
    )


def _check_cancelled(cancel_event):
    if cancel_event and cancel_event.is_set():
        raise TranslationCancelledError()


def fetch_wct_latest_chapter_sync(arc_number: int, user_agent: str, cancel_event=None, log=None) -> str:
    url = f"https://witchculttranslation.com/arc-{arc_number}/"
    _check_cancelled(cancel_event)
    try:
        html = _fetch_url_sync(url, user_agent, timeout=20.0)
        _check_cancelled(cancel_event)
        soup = BeautifulSoup(html, "html.parser")
        content_div = soup.find("div", class_="entry-content")
        if not content_div:
            return "0"
        last_main = 0
        sub_cnt = 0
        best_key = "0"

        for link in content_div.find_all("a", href=True):
            href = link["href"].strip().lower()
            text = link.get_text(strip=True)
            low_text = text.lower()
            if any(ext in href for ext in (".pdf", ".epub", "mega.nz", "drive.google", "#")):
                continue

            cand_key = None
            m = re.search(r"\b(?:Chapter|Ch\.?)\s*(\d+(?:\.\d+)?[A-Za-z]?)(?![0-9])", text, re.IGNORECASE)
            if not m:
                m = re.search(r"chapter-(\d+(?:[.-]\d+)?[a-z]?)(?![\w.])", href)
            if m:
                cand_key = normalize_chapter_key(m.group(1).replace("-", "."))
                identity = ChapterKey.parse(cand_key)
                if 0 < identity.number < 500:
                    if not identity.suffix:
                        last_main = identity.number
                        sub_cnt = 0
            elif any(k in low_text or k in href for k in ("interlude", "side-chapter", "extra", "epilogue")):
                if last_main > 0:
                    cand_key = f"{last_main}.{5 + sub_cnt}"
                    sub_cnt += 1

            if cand_key and 0 < ChapterKey.parse(cand_key).number < 500:
                if chapter_sort_key(cand_key) >= chapter_sort_key(best_key):
                    best_key = cand_key
        return best_key
    except TranslationCancelledError:
        raise
    except Exception as exc:
        (logger if log is None else log).debug(f"WCT son bölüm kontrolü atlandı (Arc {arc_number}): {exc}")
        return "0"


def fetch_syosetu_latest_chapter_sync(arc_number: int, user_agent: str, cancel_event=None, log=None) -> Tuple[int, str, str]:
    """
    Syosetu'nun son fihrist sayfasına bakarak YALNIZCA hedef arc_number ile eşleşen
    en son bölümü (veya ara bölümü X.5) döndürür.
    """
    base_url = "https://ncode.syosetu.com/n2267be/"
    _check_cancelled(cancel_event)
    try:
        first_html = _fetch_url_sync(base_url, user_agent, timeout=20.0)
        _check_cancelled(cancel_event)
        soup = BeautifulSoup(first_html, "html.parser")

        last_link = soup.select_one("a.c-pager__item--last")
        if last_link and last_link.get("href"):
            last_url = urljoin(base_url, last_link["href"])
            _check_cancelled(cancel_event)
            last_html = _fetch_url_sync(last_url, user_agent, timeout=20.0)
            _check_cancelled(cancel_event)
            soup = BeautifulSoup(last_html, "html.parser")

        ep_list = soup.select_one("div.p-eplist")
        if not ep_list:
            return (arc_number, "0", "")

        syo_helper = SyosetuScraper()
        current_arc = 0
        last_main = 0
        interlude_sub = 0
        latest_key = "0"
        latest_title = ""

        for element in ep_list.children:
            if not getattr(element, "name", None):
                continue
            classes = element.get("class", [])
            if "p-eplist__chapter-title" in classes or element.select_one("div.p-eplist__chapter-title"):
                a_no = syo_helper._extract_arc_number(element.get_text(strip=True))
                if a_no > 0:
                    current_arc = a_no
                continue
            if "p-eplist__sublist" in classes:
                link_elem = element.select_one("a.p-eplist__subtitle")
                if not link_elem:
                    continue
                t_str = link_elem.get_text(strip=True)
                inferred_arc = syo_helper._extract_arc_number(t_str, allow_bare_digits=False) or current_arc
                if arc_number > 0 and inferred_arc != 0 and inferred_arc != arc_number:
                    continue
                latest_title = t_str
                num = extract_syosetu_chapter_number(t_str)
                if num is not None and num > 0:
                    last_main = num
                    interlude_sub = 0
                    latest_key = str(num)
                elif last_main > 0:
                    latest_key = f"{last_main}.{5 + interlude_sub}"
                    interlude_sub += 1

        return (arc_number, latest_key, latest_title)
    except TranslationCancelledError:
        raise
    except Exception as exc:
        (logger if log is None else log).debug(f"Syosetu son bölüm kontrolü atlandı: {exc}")
        return (arc_number, "0", "")




def check_for_new_chapters(
    target_arc=None, force_notify_even_if_seen=False, refresh_catalogs=True,
    cancel_event=None, *, services=None,
):
    """Publication poll. Explicit target_arc is for scoped external callers only.

    UI/startup/service omit it: each source discovers its own latest Arc.
    Translation progress and the browse cache never acknowledge publications.
    The legacy force flag is accepted but cannot consume or replay delivery.
    """
    from .catalog_refresh import fetch_latest_catalogs, run_sync
    from .config import get_platform_paths
    from .job_coordinator import JobCoordinator
    from .release_tracker import ReleaseTracker, notification_text
    if services is not None:
        cancel_event = services.cancellation(cancel_event)
    _check_cancelled(cancel_event)
    cfg = services.get_config() if services is not None else get_config()
    root = services.paths[1] if services is not None else get_platform_paths()[1]
    settings = services.load_user_settings() if services is not None else load_user_settings()
    tracker = ReleaseTracker(root)

    async def poll():
        async with JobCoordinator(root, timeout=60).claim('release-watch', cancel_event):
            if not refresh_catalogs:
                catalogs = {}
            elif target_arc is not None and target_arc > 0:
                # Preserve the explicit low-level scoped API. Never used by UI.
                import asyncio
                options = {'cancel_event': cancel_event} if cancel_event is not None else {}
                if services is not None:
                    options['services'] = services
                catalogs = await asyncio.to_thread(refresh_catalogs_sync, cfg, target_arc, **options)
            else:
                catalogs = await fetch_latest_catalogs(cfg, cancel_event, services=services)
            _check_cancelled(cancel_event)
            snapshots = {}
            for source, entries in catalogs.items():
                if entries:
                    arcs = {entry.arc_number for entry in entries}
                    if len(arcs) != 1:
                        raise ValueError('Yayın fihristi birden fazla Arc içeriyor.')
                    snapshots[source] = (next(iter(arcs)), [entry.chapter_key for entry in entries])
            successful = tracker.observe(snapshots, legacy=settings, cancel_event=cancel_event)
            status = tracker.status()
            pending = status['pending']
            title, body = notification_text(pending)
            first = pending[0] if pending else None
            sources = status['sources']
            wct, syo = sources.get('wct', {}), sources.get('syosetu', {})
            return UpdateCheckResult(
                arc_number=first['arc'] if first else max(wct.get('arc', 0), syo.get('arc', 0)),
                wct_latest=max(wct.get('keys', ['0']), key=chapter_sort_key),
                syosetu_latest=max(syo.get('keys', ['0']), key=chapter_sort_key),
                has_new_wct=any(e['source'] == 'wct' for e in pending),
                has_new_syosetu=any(e['source'] == 'syosetu' for e in pending),
                notification_title=title, notification_body=body,
                recommended_arc=first['arc'] if first else 0,
                recommended_chapter=first['key'] if first else '',
                recommended_source=first['source'] if first else cfg.source.default_source,
                local_source=first['source'] if first else cfg.source.default_source,
                catalog_warnings=tuple(source for source in ('wct', 'syosetu') if source not in successful),
                wct_arc=wct.get('arc', 0), syosetu_arc=syo.get('arc', 0), pending_count=len(pending),
            )
    return run_sync(poll)


def deliver_pending_notifications(*, services=None):
    """Drain durable notifications even when the next poll finds no new release."""
    from .config import get_platform_paths
    from .release_tracker import ReleaseTracker
    root = services.paths[1] if services is not None else get_platform_paths()[1]
    from .android_notify import get_background_manager
    manager = services.get_background_manager() if services is not None else get_background_manager()
    return ReleaseTracker(root).deliver(manager.send_new_chapter_notification)


def get_update_check_status(*, services=None):
    from .config import get_platform_paths
    from .release_tracker import ReleaseTracker
    return ReleaseTracker(services.paths[1] if services is not None else get_platform_paths()[1]).status()

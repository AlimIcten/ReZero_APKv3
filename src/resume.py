"""Selected-source continuation, separate from the catalog's first missing key."""
from .chapter_identity import ChapterKey, chapter_sort_key, split_chapter_id
from .config import get_config, get_platform_paths, load_user_settings
from .checkpoint import CheckpointManager
from .state_file import StateFile
from .toc_manager import TOCManager


def _validate(data):
    if not isinstance(data, dict) or type(data.get('version')) is not int or data.get('version') != 1 or not isinstance(data.get('sources'), dict):
        raise ValueError('Devam konumu kaydı geçersiz; dosya korundu.')
    for source, cursor in data['sources'].items():
        if source not in ('wct', 'syosetu') or not isinstance(cursor, dict):
            raise ValueError('Devam kaynağı geçersiz.')
        if type(cursor.get('arc')) is not int or cursor['arc'] < 1:
            raise ValueError('Devam Arc değeri geçersiz.')
        ChapterKey.parse(cursor.get('key', ''))


def _store(root):
    return StateFile(root / 'resume_cursor.json', lambda: {'version': 1, 'sources': {}}, _validate)


def record_translation_work(state, root):
    """Only real text work calls this; output/title maintenance must not move it."""
    from pathlib import Path
    identity = split_chapter_id(state.chapter_id)
    if state.source_type in ('wct', 'syosetu') and identity:
        cursor = {'arc': identity[0], 'key': state.chapter_key or identity[1]}
        _store(Path(root)).update(lambda data: data['sources'].update({state.source_type: cursor}))


def get_resume_target(config=None, *, source, services=None):
    from .update_checker import LocalProgressInfo
    from .config import get_platform_paths
    if source not in ('wct', 'syosetu'):
        raise ValueError('Kaynak wct veya syosetu olmalı')
    cfg = config or (services.get_config() if services else get_config())
    root = services.paths[1] if services else get_platform_paths()[1]
    cp = services.checkpoint_manager(cfg.output.checkpoint_dir) if services else CheckpointManager(cfg.output.checkpoint_dir)
    toc = services.get_toc_manager() if services else TOCManager(root)
    states = [s for s in cp.list_summaries() if s.source_type == source and split_chapter_id(s.chapter_id)]
    settings = services.load_user_settings() if services else load_user_settings()
    cursor = _store(root).read()['sources'].get(source)
    selected = next((s for s in states if cursor and split_chapter_id(s.chapter_id)[0] == cursor['arc']
                     and (s.chapter_key or split_chapter_id(s.chapter_id)[1]) == cursor['key']), None)
    # Historical data has no work cursor. Use its latest summary once; never
    # infer a different source. Future translation records its explicit cursor.
    selected = selected or next(iter(states), None)
    if selected is not None and cursor is None:
        record_translation_work(selected, root)
    if selected is None:
        arc = int(settings.get('last_active_arc', 7)) or 7
        keys = toc.get_catalog_keys(source, arc)
        return LocalProgressInfo(active_arc=arc, preferred_source=source,
                                 next_chapter_to_translate=keys[0] if keys else '1')
    arc, stored = split_chapter_id(selected.chapter_id)
    key = selected.chapter_key or stored
    catalog = toc.get_catalog_keys(source, arc)
    complete = catalog is not None
    target_arc = arc
    completed = {s.chapter_key or split_chapter_id(s.chapter_id)[1] for s in states
                 if split_chapter_id(s.chapter_id)[0] == arc and s.is_complete}
    if not selected.is_complete:
        next_key = key
    else:
        known = catalog if complete else [e.chapter_key for e in toc.get_cached_entries(source, arc)]
        next_key = next((k for k in sorted(set(known), key=chapter_sort_key)
                         if chapter_sort_key(k) > chapter_sort_key(key) and k not in completed), '')
        if next_key and not complete:
            from .update_checker import _next_logical_key
            logical = _next_logical_key(key, [next_key])
            next_key = logical if logical not in completed else next_key
        if not next_key and complete:
            # Only complete, explicitly known catalogs justify crossing an Arc.
            for candidate in sorted(int(a) for a in toc.data.get('catalogs', {}).get(source, {}) if int(a) > arc):
                keys = toc.get_catalog_keys(source, candidate)
                done = {s.chapter_key or split_chapter_id(s.chapter_id)[1] for s in states
                        if split_chapter_id(s.chapter_id)[0] == candidate and s.is_complete}
                remaining = [k for k in keys or () if k not in done]
                if remaining:
                    target_arc, next_key = candidate, remaining[0]
                    break
        if not next_key and not complete:
            # Keep the historical conservative integer hint for unknown catalogs, skipping completed keys.
            cand_num = ChapterKey.parse(key).number + 1
            while str(cand_num) in completed:
                cand_num += 1
            next_key = str(cand_num)
    return LocalProgressInfo(active_arc=target_arc, last_completed_chapter=key if selected.is_complete else '0',
                             last_worked_chapter=key, next_chapter_to_translate=next_key,
                             preferred_source=source, catalog_complete=complete,
                             all_catalog_completed=complete and not next_key,
                             completed_keys=tuple(sorted(completed, key=chapter_sort_key)), has_local_progress=True,
                             resume_from_arc=arc, resume_incomplete=not selected.is_complete)

"""Plain library presentation and local filtering; no storage or Kivy dependency."""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

from .theme import C_DANGER_TEXT, C_MUTED, C_PRIMARY, C_SUCCESS_TEXT, C_WARNING_TEXT

_OMNIBUS_FILENAME_RE = re.compile(
    r'^ReZero_(?:(?P<source>WCT|Syosetu)_)?Arc(?P<arc>\d+)_Omnibus\.epub$',
    re.IGNORECASE,
)
_OMNIBUS_TITLE_CACHE: dict = {}


@dataclass(frozen=True)
class LibraryEntry:
    data: dict
    search_text: str
    complete: bool
    entry_kind: str = 'chapter'


@dataclass(frozen=True)
class OmnibusRecord:
    path: str
    filename: str
    source_type: str
    arc_number: int
    title: str
    size_bytes: int
    modified_ts: float


def search_text(value):
    return unicodedata.normalize('NFKC', str(value)).casefold().replace('\u0307', '').replace('ı', 'i')


def _format_file_size(size_bytes: int) -> str:
    size = max(0, int(size_bytes or 0))
    if size >= 1024 * 1024:
        return f'{size / (1024 * 1024):.1f} MB'
    if size >= 1024:
        return f'{max(1, round(size / 1024))} KB'
    return f'{size} B'


def _read_epub_title_cached(path: Path, mtime_ns: int, size_bytes: int) -> str:
    key = (str(path), mtime_ns, size_bytes)
    cached = _OMNIBUS_TITLE_CACHE.get(key)
    if cached is not None:
        return cached
    title = ''
    try:
        with zipfile.ZipFile(path, 'r') as zf:
            opf_name = next((n for n in zf.namelist() if n.endswith('.opf')), None)
            if opf_name:
                raw = zf.read(opf_name)
                root = ET.fromstring(raw)
                for elem in root.iter():
                    if elem.tag.endswith('}title') or elem.tag == 'title':
                        txt = (elem.text or '').strip()
                        if txt:
                            title = txt
                            break
    except Exception:
        title = ''
    if len(_OMNIBUS_TITLE_CACHE) > 128:
        _OMNIBUS_TITLE_CACHE.clear()
    _OMNIBUS_TITLE_CACHE[key] = title
    return title


def list_omnibus_records(epub_dir) -> list:
    """Scan ``epub_dir`` for generated ``*_Omnibus.epub`` books sorted newest first."""
    root = Path(epub_dir)
    if not root.is_dir():
        return []
    records = []
    try:
        candidates = list(root.iterdir())
    except OSError:
        return []
    for entry in candidates:
        if not entry.is_file() or not entry.name.lower().endswith('_omnibus.epub'):
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        if st.st_size <= 0:
            continue
        match = _OMNIBUS_FILENAME_RE.match(entry.name)
        src_raw = (match.group('source') if match and match.group('source') else '').lower()
        source_type = 'wct' if src_raw == 'wct' else ('syosetu' if src_raw == 'syosetu' else '')
        arc_number = int(match.group('arc')) if match else 0
        title = _read_epub_title_cached(entry, st.st_mtime_ns, st.st_size)
        if not title:
            src_lbl = 'WCT' if source_type == 'wct' else ('Syosetu' if source_type == 'syosetu' else 'EPUB')
            title = f'Re:Zero Arc {arc_number} · Omnibus ({src_lbl})' if arc_number > 0 else entry.stem
        records.append(OmnibusRecord(
            path=str(entry),
            filename=entry.name,
            source_type=source_type,
            arc_number=arc_number,
            title=title,
            size_bytes=int(st.st_size),
            modified_ts=float(st.st_mtime),
        ))
    records.sort(key=lambda r: (-r.modified_ts, -r.arc_number, r.filename))
    return records


def omnibus_entry(record: OmnibusRecord, callback):
    source = 'WCT' if record.source_type == 'wct' else ('Syosetu' if record.source_type == 'syosetu' else 'EPUB')
    identity = (
        f'Arc {record.arc_number} · Omnibus EPUB · {source}'
        if record.arc_number > 0
        else f'Omnibus EPUB · {source}'
    )
    date_txt = datetime.fromtimestamp(record.modified_ts).strftime('%d.%m.%Y') if record.modified_ts > 0 else ''
    size_txt = _format_file_size(record.size_bytes)
    sub = f'{size_txt} · {date_txt}' if date_txt else size_txt
    data = {
        'chapter_id': f'omnibus::{record.filename}',
        'chapter_key': f'Arc {record.arc_number}' if record.arc_number > 0 else 'Omnibus',
        'source_type': record.source_type,
        'arc_number': record.arc_number,
        'source_label': source,
        'progress_percent': 100,
        'head_text': record.title,
        'identity_text': identity,
        'sub_text': sub,
        'badge_text': 'OMNIBUS',
        'status_color': C_PRIMARY,
        'can_read': True,
        'action_callback': callback,
        'record_token': record,
        'is_read': False,
        'entry_kind': 'omnibus',
    }
    haystack = ' '.join((record.title, identity, record.filename, 'omnibus', source))
    return LibraryEntry(data, search_text(haystack), True, entry_kind='omnibus')


def filter_omnibus_entries(entries, query=''):
    terms = search_text(query).split()
    return [entry for entry in entries if all(term in entry.search_text for term in terms)]


def library_entry(summary, callback, *, is_read: bool = False):
    title = summary.translated_chapter_title or summary.chapter_title or summary.chapter_id
    source = 'WCT' if summary.source_type == 'wct' else 'Syosetu'
    identity = f'Arc {summary.arc_number} · Bölüm {summary.chapter_key or summary.chapter_id} · {source}'
    status, color = {
        'completed': ('TAMAM', C_SUCCESS_TEXT), 'in_progress': ('DEVAM', C_WARNING_TEXT),
        'interrupted': ('YARIM', C_WARNING_TEXT), 'failed': ('HATA', C_DANGER_TEXT),
        'pending': ('BEKLİYOR', C_MUTED),
    }.get(summary.status, (str(summary.status).upper(), C_MUTED))
    for field, label in (('title_status', 'BAŞLIK'), ('arc_title_status', 'ARC'),
                         ('epub_status', 'EPUB'), ('export_status', 'AKTARIM')):
        if getattr(summary, field, '') == 'failed':
            status, color = label + ' HATASI', C_DANGER_TEXT
            break
    if is_read:
        status = f'{status} · ✓ OKUNDU'
    data = {'chapter_id': summary.chapter_id, 'chapter_key': summary.chapter_key,
            'source_type': summary.source_type, 'arc_number': summary.arc_number,
            'source_label': source, 'progress_percent': int(summary.progress_percent),
            'head_text': title, 'identity_text': identity,
            'sub_text': f'%{int(summary.progress_percent)} · {summary.current_index}/{summary.total_paragraphs} paragraf',
            'badge_text': status, 'status_color': color, 'can_read': summary.is_complete,
            'action_callback': callback, 'record_token': summary, 'is_read': bool(is_read),
            'entry_kind': 'chapter'}
    return LibraryEntry(data, search_text(' '.join((title, summary.chapter_title,
                        identity, summary.chapter_id, status))), summary.is_complete)


def filter_entries(entries, query='', status='all'):
    terms = search_text(query).split()
    return [entry for entry in entries
            if (status == 'all' or (status == 'completed' and entry.complete)
                or (status == 'incomplete' and not entry.complete)
                or (status == 'omnibus' and entry.entry_kind == 'omnibus'))
            and all(term in entry.search_text for term in terms)]

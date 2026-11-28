"""Plain library presentation and local filtering; no storage or Kivy dependency."""
from dataclasses import dataclass
import unicodedata

from .theme import C_DANGER_TEXT, C_MUTED, C_SUCCESS_TEXT, C_WARNING_TEXT


@dataclass(frozen=True)
class LibraryEntry:
    data: dict
    search_text: str
    complete: bool


def search_text(value):
    return unicodedata.normalize('NFKC', str(value)).casefold().replace('\u0307', '').replace('ı', 'i')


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
            'action_callback': callback, 'record_token': summary, 'is_read': bool(is_read)}
    return LibraryEntry(data, search_text(' '.join((title, summary.chapter_title,
                        identity, summary.chapter_id, status))), summary.is_complete)


def filter_entries(entries, query='', status='all'):
    terms = search_text(query).split()
    return [entry for entry in entries
            if (status == 'all' or (status == 'completed' and entry.complete)
                or (status == 'incomplete' and not entry.complete))
            and all(term in entry.search_text for term in terms)]

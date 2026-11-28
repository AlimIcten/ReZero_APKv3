"""Durable publication snapshots and notification outbox, never translation state."""
import time
from pathlib import Path

from .chapter_identity import ChapterKey, chapter_sort_key
from .state_file import StateFile

SOURCES = ('wct', 'syosetu')


def _validate(data):
    if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1:
        raise ValueError('Yayın takip kaydı sürümü geçersiz; dosya korundu.')
    if not isinstance(data.get('sources'), dict) or not isinstance(data.get('pending'), list):
        raise ValueError('Yayın takip kaydı geçersiz.')
    for name, source in data['sources'].items():
        if name not in SOURCES or not isinstance(source, dict):
            raise ValueError('Yayın takip kaynağı geçersiz.')
        if 'arc' in source:
            if type(source['arc']) is not int or source['arc'] < 1 or not isinstance(source.get('keys'), list):
                raise ValueError('Yayın snapshot değeri geçersiz.')
            for key in source['keys']:
                ChapterKey.parse(key)
    for event in data['pending']:
        if not isinstance(event, dict) or event.get('source') not in SOURCES or type(event.get('arc')) is not int or event['arc'] < 1:
            raise ValueError('Bekleyen yayın olayı geçersiz.')
        ChapterKey.parse(event.get('key', ''))
    for obj in (data, *data['sources'].values()):
        for key in ('last_attempt_ts', 'last_success_ts', 'last_posted_ts'):
            if key in obj and (type(obj[key]) is not int or obj[key] < 0):
                raise ValueError('Yayın kontrol zamanı geçersiz.')


def notification_text(events):
    if not events:
        return '', ''
    first = events[0]
    label = 'WCT' if first['source'] == 'wct' else 'Syosetu'
    title = f"Yeni {label} Bölümü (Arc {first['arc']} Bölüm {first['key']})"
    if len(events) > 1:
        title = f'Yeni Re:Zero Bölümleri ({len(events)})'
    details = [f"{'WCT' if e['source'] == 'wct' else 'Syosetu'}: Arc {e['arc']} Bölüm {e['key']}" for e in events[:3]]
    return title, '; '.join(details) + (f' (+{len(events)-3})' if len(events) > 3 else '')


class ReleaseTracker:
    def __init__(self, root):
        self.path = Path(root) / 'release_tracker.json'
        self.file = StateFile(self.path, lambda: {'version': 1, 'sources': {}, 'pending': []}, _validate)

    def status(self):
        return self.file.read()

    def pending(self):
        return self.status()['pending']

    def observe(self, snapshots, *, now=None, legacy=None, cancel_event=None):
        now = int(time.time()) if now is None else now
        legacy = legacy or {}

        def commit(data):
            data['last_attempt_ts'] = now
            successful = set()
            for source in SOURCES:
                previous = data['sources'].setdefault(source, {})
                previous['last_attempt_ts'] = now
                if source not in snapshots:
                    previous['error'] = 'source_unavailable'
                    continue
                arc, raw_keys = snapshots[source]
                if type(arc) is not int or arc < 1 or not raw_keys:
                    raise ValueError('Boş veya geçersiz yayın snapshot kaydedilemez.')
                keys = {str(ChapterKey.parse(k)) for k in raw_keys}
                old_arc = previous.get('arc')
                if old_arc is not None and arc < old_arc:
                    previous['error'] = 'arc_regression'
                    continue
                if old_arc == arc:
                    observed = set(previous['keys'])
                    added = keys - observed
                elif old_arc is not None:
                    observed, added = set(), keys
                else:
                    observed, added = set(), set()  # Fresh install: silent baseline.
                    short = 'wct' if source == 'wct' else 'syo'
                    field = f'seen_{short}_arc{arc}'
                    if field in legacy:
                        try:
                            boundary = chapter_sort_key(legacy[field])
                        except (TypeError, ValueError):
                            boundary = None
                        if boundary is not None:
                            added = {k for k in keys if chapter_sort_key(k) > boundary}
                    elif any(k.startswith(f'seen_{short}_arc') and k[len(f'seen_{short}_arc'):].isdigit()
                             and int(k[len(f'seen_{short}_arc'):]) < arc for k in legacy):
                        added = keys
                pending = {(e['source'], e['arc'], e['key']) for e in data['pending']}
                for key in sorted(added, key=chapter_sort_key):
                    if (source, arc, key) not in pending:
                        data['pending'].append({'source': source, 'arc': arc, 'key': key})
                previous.update(arc=arc, keys=sorted(observed | keys, key=chapter_sort_key),
                                last_success_ts=now, error='')
                successful.add(source)
            if successful == set(SOURCES):
                data['last_success_ts'] = now
            return successful
        return self.file.update(commit, cancel_event)

    def deliver(self, send):
        """Serialize short Android posting/ack. Failures retain the entire outbox.

        A crash after notify but before ack may repost the same fixed Android ID;
        posting does not prove the user read it. No network call runs in this lock.
        """
        def commit(data):
            if not data['pending']:
                return True
            title, body = notification_text(data['pending'])
            if send(title, body) is not True:
                return False
            data['pending'] = []
            data['last_posted_ts'] = int(time.time())
            return True
        return self.file.update(commit)

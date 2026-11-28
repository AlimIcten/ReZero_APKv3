"""Opt-in WCT/Syosetu acceptance, isolated from user data and offline tests.

No network or application imports occur without --live. The API key is read
only from EMT_ACCEPTANCE_API_KEY and is never persisted in the config/report.
"""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def chapter_selection(value):
    if not re.fullmatch(r'[1-9][0-9]*:[0-9]+(?:\.[0-9]+|[A-Za-z])?', value):
        raise argparse.ArgumentTypeError('ARC:BÖLÜM bekleniyor; örnek biçim: 7:75B veya 7:11.5')
    arc, key = value.split(':')
    return int(arc), key


class PostLimit:
    """Count every physical dispatch, including fallback and failed POSTs."""
    def __init__(self, maximum, post, cancel_event):
        self.maximum, self.post, self.cancel_event = maximum, post, cancel_event
        self.count = 0
        self.limit_reached = False
        self._lock = threading.Lock()

    def __call__(self, *args, **kwargs):
        from src.exceptions import TranslationCancelledError
        with self._lock:
            if self.cancel_event.is_set() or self.count >= self.maximum:
                self.limit_reached = self.count >= self.maximum
                self.cancel_event.set()
                raise TranslationCancelledError(message='Canlı kabul POST sınırında durdu.')
            self.count += 1
        return self.post(*args, **kwargs)


def inspect_epub(path):
    """Structural acceptance; a real reader and language review remain manual."""
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() or archive.read('mimetype') != b'application/epub+zip':
            return False
        container = ET.fromstring(archive.read('META-INF/container.xml'))
        roots = container.findall('.//{*}rootfile')
        if not roots:
            return False
        package = ET.fromstring(archive.read(roots[0].attrib['full-path']))
        if not package.findall('.//{*}spine/{*}itemref'):
            return False
        documents = [name for name in archive.namelist() if name.endswith('.xhtml')]
        if not documents:
            return False
        for name in documents:
            ET.fromstring(archive.read(name))
    return True


async def run_sources(session, selections, report):
    from src.chapter_identity import normalize_chapter_key
    from src.epub_builder import get_epub_path
    for source, (arc, raw_key) in selections.items():
        key = normalize_chapter_key(raw_key)
        entry = {'source': source, 'arc': arc, 'chapter_key': key, 'passed': False}
        report['chapters'].append(entry)
        pipeline = session.create_pipeline()
        parameters = dict(arc_number=arc, relative_index=key, source=source, allow_fallback=False)
        entry['pipeline_completed'] = await pipeline.translate_chapter(**parameters)
        state = pipeline.checkpoint.load_chapter(arc, key, source=source)
        if state is None:
            entry['error_type'] = 'MissingCheckpoint'
            return
        entry.update(source_matches=state.source_type == source,
                     paragraphs=state.total_paragraphs,
                     translated_paragraphs=sum(bool(text.strip()) for text in state.translated_paragraphs),
                     title_status=state.title_status, arc_title_status=state.arc_title_status,
                     text_status=state.text_status, epub_status=state.epub_status)
        epub = get_epub_path(state, pipeline.config.output.epub_dir, key)
        entry['epub_valid'] = epub.is_file() and inspect_epub(epub)
        if entry['epub_valid']:
            entry['epub_file'] = str(epub.relative_to(session.paths[1]))
            entry['epub_sha256'] = hashlib.sha256(epub.read_bytes()).hexdigest()
        completed = (entry['pipeline_completed'] and state.is_complete and entry['source_matches']
                     and state.total_paragraphs > 0
                     and entry['translated_paragraphs'] == state.total_paragraphs and entry['epub_valid'])
        if not completed:
            return
        before = session.post_json.count
        entry['repeat_completed'] = await session.create_pipeline().translate_chapter(**parameters)
        entry['repeat_without_post'] = before == session.post_json.count
        entry['passed'] = entry['repeat_completed'] and entry['repeat_without_post']
        if not entry['passed']:
            return


def run_acceptance(options, key, *, post=None):
    """Run only after caller authorization; injectable transport is for offline tests."""
    if not options.live:
        raise ValueError('Canlı kabul için --live gerekli.')
    if not key or any(c in key for c in ',\n\r\x00'):
        raise ValueError('EMT_ACCEPTANCE_API_KEY tek bir anahtar içermeli.')
    destination = options.destination.absolute()
    # Refuse existing paths before importing code that creates logs or settings.
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    report = {'version': 1, 'started_at_utc': datetime.now(timezone.utc).isoformat(),
              'model': options.model, 'max_posts': options.max_posts, 'posts_dispatched': 0,
              'passed': False, 'status': 'failed', 'chapters': [],
              'scope': 'Live source/Gemini pipeline and EPUB structure; reader/language/device acceptance pending.'}
    previous_cwd = Path.cwd()
    environment_names = ('KIVY_HOME', 'KIVY_NO_ARGS', 'KIVY_NO_CONSOLELOG')
    previous_environment = {name: os.environ.get(name) for name in environment_names}
    started = time.monotonic()
    limiter = None
    try:
        os.chdir(destination)
        os.environ.update(KIVY_HOME=str(destination / 'kivy'), KIVY_NO_ARGS='1', KIVY_NO_CONSOLELOG='1')
        from src.session import AppSession
        from src.gemini_client import post_json_sync
        from src.exceptions import TranslationCancelledError
        # Keyless config; private environment exists only in this session.
        (destination / 'config.json').write_text(json.dumps({
            'models': [options.model], 'source_settings': {'auto_fallback': False},
            'api_budgets': {'daily_limit': options.max_posts},
        }) + '\n', encoding='utf-8')
        with AppSession(destination, environment={'GEMINI_API_KEYS': key,
                        'GEMINI_API_MODELS': options.model}) as session:
            limiter = PostLimit(options.max_posts, post or post_json_sync, session.cancel_event)
            session.post_json = limiter
            try:
                asyncio.run(asyncio.wait_for(run_sources(session, {'wct': options.wct,
                    'syosetu': options.syosetu}, report), timeout=options.timeout))
                report['passed'] = len(report['chapters']) == 2 and all(c['passed'] for c in report['chapters'])
                report['status'] = 'passed' if report['passed'] else 'failed'
            except TranslationCancelledError:
                report['status'] = 'post_limit' if limiter.limit_reached else 'cancelled'
            except asyncio.TimeoutError:
                report['status'] = 'timeout'
            finally:
                session.cancel_event.set()
    except KeyboardInterrupt:
        report['status'] = 'interrupted'
    except Exception as exc:
        # Exception messages may contain source text or credentials.
        report['error_type'] = type(exc).__name__
    finally:
        report['posts_dispatched'] = limiter.count if limiter else 0
        report['duration_seconds'] = round(time.monotonic() - started, 3)
        report['source_sha256'] = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                                  for path in sorted((ROOT / 'src').rglob('*.py'))}
        os.chdir(previous_cwd)
        for name, value in previous_environment.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        (destination / 'acceptance-report.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='Gerçek ağ/API çağrılarını açıkça etkinleştirir.')
    parser.add_argument('--destination', required=True, type=Path, help='Yeni test veri klasörü; mevcut yol reddedilir.')
    parser.add_argument('--model', required=True, help='Hesabınızda kullanılabilir tam model kimliği.')
    parser.add_argument('--wct', required=True, type=chapter_selection, help='ARC:BÖLÜM')
    parser.add_argument('--syosetu', required=True, type=chapter_selection, help='ARC:BÖLÜM')
    parser.add_argument('--max-posts', required=True, type=int, help='İki bölümün toplam fiziksel POST sınırı.')
    parser.add_argument('--timeout', type=int, default=1800, help='İş zaman sınırı (saniye); etkin HTTP kendi timeoutunu bekler.')
    options = parser.parse_args(argv)
    if not options.live:
        parser.error('Ağ/API kullanımı için --live gerekli; henüz hiçbir çağrı yapılmadı.')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,119}', options.model):
        parser.error('Model kimliği geçersiz.')
    if options.max_posts < 1 or options.timeout < 1:
        parser.error('POST ve zaman sınırı pozitif olmalı.')
    try:
        report = run_acceptance(options, os.environ.get('EMT_ACCEPTANCE_API_KEY', ''))
    except (OSError, ValueError):
        parser.error('Anahtar eksik/geçersiz veya hedef yol oluşturulamadı; mevcut hedef kullanılmaz.')
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

"""Desktop Kivy UI timings with synthetic sessions; never use phone/API data.

Import/window warmup is excluded. Reports measure fresh layout construction,
real tab actions, library refresh and scroll drawing; not Android startup/FPS.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc
import traceback
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def measure(action, repeats):
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        action()
        samples.append((time.perf_counter() - start) * 1000)
    return summarize(samples)


def summarize(samples):
    ordered = sorted(samples)
    return {'median_ms': round(statistics.median(samples), 3),
            'p95_ms': round(ordered[math.ceil(.95 * len(samples)) - 1], 3),
            'samples_ms': [round(value, 3) for value in samples]}


def seed_chapters(manager, chapters):
    for index in range(chapters):
        key = ('0', '11.5', '75B')[index] if index < 3 else str(index + 100)
        state = manager.create_state('arc7_chapter' + key, ['Source.'] * 2,
            chapter_title='Örnek uzun bölüm başlığı İ/ı 日本語 ' + key, source_type='wct')
        (manager.checkpoint_dir / (state.chapter_id + '.json')).write_text(json.dumps(state.to_dict()))


@contextmanager
def synthetic_layout(root, *, width=360, height=800, fontscale=1, chapters=0):
    import main
    from kivy.app import App
    from kivy.core.window import Window
    from kivy.metrics import Metrics
    from src.session import AppSession
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / 'glossary.json').write_text('{"terms":{"Subaru":"Subaru"}}')
    (root / 'config.json').write_text(json.dumps({
        'models': ['ui-fixture-model'], 'api_keys': [],
        'glossary': {'path': str(root / 'glossary.json')},
        'output': {'checkpoint_dir': str(root / 'checkpoints'),
                   'epub_dir': str(root / 'output'), 'log_dir': str(root / 'logs')}}))
    (root / 'user_settings.json').write_text('{"update_check_interval_hours":0}')
    (root / 'app_update_state.json').write_text(json.dumps({'schema_version': 1, 'last_check_ts': time.time()}))
    (root / 'glossary_sync_state.json').write_text(json.dumps({
        'schema_version': 1,
        'last_sync_at': time.time(),
        'mos_etag': '',
        'mos_hash': '',
        'wct_cursor': None,
        'syosetu_cursor': None,
        'last_summary': {},
    }))
    session = AppSession(root, environment={}, platform_name='linux')
    manager = session.checkpoint_manager()
    seed_chapters(manager, chapters)
    old_size, old_scale, old_density = Window.size, Metrics.fontscale, Metrics.density
    if Metrics.density != 1:
        Metrics.density = 1
    if Metrics.fontscale != fontscale:
        Metrics.fontscale = fontscale
    if tuple(Window.size) != (width, height):
        Window.size = (width, height)
    layout = None
    previous_app = App.get_running_app()
    try:
        layout = main.EMTAppLayout(services=session)
        layout.size = (width, height)
        Window.add_widget(layout)
        layout._ui_jobs.unschedule(layout._deferred_init)
        layout._deferred_init(0)
        yield layout
    finally:
        try:
            if layout is not None:
                app = main.EMTTranslatorApp(services=session)
                app.root = layout
                try:
                    app.on_stop()
                finally:
                    app.root = None
                    Window.remove_widget(layout)
        finally:
            # App.__init__ publishes itself globally, even without App.run().
            # A cleanup-only App must not retain the closed tree across trials.
            App._running_app = previous_app
            session.close()
            if tuple(Window.size) != tuple(old_size):
                Window.size = old_size
            if Metrics.fontscale != old_scale:
                Metrics.fontscale = old_scale
            if Metrics.density != old_density:
                Metrics.density = old_density


def settle():
    from kivy.clock import Clock
    from kivy.core.window import Window
    from kivy.lang import Builder
    # Tick twice for nested layout/texture triggers, then draw once. maxfps=0
    # prevents the clock's sleep from dominating CPU/UI-action measurements.
    Clock.tick()
    Builder.sync()
    Clock.tick()
    Builder.sync()
    Clock.tick_draw()
    Builder.sync()
    Window.dispatch('on_draw')
    Window.flip()


def tab_cycle(layout):
    for screen in ('toc', 'library', 'models', 'settings', 'translate'):
        layout.switch_tab(screen)
        settle()


def library_scroller(layout):
    from kivy.uix.scrollview import ScrollView
    # TextInput also has scroll_y; it is not the library viewport.
    return next(child for child in layout.library_screen.walk()
                if isinstance(child, ScrollView))


def benchmark(work, *, repeats=30, chapters=30, preview=None):
    import main
    from kivy.core.window import Window
    from kivy.metrics import Metrics
    main._init_cjk_font_safe()
    results = []
    with synthetic_layout(work / 'warmup'):
        settle()
    for width, height, scale in ((360, 800, 1), (412, 915, 1), (360, 640, 1.5)):
        print(f'UI measurement {width}x{height}, fontscale={scale}', file=sys.__stdout__, flush=True)
        case = work / f'{width}-{height}-{scale}'
        Window.size = (width, height)
        Metrics.density, Metrics.fontscale = 1, scale
        with synthetic_layout(case / 'case-warmup', width=width, height=height, fontscale=scale):
            settle()
        builds, first_tabs = [], []
        for index in range(repeats):
            start = time.perf_counter()
            with synthetic_layout(case / str(index), width=width, height=height, fontscale=scale) as layout:
                settle()
                builds.append((time.perf_counter() - start) * 1000)
                # Keep startup's empty fixture unchanged, then populate the
                # same catalog used for the warm interaction measurements.
                manager = layout.services.checkpoint_manager()
                seed_chapters(manager, chapters)
                manager.list_summaries()
                start = time.perf_counter()
                tab_cycle(layout)
                first_tabs.append((time.perf_counter() - start) * 1000)
            del layout
            settle()
            gc.collect()
        with synthetic_layout(case / 'interactions', width=width, height=height,
                              fontscale=scale, chapters=chapters) as layout:
            print('Fresh layout samples complete', file=sys.__stdout__, flush=True)
            settle()
            # Measure first entry above on every fresh layout. The warm metric
            # must not mix one cold construction with 29 repeated interactions.
            tab_cycle(layout)
            tab_result = measure(lambda: tab_cycle(layout), repeats)
            layout.switch_tab('library'); settle()
            refresh = measure(lambda: (layout.refresh_library_list(), settle()), repeats)
            scroll = library_scroller(layout)
            position = [0]
            def scroll_action():
                position[0] += 1
                scroll.scroll_y = (position[0] % 10) / 9
                settle()
            scroll_result = measure(scroll_action, repeats)
            layout.switch_tab('translate'); settle()
            widgets_before = sum(1 for _ in layout.walk())
            callbacks_before = len(layout._ui_jobs._callbacks)
            tracemalloc.start()
            gc.collect()
            initial = tracemalloc.get_traced_memory()[0]
            for _ in range(50):
                layout.switch_tab('settings'); settle()
                layout.switch_tab('translate'); settle()
            gc.collect()
            retained, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            stability = {'cycles': 50, 'widgets_before': widgets_before,
                'widgets_after': sum(1 for _ in layout.walk()),
                'callbacks_before': callbacks_before,
                'callbacks_after': len(layout._ui_jobs._callbacks),
                'retained_growth_bytes': retained - initial, 'traced_peak_bytes': peak}
            if preview is not None and width == 360 and height == 800:
                layout.switch_tab('translate'); settle()
                layout.export_to_png(str(preview))
            results.append({'width_dp': width, 'height_dp': height, 'fontscale': scale,
                'chapters': chapters, 'fresh_layout_chapters': 0,
                'first_tab_chapters': chapters, 'fresh_layout': summarize(builds),
                'first_tab_cycle': summarize(first_tabs),
                'five_tab_cycle': tab_result, 'library_refresh': refresh,
                'scroll_draw': scroll_result, 'scroll_target': type(scroll).__name__, 'stability': stability})
            assert stability['widgets_after'] == widgets_before, stability
            assert stability['callbacks_after'] == callbacks_before, stability
        del layout, scroll
        settle()
        gc.collect()
    return {'python': platform.python_version(), 'platform': platform.platform(),
        'measured_at_utc': datetime.now(timezone.utc).isoformat(), 'benchmark_protocol': 5,
        'benchmark_source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'scope': 'Desktop Kivy, fixed window/fontscale per case, warmed imports/fonts; synthetic data; fresh layout includes fixture/session setup. First tab cycles measured independently on every fresh layout; warm cycles measured after first entry. Closed trial App/root references released before the next timed trial. Not Android startup or frame pacing.',
        'repeats': repeats, 'vsync_requested': 0, 'provider_posts': 0, 'results': results,
        'source_sha256': {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in ('main.py', 'src/ui/widgets.py', 'src/ui/views.py')}}


def main():
    global ROOT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--repeats', type=int, default=30)
    parser.add_argument('--chapters', type=int, default=30)
    parser.add_argument('--preview', type=Path)
    parser.add_argument('--source-root', type=Path, default=ROOT,
                        help='Read-only application source root for matched baseline comparisons')
    args = parser.parse_args()
    if args.repeats < 1 or args.chapters < 0:
        parser.error('repeats must be positive and chapters nonnegative')
    ROOT = args.source_root.resolve()
    if not (ROOT / 'main.py').is_file() or not (ROOT / 'src/ui/widgets.py').is_file():
        parser.error('application source root is incomplete')
    report = args.report.resolve()
    preview = args.preview.resolve() if args.preview else None
    previous = Path.cwd()
    with tempfile.TemporaryDirectory(prefix='emt-ui-benchmark-') as directory:
        work = Path(directory)
        try:
            os.chdir(work)
            os.environ.update(KIVY_NO_ARGS='1', KIVY_NO_CONSOLELOG='1',
                              KIVY_HOME=str(work / 'kivy'), KIVY_METRICS_DENSITY='1')
            sys.path.insert(0, str(ROOT))
            from kivy.config import Config
            Config.set('graphics', 'maxfps', '0')
            Config.set('graphics', 'vsync', '0')
            with patch('socket.create_connection', side_effect=AssertionError('Unexpected external network')):
                data = benchmark(work, repeats=args.repeats, chapters=args.chapters, preview=preview)
        finally:
            os.chdir(previous)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(data, indent=2) + '\n')
    print(json.dumps({key: value for key, value in data.items() if key != 'results'}), file=sys.__stdout__)


if __name__ == '__main__':
    try:
        main()
    except BaseException:
        traceback.print_exc(file=sys.__stderr__)
        raise

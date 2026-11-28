"""Matched synthetic library refresh/scroll timings; no user data or provider API.

Run the same script and counts before/after UI changes. Synthetic chapter bodies
have two paragraphs; timings do not claim real-device startup or large-body I/O.
"""
import argparse
from datetime import datetime, timezone
import gc
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--counts', nargs='+', type=int, default=[100, 1000])
    parser.add_argument('--repeats', type=int, default=30)
    parser.add_argument('--source-root', type=Path, default=ROOT)
    parser.add_argument('--scroll-only', action='store_true', help='Revalidate scrolling without repeating unchanged refresh timings')
    args = parser.parse_args()
    if args.repeats < 30 or any(count < 1 for count in args.counts):
        parser.error('At least 30 samples and positive chapter counts are required')
    report = args.report.resolve()
    source = args.source_root.resolve()
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(source))
    previous = Path.cwd()
    results = []
    with tempfile.TemporaryDirectory(prefix='emt-library-ui-') as directory, \
            patch('socket.create_connection', side_effect=AssertionError('Unexpected network')):
        work = Path(directory)
        try:
            os.chdir(work)
            os.environ.update(KIVY_HOME=str(work / 'kivy'), KIVY_NO_ARGS='1', KIVY_NO_CONSOLELOG='1')
            from kivy.config import Config
            Config.set('graphics', 'maxfps', '0')
            Config.set('graphics', 'vsync', '0')
            import main as app
            app._init_cjk_font_safe()
            from tools.benchmark_ui import measure, settle, synthetic_layout, library_scroller
            def draw():
                # Two passes also settle nested recycle/texture layout triggers.
                settle()
                settle()
            with synthetic_layout(work / 'warmup'):
                draw()
            for count in args.counts:
                print(f'Library {count}: setup', file=sys.__stdout__, flush=True)
                with synthetic_layout(work / str(count), chapters=count) as layout:
                    layout.switch_tab('library')
                    draw()
                    scroller = library_scroller(layout)
                    calls = [0]
                    def refresh():
                        calls[0] += 1
                        layout.refresh_library_list()
                        draw()
                        if calls[0] % 5 == 0:
                            print(f'Library {count}: refresh {calls[0]}/{args.repeats}', file=sys.__stdout__, flush=True)
                    refresh_result = None if args.scroll_only else measure(refresh, args.repeats)
                    position = [0]
                    def scroll():
                        position[0] += 1
                        scroller.scroll_y = (position[0] % 10) / 9
                        draw()
                    scroll_result = measure(scroll, args.repeats)
                    # Warm every sampled viewport before checking retained widgets.
                    for _ in range(10): scroll()
                    gc.collect()
                    widgets_before = sum(1 for _ in layout.library_screen.walk())
                    callbacks_before = len(layout._ui_jobs._callbacks)
                    for _ in range(50): scroll()
                    gc.collect()
                    stability = {'scroll_cycles': 50, 'widgets_before': widgets_before,
                        'widgets_after': sum(1 for _ in layout.library_screen.walk()),
                        'callbacks_before': callbacks_before, 'callbacks_after': len(layout._ui_jobs._callbacks)}
                    assert stability['widgets_after'] == widgets_before, stability
                    assert stability['callbacks_after'] == callbacks_before, stability
                    results.append({'chapters': count, 'width_dp': 360, 'height_dp': 800,
                        'fontscale': 1, 'paragraphs_per_chapter': 2,
                        'refresh': refresh_result, 'scroll_draw': scroll_result,
                        'scroll_target': type(scroller).__name__, 'stability': stability})
                gc.collect()
        finally:
            os.chdir(previous)
    data = {'protocol': 2, 'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'helper_sha256': hashlib.sha256((ROOT / 'tools/benchmark_ui.py').read_bytes()).hexdigest(),
        'source_sha256': {name: hashlib.sha256((source / name).read_bytes()).hexdigest()
                          for name in ('main.py', 'src/ui/views.py', 'src/ui/widgets.py')},
        'python': platform.python_version(), 'platform': platform.platform(),
        'measured_at_utc': datetime.now(timezone.utc).isoformat(), 'repeats': args.repeats,
        'LP_NUM_THREADS': os.environ.get('LP_NUM_THREADS'), 'provider_posts': 0,
        'scroll_only': args.scroll_only,
        'scope': 'Desktop Kivy; two-paragraph synthetic chapters, fixed 360x800/fontscale1, warm imports/fonts/index. Refresh includes production listing and rendered widgets. No Android result.',
        'results': results}
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(data, indent=2) + '\n')
    print('Library report complete', file=sys.__stdout__, flush=True)


if __name__ == '__main__':
    main()

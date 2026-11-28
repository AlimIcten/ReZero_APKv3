"""Synthetic checkpoint timings on the selected app filesystem; no API/user data."""
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import platform
import statistics
import tempfile
import time

from .exceptions import TranslationCancelledError


def check_cancelled(cancel_event):
    if cancel_event and cancel_event.is_set():
        raise TranslationCancelledError(message='Yerel hız testi iptal edildi.')


def measure(function, repeats, cancel_event=None):
    samples = []
    for _ in range(repeats):
        check_cancelled(cancel_event)
        start = time.perf_counter()
        function()
        samples.append((time.perf_counter() - start) * 1000)
    ordered = sorted(samples)
    return {'median_ms': round(statistics.median(samples), 3),
            'p95_ms': round(ordered[math.ceil(.95 * len(ordered)) - 1], 3),
            'max_ms': round(max(samples), 3), 'repeats': repeats,
            'samples_ms': [round(sample, 3) for sample in samples]}


def benchmark(root, counts, cold_repeats, repeats, *, cancel_event=None, log=None, progress=None):
    from .checkpoint import CheckpointManager
    root = Path(root)
    results = []
    for count in counts:
        check_cancelled(cancel_event)
        if progress:
            progress(f'{count} bölümlük geçici veri hazırlanıyor...')
        folder = root / str(count)
        manager = CheckpointManager(str(folder), log=log)
        paragraphs = ['A temporary source paragraph for checkpoint scaling.'] * 100
        for index in range(1, count + 1):
            check_cancelled(cancel_event)
            state = manager.create_state(f'arc7_chapter{index}', paragraphs, source_type='wct')
            (folder / f'{state.chapter_id}.json').write_text(
                json.dumps(state.to_dict(), ensure_ascii=False, indent=2), encoding='utf-8')
        source_bytes = sum(path.stat().st_size for path in folder.glob('*.json'))
        cold = measure(lambda: CheckpointManager(str(folder), log=log).list_summaries(), cold_repeats, cancel_event)
        manager.list_summaries()
        warm = measure(manager.list_summaries, repeats, cancel_event)
        state = manager.load('arc7_chapter1')

        def save_chunk():
            index = min(state.current_index, len(paragraphs) - 1)
            state.translated_paragraphs[index] = 'Geçici Türkçe paragraf.'
            state.current_index = index + 1
            state.status = 'in_progress'
            state.text_status = 'completed' if state.current_index == len(paragraphs) else 'pending'
            state.total_tokens += 10
            manager.save(state)

        write = measure(save_chunk, repeats, cancel_event)

        def save_then_list():
            save_chunk()
            manager.list_summaries()

        # Include deferred snapshot work: a faster save must not hide the cost
        # paid by the first library/statistics query after that save.
        write_and_list = measure(save_then_list, repeats, cancel_event)
        results.append({'chapters': count, 'paragraphs_per_chapter': len(paragraphs),
                        'source_bytes': source_bytes, 'first_listing_new_manager': cold,
                        'listing_warm': warm, 'chunk_save_with_backup_and_index': write,
                        'chunk_save_then_listing': write_and_list,
                        'save_scope': 'Production save; index work follows implementation. Save-then-list includes deferred snapshot work.'})
    return results


def run_checkpoint_benchmark(data_root, *, counts=(100, 1000, 5000), cold_repeats=10, repeats=30,
                             cancel_event=None, log=None, progress=None, runtime='unspecified'):
    """Publish a report only after completion; always remove synthetic fixtures."""
    from .config import _atomic_write_json, _settings_write_lock
    if (not counts or len(set(counts)) != len(counts)
            or any(type(count) is not int or count < 1 for count in counts)
            or type(cold_repeats) is not int or type(repeats) is not int
            or min(cold_repeats, repeats) < 1):
        raise ValueError('Bölüm/tekrar sayıları pozitif ve bölüm sayıları farklı olmalı.')
    check_cancelled(cancel_event)
    directory = Path(data_root) / 'diagnostics'
    directory.mkdir(parents=True, exist_ok=True)
    with _settings_write_lock(directory / 'checkpoint-benchmark', cancel_event):
        with tempfile.TemporaryDirectory(prefix='.checkpoint-measure-', dir=directory) as temporary:
            results = benchmark(Path(temporary), counts, cold_repeats, repeats,
                                cancel_event=cancel_event, log=log, progress=progress)
        check_cancelled(cancel_event)
        source = Path(__file__).with_name('checkpoint.py')
        report = {'measured_at_utc': datetime.now(timezone.utc).isoformat(),
                  'python': platform.python_version(), 'platform': platform.platform(),
                  'machine': platform.machine(), 'runtime': runtime,
                  'checkpoint_source_sha256': hashlib.sha256(source.read_bytes()).hexdigest() if source.is_file() else None,
                  'scope': 'Synthetic schema-4 data on app filesystem; new-manager cold, OS cache not cleared. Runtime label does not certify physical device, lock/crash or UI acceptance.',
                  'p95_method': 'nearest rank; low sample counts limit tail precision', 'results': results}
        _atomic_write_json(directory / 'checkpoint-performance.json', report)
    return report

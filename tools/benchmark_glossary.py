"""Compare frozen glossary behavior against indexed lookup and batch updates.

Synthetic 2.5k/10k/50k dictionaries only; no user data, network or API quota.
"""
import argparse
import gc
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import re
import statistics
import sys
import tempfile
import time
import tracemalloc
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('KIVY_NO_ARGS', '1')
from src.glossary import Glossary
from tools.glossary_reference import ReferenceGlossary
SOURCE_HASH = hashlib.sha256((ROOT / 'src/glossary.py').read_bytes()).hexdigest()
REFERENCE_HASH = hashlib.sha256((ROOT / 'tools/glossary_reference.py').read_bytes()).hexdigest()


def fixture(count):
    terms = {}
    for i in range(count - 8):
        name = f'Person{i:06d} Family' if i % 2 else f'創作{i:06d}'
        terms[name] = f'Terim{i}'
    terms.update({'Subaru': 'Subaru', 'Subaru Natsuki': 'Natsuki Subaru',
                  'Rem': 'Rem', 'Ram': 'Ram', 'Yang Sword': 'Yang Kılıcı',
                  'ナツキ・スバル': 'Natsuki Subaru', 'スバル': 'Subaru', '陽剣': 'Yang Kılıcı'})
    return {'terms': terms}


def measure(function, repeats):
    samples = []
    for _ in range(repeats):
        started = time.perf_counter()
        function()
        samples.append((time.perf_counter() - started) * 1000)
    return {'median_ms': round(statistics.median(samples), 4),
            'p95_ms': round(sorted(samples)[max(0, int(len(samples) * .95 + .999) - 1)], 4),
            'samples_ms': [round(n, 4) for n in samples]}


def build(cls, path):
    re.purge(); gc.collect()
    tracemalloc.start()
    started = time.perf_counter()
    glossary = cls(str(path))
    elapsed = (time.perf_counter() - started) * 1000
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return glossary, {'load_ms_with_tracing': round(elapsed, 3), 'retained_bytes': current, 'peak_bytes': peak}


def compare(root, count, repeats, batch_size):
    path = root / 'base.json'
    data = fixture(count)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    legacy, before_memory = build(ReferenceGlossary, path)
    indexed, after_memory = build(Glossary, path)
    rng = random.Random(142)
    keys = list(data['terms'])
    texts = [
        'Subaru Natsuki wielded the Yang Sword. Rem and Ram. ナツキ・スバルと陽剣。',
        'Ordinary prose without any known name. ' * 70,
        ('Person000001 Family 創作000002. ' * 60),
    ] + [' '.join(rng.sample(keys, 20)) for _ in range(40)]
    checks = 0
    for text in texts:
        if legacy.pre_process(text) != indexed.pre_process(text):
            raise AssertionError('Preprocess equivalence failed')
        for limit in (0, 1, 5, 30, count):
            if legacy.get_compact_context(text, limit) != indexed.get_compact_context(text, limit):
                raise AssertionError('Context equivalence failed')
            checks += 1
    lookup = {label: {'before': measure(lambda: legacy.get_compact_context(text), repeats),
                      'after': measure(lambda: indexed.get_compact_context(text), repeats)}
              for label, text in zip(('mixed', 'no_matches', 'repeated_matches'), texts)}
    # Manual callers previously rebuilt the whole regex/index for every term.
    # Compare one supported import batch, including atomic disk writes and all
    # temporary regex cache allocations, not just the final dictionary object.
    pairs = [(f'架空人物{i:04d}', f'Yeni Terim{i}') for i in range(batch_size)]
    updates = {}
    for name, instance in (('before', legacy), ('after', indexed)):
        re.purge(); gc.collect(); tracemalloc.start()
        started = time.perf_counter()
        added = ([pair for pair in pairs if instance.add_user_term(*pair)] if name == 'before'
                 else instance.add_user_terms(pairs))
        elapsed = (time.perf_counter() - started) * 1000
        current, peak = tracemalloc.get_traced_memory(); tracemalloc.stop()
        if added != pairs: raise AssertionError('Batch update rejected fixture terms')
        updates[name] = {'elapsed_ms_with_tracing': round(elapsed, 3),
                         'retained_bytes': current, 'peak_bytes': peak}
    if legacy.user_custom_terms != indexed.user_custom_terms:
        raise AssertionError('Batch update results differ')
    return {'terms': count, 'equivalence_checks': checks, 'lookup': lookup,
            'construction_memory': {'before': before_memory, 'after': after_memory},
            'manual_import_batch': {'pairs': batch_size, **updates}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, default=ROOT / 'docs/performance-glossary.json')
    parser.add_argument('--sizes', type=int, nargs='+', default=[2500, 10000, 50000])
    parser.add_argument('--repeats', type=int, default=30)
    parser.add_argument('--batch-size', type=int, default=10)
    args = parser.parse_args()
    if min(args.sizes) < 20 or args.repeats < 1 or args.batch_size < 1:
        parser.error('Sizes >= 20, repeats and batch size >= 1 required')
    results = []
    with tempfile.TemporaryDirectory(prefix='emt-glossary-benchmark-') as directory:
        root = Path(directory)
        with patch('src.glossary.get_platform_paths', return_value=(root,) * 5), \
                patch('tools.glossary_reference.get_platform_paths', return_value=(root,) * 5):
            for count in args.sizes:
                # Do not let the previous size's user imports affect the next.
                (root / 'user_glossary.json').unlink(missing_ok=True)
                results.append(compare(root, count, args.repeats, args.batch_size))
                print(f'{count} terms verified', flush=True)
    report = {'python': sys.version.split()[0], 'platform': platform.platform(),
              'glossary_source_sha256': SOURCE_HASH, 'reference_sha256': REFERENCE_HASH,
              'scope': 'Synthetic desktop fixture; no Android timing or semantic translation quality claim',
              'method': 'Frozen pre-change class; deterministic corpus; time without tracing for lookups, tracemalloc for load/import; regex cache purged before allocation samples',
              'results': results}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()

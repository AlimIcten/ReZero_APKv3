"""Geçici veride checkpoint ölçek ölçümü; kullanıcı verisini okumaz.

Soğuk = yeni manager; işletim sisteminin disk önbelleği boşaltılmaz.
Android'de uygulamanın Python ortamında ayrıca çalıştırılmalıdır.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def benchmark(root, counts, cold_repeats, repeats):
    # Logger dahil bütün yan etkiler geçici cwd altında kalır.
    from src.checkpoint_benchmark import benchmark as benchmark_checkpoints
    return benchmark_checkpoints(root, counts, cold_repeats, repeats)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--counts', type=int, nargs='+', default=[100, 1000, 5000])
    parser.add_argument('--cold-repeats', type=int, default=10)
    parser.add_argument('--repeats', type=int, default=30)
    parser.add_argument('--report', type=Path, default=ROOT / 'docs/performance-checkpoints.json')
    args = parser.parse_args()
    if min(args.counts) < 1 or min(args.cold_repeats, args.repeats) < 1:
        parser.error('Bölüm ve tekrar sayıları pozitif olmalı')
    report = args.report.resolve()
    previous_cwd = Path.cwd()
    with tempfile.TemporaryDirectory(prefix='emt-checkpoint-benchmark-') as directory:
        try:
            os.chdir(directory)
            os.environ['KIVY_NO_ARGS'] = '1'
            os.environ['KIVY_HOME'] = str(Path(directory) / 'kivy')
            os.environ['KIVY_NO_CONSOLELOG'] = '1'
            results = benchmark(Path(directory), args.counts, args.cold_repeats, args.repeats)
        finally:
            os.chdir(previous_cwd)
    from src import checkpoint
    data = {'measured_at_utc': datetime.now(timezone.utc).isoformat(),
            'python': platform.python_version(), 'platform': platform.platform(),
            'checkpoint_source_sha256': hashlib.sha256(Path(checkpoint.__file__).read_bytes()).hexdigest(),
            'scope': 'Synthetic schema-4 checkpoints on temporary local filesystem; new-manager cold, OS cache not cleared; not Android device validation.',
            'p95_method': 'nearest rank; low sample counts limit tail precision',
            'results': results}
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(data, ensure_ascii=False))


if __name__ == '__main__':
    main()

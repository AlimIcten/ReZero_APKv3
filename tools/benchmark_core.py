"""Small local performance baseline, isolated from user checkpoints/settings."""
import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.checkpoint import CheckpointManager
from src.glossary import Glossary


def measure(function, repeats=30):
    times = []
    for _ in range(repeats):
        start = time.perf_counter(); function(); times.append((time.perf_counter() - start) * 1000)
    return {'median_ms': round(statistics.median(times), 3), 'max_ms': round(max(times), 3), 'repeats': repeats}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--report', type=Path, default=ROOT / 'docs/performance-baseline.json')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        cp = CheckpointManager(str(root / 'cp'))
        for i in range(100):
            cp.save(cp.create_state(str(i), ['Source paragraph.'] * 100))
        result = {'environment': sys.version.split()[0], 'fixture': '100 chapters, 100 paragraphs each; bundled glossary; local filesystem',
            'checkpoint_summary_warm': measure(cp.list_summaries),
            'checkpoint_full_load': measure(cp.list_all, 10)}
        with patch('src.glossary.get_platform_paths', return_value=(root,) * 5):
            gl = Glossary(str(ROOT / 'glossary.json'))
        text = ('ナツキ・スバルはルプガナで死に戻りを経験した。 Subaru Natsuki Return by Death. ' * 50)
        result['glossary_terms'] = gl.get_stats().total_terms
        result['glossary_preprocess'] = measure(lambda: gl.pre_process(text))
        result['glossary_context'] = measure(lambda: gl.get_compact_context(text))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__': main()

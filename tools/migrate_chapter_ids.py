"""Report/apply explicit chapter identities; keep storage filenames and backups.

Default is read-only. Mapping JSON is {"old_storage_id": "exact_chapter_key"}.
Close other app processes before applying or restoring the schema backups.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.chapter_identity import normalize_chapter_key, split_chapter_id
from src.checkpoint import CheckpointManager, TranslationState


def migrate(directory, mapping=None, apply=False):
    root = Path(directory)
    if not root.is_dir():
        raise ValueError('Checkpoint dizini mevcut olmalı')
    mapping = {} if mapping is None else mapping
    if not isinstance(mapping, dict):
        raise ValueError('Kimlik eşleme dosyası JSON nesnesi olmalı')
    manager = CheckpointManager(str(root))
    states, errors = [], []
    # Dry-run never calls load/list APIs that can recover files/write indexes.
    with manager._mutation_lock():
        for path in sorted(root.glob('*.json')):
            if path.name.endswith('.backup.json') or path.name == manager.INDEX_FILENAME:
                continue
            try:
                states.append(manager._read_state(path))
            except Exception:
                errors.append({'file': path.name, 'error': 'Kayıt doğrulanamadı; dosya değiştirilmedi'})
    unknown = set(mapping) - {state.chapter_id for state in states}
    if unknown:
        errors.append({'error': 'Eşlemede bulunamayan kayıt kimliği var'})
    records = []
    for state in states:
        identity = split_chapter_id(state.chapter_id)
        if not identity:
            continue
        try:
            if state.chapter_id in mapping:
                mapped = normalize_chapter_key(mapping[state.chapter_id])
                if state._loaded_schema_version >= 4 and state.chapter_key != mapped:
                    errors.append({'file': state.chapter_id, 'error': 'Yeni modeldeki kimlik yeniden eşlenmedi; ayrı inceleme gerekiyor'})
                else:
                    state.chapter_key = mapped
            review = (state._loaded_schema_version < 4 and '.' in identity[1]
                      and state.chapter_key == identity[1] and state.chapter_id not in mapping)
            records.append({'storage_id': state.chapter_id, 'arc': identity[0],
                            'chapter_key': state.chapter_key, 'source': state.source_type, 'from_schema': state._loaded_schema_version,
                            'review_required': review})
        except ValueError:
            errors.append({'file': state.chapter_id, 'error': 'Eşlenen kimlik geçersiz'})
    counts = Counter((record['arc'], record['chapter_key'], record['source']) for record in records)
    if any(count > 1 for count in counts.values()):
        errors.append({'error': 'Aynı Arc/bölüm kimliğine birden fazla kayıt eşlendi; kayıtlar birleştirilmedi'})
    review_required = any(record['review_required'] for record in records)
    applied = 0
    if apply and not errors and not review_required:
        for state in states:
            if state._loaded_schema_version < TranslationState.schema_version:
                manager.save(state)
                applied += 1
    return {'schema_version': TranslationState.schema_version, 'records': records,
            'errors': errors, 'review_required': review_required, 'applied': applied,
            'policy': 'Per-file atomic/idempotent migration; storage filenames unchanged. No network/EPUB deletion.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint-dir', required=True, type=Path)
    parser.add_argument('--mapping', type=Path)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.report.resolve().parent == args.checkpoint_dir.resolve():
        parser.error('Rapor checkpoint dizini dışında olmalı')
    mapping = json.loads(args.mapping.read_text()) if args.mapping else None
    result = migrate(args.checkpoint_dir, mapping, args.apply)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(f"Kayıt: {len(result['records'])}; uygulanan: {result['applied']}; inceleme: {result['review_required']}; hata: {len(result['errors'])}")
    return 1 if result['errors'] or (args.apply and result['review_required']) else 0


if __name__ == '__main__':
    raise SystemExit(main())

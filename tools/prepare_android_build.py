"""Stage only application assets; never copy runtime config, secrets or progress.

Usage: python tools/prepare_android_build.py --destination /tmp/emt-android-build
Run buildozer from the resulting directory. Existing destinations are refused.
"""
import argparse
import configparser
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
KEY_PATTERN = re.compile(rb'AIza[0-9A-Za-z_-]{35}')


def verify(destination):
    destination = Path(destination)
    app = destination / 'app'
    manifest = json.loads((destination / 'build-manifest.json').read_text(encoding='utf-8'))
    if app.is_symlink() or any(path.is_symlink() for path in app.rglob('*')):
        raise ValueError('Derleme kaynağı sembolik bağlantı içeriyor.')
    actual = {str(path.relative_to(app)): path for path in app.rglob('*') if path.is_file()}
    if (not isinstance(manifest, dict) or manifest.get('version') != 1
            or not isinstance(manifest.get('files'), dict) or set(actual) != set(manifest['files'])):
        raise ValueError('Derleme kaynak listesi manifest ile eşleşmiyor.')
    for name, path in actual.items():
        if path.is_symlink() or path.resolve() != app.resolve() / name:
            raise ValueError('Derleme kaynağı sembolik bağlantı içeriyor.')
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest['files'][name] or KEY_PATTERN.search(data):
            raise ValueError(f'Derleme kaynağı değişmiş veya anahtar içeriyor: {name}')
    if hashlib.sha256((destination / 'buildozer.spec').read_bytes()).hexdigest() != manifest['buildozer_spec_sha256']:
        raise ValueError('Derleme ayarları manifest ile eşleşmiyor.')
    return manifest


def prepare(root, destination, *, p4a_source=None, build_cache=None,
            android_sdk=None, android_ndk=None, android_ant=None, test_build=False,
            storage_test_build=False):
    if test_build and storage_test_build:
        raise ValueError('Cihaz ve depolama kabul kimlikleri birlikte seçilemez.')
    root, destination = Path(root).resolve(), Path(destination).absolute()
    if destination.exists() or destination.is_symlink() or destination == root or destination in root.parents:
        raise ValueError('Derleme hedefi yeni, boş bir yol olmalıdır.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.emt-stage-', dir=destination.parent))
    try:
        app = temporary / 'app'; app.mkdir()
        files = [root / name for name in ('main.py', 'service/main.py', 'glossary.json',
                                          'icon/app.png', 'icon/presplash.png', 'fonts/emt_merged.ttf',
                                          'android_native/p4a_hook.py',
                                          'android_native/org/emt/background/TranslationForegroundService.java',
                                          'android_native/org/emt/background/UpdateCheckJobService.java',
                                          'android_native/org/emt/background/EpubContentProvider.java')]
        if (root / 'character_voices.json').is_file():
            files.append(root / 'character_voices.json')
        for directory in ('src', 'libs'):
            if not (root / directory).is_dir() or (root / directory).is_symlink():
                raise ValueError(f'Paket kaynağı eksik: {directory}')
            files.extend((root / directory).rglob('*.py'))
            files.extend((root / directory).rglob('*.typed'))
        for source in sorted(set(files)):
            relative = source.relative_to(root)
            if source.is_symlink() or source.resolve() != root / relative or not source.is_file():
                raise ValueError(f'Paket kaynağı normal dosya olmalıdır: {relative}')
            if any(part.startswith('.') or part == '__pycache__' for part in relative.parts):
                continue
            # Never print a matching value, even in a failed build log.
            if KEY_PATTERN.search(source.read_bytes()):
                raise ValueError(f'Paket kaynağında API anahtarı biçimi bulundu: {relative}')
            target = app / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        # ConfigManager supplies defaults. Personal config.json is never read.
        (app / 'config.json').write_text('{}\n', encoding='utf-8')
        spec = configparser.ConfigParser(interpolation=None)
        spec.read(root / 'buildozer.spec', encoding='utf-8')
        spec['app']['source.dir'] = 'app'
        spec['app']['p4a.hook'] = 'app/android_native/p4a_hook.py'
        spec['app']['android.add_src'] = 'app/android_native/org'
        if test_build:
            # Android private/external app storage and Keystore are UID-scoped.
            spec['app']['package.domain'] = 'org.emt.acceptance'
            spec['app']['title'] = 'EMT Translator Test'
        if storage_test_build:
            # This disposable UID may be cleared for backup/restore acceptance.
            # The regular acceptance package can already contain real keys.
            spec['app']['package.domain'] = 'org.emt.storageacceptance'
            spec['app']['title'] = 'EMT Storage Test'
        if p4a_source:
            p4a_source = Path(p4a_source).resolve()
            try:
                head = subprocess.check_output(['git', '-C', str(p4a_source), 'rev-parse', 'HEAD'],
                                               stderr=subprocess.DEVNULL, text=True).strip()
                dirty = subprocess.check_output(['git', '-C', str(p4a_source), 'status', '--porcelain'],
                                                stderr=subprocess.DEVNULL, text=True).strip()
            except (OSError, subprocess.SubprocessError):
                raise ValueError('Yerel p4a kaynağının sürümü doğrulanamadı.') from None
            if head != spec['app']['p4a.commit'] or dirty:
                raise ValueError('Yerel p4a kaynağı sabit commit ile aynı ve temiz olmalıdır.')
            spec['app']['p4a.source_dir'] = str(p4a_source)
        if build_cache:
            spec['buildozer']['build_dir'] = str(Path(build_cache).resolve())
        for name, value in (('android.sdk_path', android_sdk), ('android.ndk_path', android_ndk),
                            ('android.ant_path', android_ant)):
            if value:
                spec['app'][name] = str(Path(value).resolve())
        with (temporary / 'buildozer.spec').open('w', encoding='utf-8') as stream:
            spec.write(stream)
        manifest = {
            'version': 1,
            'source_policy': 'allowlisted app code/assets; generated empty config; no runtime data',
            'files': {str(path.relative_to(app)): hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in sorted(app.rglob('*')) if path.is_file()},
            'buildozer_spec_sha256': hashlib.sha256((temporary / 'buildozer.spec').read_bytes()).hexdigest(),
            'requirements': spec['app']['requirements'],
            'p4a_commit': spec['app']['p4a.commit'],
            'android_api': spec['app']['android.api'],
            'android_minapi': spec['app']['android.minapi'],
            'android_ndk': spec['app']['android.ndk'],
        }
        (temporary / 'build-manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        os.rename(temporary, destination)
        return manifest
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', required=True, type=Path)
    parser.add_argument('--verify', action='store_true', help='Verify existing staged files without changing them')
    parser.add_argument('--p4a-source', type=Path, help='Optional existing pinned python-for-android checkout')
    parser.add_argument('--build-cache', type=Path, help='Optional reusable Buildozer build directory')
    parser.add_argument('--android-sdk', type=Path)
    parser.add_argument('--android-ndk', type=Path)
    parser.add_argument('--android-ant', type=Path)
    identity = parser.add_mutually_exclusive_group()
    identity.add_argument('--test-build', action='store_true',
                        help='Use a separate Android application ID for device acceptance tests')
    identity.add_argument('--storage-test-build', action='store_true',
                          help='Use a disposable Android application ID for data-clear/restore tests')
    args = parser.parse_args()
    try:
        manifest = (verify(args.destination) if args.verify else
                    prepare(ROOT, args.destination, p4a_source=args.p4a_source, build_cache=args.build_cache,
                            android_sdk=args.android_sdk, android_ndk=args.android_ndk,
                            android_ant=args.android_ant, test_build=args.test_build,
                            storage_test_build=args.storage_test_build))
    except (OSError, ValueError, KeyError, configparser.Error) as exc:
        parser.exit(1, f'Derleme kaynağı hazırlanamadı: {exc}\n')
    print(json.dumps({'destination': str(args.destination), 'files': len(manifest['files']),
                      'p4a_commit': manifest['p4a_commit']}))


if __name__ == '__main__':
    main()

"""Build verified staging with a minimal environment and record the toolchain.

Usage: .buildenv/bin/python tools/build_android.py --stage .android-build
The source directory is prepared separately by prepare_android_build.py.
"""
import argparse
import configparser
from importlib.metadata import distributions
import json
import os
import platform
from pathlib import Path
import socket
import subprocess
import sys

try:
    from .prepare_android_build import verify
    from .verify_apk import verify_apk
except ImportError:
    from prepare_android_build import verify
    from verify_apk import verify_apk


def build_environment(stage, parent=None):
    parent = os.environ if parent is None else parent
    result = {'PATH': str(Path(sys.executable).parent) + os.pathsep + parent.get('PATH', '/usr/bin:/bin'),
              'LANG': 'C.UTF-8', 'KIVY_NO_ARGS': '1', 'PYTHONDONTWRITEBYTECODE': '1',
              'GRADLE_USER_HOME': str(Path(stage).resolve() / 'gradle'),
              'GRADLE_OPTS': '-Dorg.gradle.daemon=false -Dorg.gradle.jvmargs='}
    if parent.get('JAVA_HOME'):
        result['JAVA_HOME'] = parent['JAVA_HOME']
    return result


def check_local_sockets():
    """Check Gradle's local socket permissions without external traffic."""
    checks = []
    for protocol, kind in (('tcp', socket.SOCK_STREAM), ('udp', socket.SOCK_DGRAM)):
        check = {'protocol': protocol, 'ok': False}
        try:
            with socket.socket(socket.AF_INET, kind) as probe:
                probe.bind(('127.0.0.1', 0))
            check['ok'] = True
        except OSError as exc:
            # Exception messages may contain environment data; record only type/code.
            check.update(error_type=type(exc).__name__, errno=exc.errno)
        checks.append(check)
    return {'ok': all(check['ok'] for check in checks), 'checks': checks}


def run(stage, *, preflight_only=False):
    stage = Path(stage).resolve()
    verify(stage)
    if any((stage / 'bin').glob('*.apk')):
        raise ValueError('Önceden APK içeren hedef kullanılmaz; yeni staging hazırlayın.')
    environment = build_environment(stage)
    report = {'python': sys.version.split()[0], 'platform': platform.platform(),
              'packages': {d.metadata['Name']: d.version for d in distributions()},
              'preflight': check_local_sockets()}
    if not report['preflight']['ok'] or preflight_only:
        report['build_status'] = 'preflight_passed' if report['preflight']['ok'] else 'preflight_failed'
        (stage / 'toolchain.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        message = ('Yerel TCP/UDP soket kontrolü geçti; derleme başlatılmadı.'
                   if report['preflight']['ok'] else
                   'APK derlemesi başlatılmadı: yerel TCP/UDP soket kontrolü başarısız. '
                   'Ağ/soket erişimli bir ortam kullanın; ayrıntılar toolchain.json içindedir.')
        (stage / 'build.log').write_text(message + '\n', encoding='utf-8')
        return 0 if report['preflight']['ok'] else 1
    java = subprocess.run(['java', '-version'], env=environment, capture_output=True, text=True)
    report['java'] = (java.stderr or java.stdout).strip()
    (stage / 'toolchain.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    with (stage / 'build.log').open('w', encoding='utf-8') as log:
        completed = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--stage', str(stage), '--worker'],
                                   env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    spec = configparser.ConfigParser(interpolation=None)
    spec.read(stage / 'buildozer.spec')
    build_dir = Path(spec['buildozer'].get('build_dir', '.buildozer'))
    if not build_dir.is_absolute():
        build_dir = stage / build_dir
    p4a_source = spec['app'].get('p4a.source_dir', str(build_dir / 'android/platform/python-for-android'))
    actual = subprocess.run(['git', '-C', p4a_source, 'rev-parse', 'HEAD'],
                            env=environment, capture_output=True, text=True)
    report['p4a_actual_commit'] = actual.stdout.strip() if actual.returncode == 0 else None
    report['android_spec'] = {key: spec['app'][key] for key in (
        'android.api', 'android.minapi', 'android.build_tools_version', 'android.ndk', 'requirements', 'p4a.commit')}
    (stage / 'toolchain.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    if completed.returncode == 0:
        if report['p4a_actual_commit'] != spec['app']['p4a.commit']:
            return 1
        apks = list((stage / 'bin').glob('*.apk'))
        if not apks:
            return 1
        try:
            verification = [verify_apk(apk, stage) for apk in apks]
        except (OSError, ValueError) as exc:
            error_msg = str(exc)
            (stage / 'apk-verification.json').write_text(
                json.dumps({'error': error_msg}, indent=2) + '\n',
                encoding='utf-8',
            )
            with (stage / 'build.log').open('a', encoding='utf-8') as log_f:
                log_f.write(f'\n[APK doğrulama hatası]: {error_msg}\n')
            return 1
        (stage / 'apk-verification.json').write_text(json.dumps(verification, indent=2) + '\n', encoding='utf-8')
    return completed.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', type=Path, required=True)
    parser.add_argument('--preflight-only', action='store_true',
                        help='Check local socket permissions without starting Java or Buildozer')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker and args.preflight_only:
        parser.error('--worker ve --preflight-only birlikte kullanılamaz.')
    try:
        if args.worker:
            # The worker verifies again before importing the external builder.
            stage = args.stage.resolve()
            verify(stage)
            environment = build_environment(stage)
            os.environ.clear()
            os.environ.update(environment)
            from buildozer import Buildozer
            Buildozer.global_buildozer_dir = property(lambda self: str(stage / 'global'))
            os.chdir(stage)
            Buildozer().run_command(['-v', 'android', 'debug'])
            return 0
        code = run(args.stage, preflight_only=args.preflight_only)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f'APK derlemesi başlatılamadı: {exc}\n')
    print(json.dumps({'returncode': code, 'log': str(args.stage / 'build.log')}))
    return code


if __name__ == '__main__':
    raise SystemExit(main())

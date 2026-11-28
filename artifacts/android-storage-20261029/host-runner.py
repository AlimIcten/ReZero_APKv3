"""Only the dedicated disposable package may be cleared or restored."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import time

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
PACKAGE = 'org.emt.storageacceptance.emttranslator'
PROTECTED = 'org.emt.acceptance.emttranslator'
ADB = ['adb', '-s', os.environ.get('EMT_ADB_SERIAL', 'DEVICE_SERIAL')]
BASE = '/data/user/0/' + PACKAGE
WORK = BASE + '/cache/emt-storage-acceptance'
LOCAL = 'com.android.localtransport/.LocalTransport'


def adb(*args, check=True, payload=None, timeout=180):
    result = subprocess.run(ADB + list(args), input=payload, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError('ADB operation failed: ' + str(args[:3]))
    return result.stdout


def app(*args, **kwargs):
    return adb('shell', 'run-as', PACKAGE, *args, **kwargs)


def write(name, data):
    (OUT / (name + '.json')).write_text(json.dumps(data, indent=2) + '\n')


def put(name, payload):
    adb('exec-in', 'run-as', PACKAGE, 'tee', WORK + '/' + name, payload=payload)


def protected_snapshot():
    names = ['user_settings.json', 'user_models.json', 'gemini_api_key.enc', '.api-budget.json',
             'checkpoints/arc7_chapter1.json', 'checkpoints/arc7_chapter1~syosetu.json',
             'checkpoints/arc7_chapter2.json', 'output/ReZero_WCT_Arc7_Chap1.epub',
             'output/ReZero_Arc7_Chap1.epub']
    # Compute inside the app UID: ciphertext and user content never leave it.
    result = {}
    for name in names:
        raw = adb('shell', 'run-as', PROTECTED, 'sha256sum', 'files/emt-data/' + name,
                  check=False).decode()
        match = re.match(r'([0-9a-f]{64})\s', raw)
        result[name] = match.group(1) if match else None
    if not result['gemini_api_key.enc'] or not result['.api-budget.json']:
        raise RuntimeError('Protected baseline is unavailable')
    return result


def system_state():
    raw = adb('shell', 'bmgr', 'list', 'transports').decode()
    selected = [line.strip()[2:].strip() for line in raw.splitlines()
                if line.strip().startswith('* ')]
    require(len(selected) == 1, 'Cannot identify active transport')
    backup = adb('shell', 'dumpsys', 'backup').decode()
    match = re.search(r'Framework scheduling is (enabled|disabled)', backup)
    require(match is not None, 'Cannot identify backup scheduling')
    require('No backups running' in backup, 'Another backup is already running')
    return {'transport': selected[0], 'scheduling': match.group(1) == 'enabled'}


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def fixture_baseline():
    name = 'snapshot-result.json' if (OUT / 'snapshot-result.json').exists() else 'seed-result.json'
    return json.loads((OUT / name).read_text())


def phase(name):
    require(PACKAGE == 'org.emt.storageacceptance.emttranslator', 'Unsafe target')
    app('mkdir', '-p', WORK)
    put('runner.py', (OUT / 'device-runner.py').read_bytes())
    put('boot.py', (
        'import json,runpy,traceback\nfrom pathlib import Path\n'
        'work=Path(__file__).resolve().parent\n'
        'try:\n runpy.run_path(str(work/"runner.py"),run_name="__main__")\n'
        'except BaseException as e:\n'
        ' result={"ok":False,"error_type":type(e).__name__,"frames":'
        '[{"file":Path(f.filename).name,"line":f.lineno} for f in traceback.extract_tb(e.__traceback__)]}\n'
        ' (work/((work/"phase.txt").read_text().strip()+"-result.json")).write_text(json.dumps(result))\n'
    ).encode())
    put('phase.txt', name.encode())
    app('rm', '-f', WORK + '/' + name + '-result.json')
    if name == 'verify':
        put('expected.json', json.dumps(fixture_baseline()['hashes']).encode())
    root = BASE + '/files/app'
    extras = {'androidPrivate': BASE + '/files', 'androidArgument': root,
              'serviceEntrypoint': WORK + '/boot.py', 'pythonName': 'Emtchecker',
              'serviceStartAsForeground': 'true', 'pythonHome': root,
              'pythonPath': root + ':' + root + '/lib', 'pythonServiceArgument': '',
              'serviceTitle': 'EMT Storage Test', 'smallIconName': '',
              'contentTitle': 'EMT Storage Test', 'contentText': 'disposable fixture only'}
    command = ['run-as', PACKAGE, 'am', 'start-foreground-service', '--user', '0',
               '-n', PACKAGE + '/' + PACKAGE + '.ServiceEmtchecker']
    for key, value in extras.items():
        command += ['--es', key, value]
    started = adb('shell', shlex.join(command), timeout=20).decode()
    require('Error' not in started and 'Exception' not in started, 'Fixture service launch rejected')
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        raw = app('cat', WORK + '/' + name + '-result.json', check=False)
        try:
            result = json.loads(raw)
        except ValueError:
            time.sleep(.3)
            continue
        write(name + '-result', result)
        require(result['ok'], 'Device fixture failed; inspect redacted result')
        print(json.dumps({'phase': name, 'ok': True}), flush=True)
        return result
    raise TimeoutError('Device fixture result not published')


def restore():
    require(not (OUT / 'restore-attempt.json').exists(), 'Restore attempt already exists')
    before = system_state()
    protected = protected_snapshot()
    write('protected-before', protected)
    write('system-before', before)
    write('restore-attempt', {'package': PACKAGE, 'started_at': time.time()})
    result = {'ok': False, 'package': PACKAGE, 'provider_posts': 0}
    try:
        require(fixture_baseline()['ok'], 'Seed required')
        # The runtime is code from the verified APK, outside the backup policy.
        # Keep it in memory solely to bootstrap Python after restore, without
        # opening the UI before checking the restored user-data bytes.
        runtime = adb('exec-out', 'run-as', PACKAGE, 'tar', '-cf', '-', '-C', 'files', 'app')
        require(len(runtime) > 1024, 'Fixture runtime archive unavailable')
        # force-stop makes a package ineligible for Backup Manager. The system
        # owns process shutdown during full backup; leave the package unstopped.
        adb('shell', 'bmgr', 'scheduling', 'false')
        selected = adb('shell', 'bmgr', 'transport', LOCAL).decode()
        require(LOCAL in selected, 'Local transport selection failed')
        require(system_state()['transport'] == LOCAL, 'Local transport not active')
        backup = adb('shell', 'bmgr', 'backupnow', PACKAGE, timeout=240).decode()
        (OUT / 'backup.log').write_text(backup)
        require('Backup finished with result: Success' in backup, 'Backup did not succeed')
        require('Package ' + PACKAGE + ' with result: Success' in backup,
                'The requested package was not successfully backed up')
        sets = adb('shell', 'bmgr', 'list', 'sets').decode()
        (OUT / 'restore-sets.log').write_text(sets)
        tokens = re.findall(r'^\s*([0-9a-fA-F]+)\s*:', sets, re.MULTILINE)
        require(len(tokens) == 1, 'Expected exactly one local restore set')
        # Never permit the regular acceptance/production identity here.
        require(PACKAGE == 'org.emt.storageacceptance.emttranslator', 'Unsafe clear target')
        cleared = adb('shell', 'pm', 'clear', '--user', '0', PACKAGE).decode()
        require(cleared.strip() == 'Success', 'Disposable data clear failed')
        require(not app('ls', 'files/emt-data/restore-fixture.json', check=False).strip(),
                'Clear left fixture files behind')
        restored = adb('shell', 'bmgr', 'restore', tokens[0], PACKAGE, timeout=240).decode()
        (OUT / 'restore.log').write_text(restored)
        require('restoreFinished: 0' in restored, 'Restore did not succeed')
        require(not app('ls', 'files/app', check=False).strip(), 'Python runtime was unexpectedly restored')
        adb('exec-in', 'run-as', PACKAGE, 'tar', '-xf', '-', '-C', 'files', payload=runtime)
        adb('shell', 'cmd', 'deviceidle', 'tempwhitelist', '-d', '30000', PACKAGE)
        checked = phase('verify')
        result.update(ok=True, backup_success=True, clear_success=True,
                      restore_success=True, runtime_excluded=True, verification=checked)
    finally:
        adb('shell', 'cmd', 'deviceidle', 'tempwhitelist', '-r', PACKAGE, check=False)
        adb('shell', 'bmgr', 'transport', before['transport'])
        adb('shell', 'bmgr', 'scheduling', str(before['scheduling']).lower())
        after = system_state()
        write('system-after', after)
        current = protected_snapshot()
        write('protected-after', current)
        result['protected_hashes_unchanged'] = current == protected
        result['system_restored'] = after == before
        write('device-result', result)
        require(result['protected_hashes_unchanged'], 'Protected files changed')
        require(result['system_restored'], 'Backup settings were not restored')
    print(json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('seed', 'snapshot', 'restore', 'cleanup'))
    args = parser.parse_args()
    if args.action in ('seed', 'snapshot'):
        phase(args.action)
    elif args.action == 'restore':
        restore()
    else:
        require(json.loads((OUT / 'device-result.json').read_text())['ok'], 'Successful result required')
        state = system_state()
        adb('shell', 'bmgr', 'wipe', LOCAL, PACKAGE)
        require(adb('uninstall', PACKAGE).decode().strip() == 'Success', 'Fixture uninstall failed')
        require(system_state() == state, 'Cleanup changed backup settings')
        write('cleanup', {'ok': True, 'package_removed': True, 'local_backup_wipe_requested': True})


if __name__ == '__main__':
    main()

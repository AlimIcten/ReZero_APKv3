"""Real reboot/first-unlock acceptance; never clears protected application data."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import time

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
PACKAGE = 'org.emt.bfuacceptance'
PROTECTED = 'org.emt.acceptance.emttranslator'
ADB = ['adb', '-s', os.environ.get('EMT_ADB_SERIAL', 'DEVICE_SERIAL')]
PROTECTED_WORK = '/data/user/0/' + PROTECTED + '/cache/emt-bfu-config'


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def adb(*args, check=True, payload=None, timeout=20):
    result = subprocess.run(ADB + list(args), capture_output=True, input=payload, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError('ADB fixture operation failed: ' + str(args[:3]))
    return result.stdout


def write(name, result):
    (OUT / (name + '.json')).write_text(json.dumps(result, indent=2) + '\n')


def read_report(name):
    raw = adb('shell', 'content', 'read', '--uri',
              'content://org.emt.bfuacceptance.results/' + name, check=False)
    try:
        return json.loads(raw)
    except ValueError:
        raise RuntimeError('Native report unavailable: ' + name) from None


def validate_seed(result):
    require(result.get('phase') == 'seed' and result.get('keyguard_secure') is True,
            'Secure credential and real fixture seed required')
    for name in ('user_unlocked_before', 'user_unlocked_after', 'ce_secret_readable',
                 'ce_write_succeeded', 'keystore_fixture_decrypt_ok'):
        require(result.get(name) is True, 'Invalid seed: ' + name)
    validate_components(result, available=True)


def validate_components(result, *, available):
    components = result.get('protected_components', {})
    expected = {'org.kivy.android.PythonActivity', PROTECTED + '.ServiceEmtchecker',
                'org.emt.background.UpdateCheckJobService', 'org.emt.background.TranslationForegroundService'}
    require(set(components) == expected, 'All production entrypoints must be observed')
    for name, state in components.items():
        require(state.get('known') is True and state.get('direct_boot_aware') is False and
                state.get('available_in_current_user_state') is available,
                'Invalid production component state: ' + name)


def validate_locked(result):
    require(result.get('phase') == 'locked-boot' and
            result.get('action') == 'android.intent.action.LOCKED_BOOT_COMPLETED',
            'Real locked-boot broadcast required')
    for name in ('user_unlocked_before', 'user_unlocked_after', 'ce_secret_readable', 'ce_write_succeeded'):
        require(result.get(name) is False, 'Not a valid BFU observation: ' + name)
    require(result.get('keyguard_secure') is True and result.get('device_locked') is True,
            'Secure device must remain locked during BFU observation')
    validate_components(result, available=False)


def protected_hashes():
    spec = importlib.util.spec_from_file_location('storage_fixture',
            ROOT / 'artifacts/android-storage-20261029/host-runner.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.protected_snapshot()


def protected_config():
    source = (ROOT / 'artifacts/android-storage-20261029/protected-probe.py').read_text()
    source = source.replace("'emt-backup-deployment'", "'emt-bfu-config'")
    (OUT / 'config-probe.py').write_text(source)
    adb('shell', 'run-as', PROTECTED, 'mkdir', '-p', PROTECTED_WORK)
    adb('shell', 'run-as', PROTECTED, 'rm', '-f', PROTECTED_WORK + '/result.json')
    adb('exec-in', 'run-as', PROTECTED, 'tee', PROTECTED_WORK + '/probe.py', payload=source.encode())
    root = '/data/user/0/' + PROTECTED + '/files/app'
    extras = {'androidPrivate': '/data/user/0/' + PROTECTED + '/files', 'androidArgument': root,
              'serviceEntrypoint': PROTECTED_WORK + '/probe.py', 'pythonName': 'Emtchecker',
              'serviceStartAsForeground': 'true', 'pythonHome': root,
              'pythonPath': root + ':' + root + '/lib', 'pythonServiceArgument': '',
              'serviceTitle': 'EMT BFU Verification', 'smallIconName': '',
              'contentTitle': 'EMT BFU Verification', 'contentText': 'read only config verification'}
    command = ['run-as', PROTECTED, 'am', 'start-foreground-service', '--user', '0',
               '-n', PROTECTED + '/' + PROTECTED + '.ServiceEmtchecker']
    for key, value in extras.items():
        command += ['--es', key, value]
    try:
        adb('shell', 'cmd', 'deviceidle', 'tempwhitelist', '-d', '30000', PROTECTED)
        started = adb('shell', shlex.join(command)).decode()
        require('Error' not in started and 'Exception' not in started, 'Read-only service launch rejected')
        end = time.monotonic() + 30
        while time.monotonic() < end:
            raw = adb('exec-out', 'run-as', PROTECTED, 'cat', PROTECTED_WORK + '/result.json', check=False)
            try:
                result = json.loads(raw)
            except ValueError:
                time.sleep(.3)
                continue
            require(result['ok'], 'Protected config readback failed')
            return result
        raise TimeoutError('Protected config result unavailable')
    finally:
        adb('shell', 'cmd', 'deviceidle', 'tempwhitelist', '-r', PROTECTED, check=False)
        adb('shell', 'run-as', PROTECTED, 'rm', '-rf', PROTECTED_WORK, check=False)


def prepare():
    require(not (OUT / 'baseline.json').exists(), 'BFU fixture was already prepared')
    require(adb('shell', 'cmd', 'activity', 'get-started-user-state', '0').decode().strip() ==
            'RUNNING_UNLOCKED', 'Prepare requires an unlocked user')
    require(not adb('shell', 'pm', 'list', 'packages', PACKAGE).strip(), 'Fresh fixture package required')
    services = adb('shell', 'dumpsys', 'activity', 'services', PROTECTED).decode()
    require('ServiceRecord{' not in services, 'Protected app has an active service; do not reboot')
    resolved = adb('shell', 'cmd', 'package', 'query-services', '--brief', '--components', '--user', '0',
                   '-n', PROTECTED + '/' + PROTECTED + '.ServiceEmtchecker').decode().strip()
    require(resolved == PROTECTED + '/.ServiceEmtchecker', 'Unlocked production service must resolve')
    baseline = {'hashes': protected_hashes(), 'config': protected_config(),
                'unlocked_service_resolves': True,
                'boot_id': adb('shell', 'cat', '/proc/sys/kernel/random/boot_id').decode().strip()}
    built = json.loads((OUT / 'build-result.json').read_text())
    apk = ROOT / built['apk_relative_path']
    require(hashlib.sha256(apk.read_bytes()).hexdigest() == built['apk_sha256'],
            'Fixture APK differs from the verified build')
    require('Success' in adb('install', '--user', '0', str(apk), timeout=60).decode().splitlines(),
            'Fixture installation failed')
    adb('shell', shlex.join(['am', 'start', '-n', PACKAGE + '/.Probe$SeedActivity']))
    end = time.monotonic() + 20
    while time.monotonic() < end:
        try:
            seeded = read_report('seed')
        except RuntimeError:
            time.sleep(.4)
            continue
        validate_seed(seeded)
        write('seed-result', seeded)
        write('baseline', baseline)
        print(json.dumps({'prepared': True, 'key_count': baseline['config']['key_count'],
                          'keyguard_secure': True, 'provider_posts': 0}))
        return
    raise TimeoutError('Native seed report unavailable')


def reboot():
    require((OUT / 'baseline.json').exists(), 'Prepared fixture required')
    require(not (OUT / 'reboot-attempt.json').exists(), 'Do not automatically repeat a reboot')
    require(protected_hashes() == json.loads((OUT / 'baseline.json').read_text())['hashes'],
            'Protected files changed before reboot')
    validate_seed(read_report('seed'))
    write('reboot-attempt', {'started_at': time.time(), 'real_reboot': True})
    adb('reboot')
    print(json.dumps({'reboot_requested': True, 'keep_device_locked': True}), flush=True)


def observe():
    # A real native boot receiver records BFU even if USB is unavailable before
    # the first unlock. Host evidence is collected separately and never invented.
    before = json.loads((OUT / 'baseline.json').read_text())
    end = time.monotonic() + 100
    last_notice = 0
    while time.monotonic() < end:
        try:
            connected = adb('get-state', check=False, timeout=3).decode().strip() == 'device'
        except subprocess.TimeoutExpired:
            connected = False
        if connected:
            try:
                result = read_report('locked-boot')
                validate_locked(result)
                write('locked-boot-result', result)
                boot = adb('shell', 'cat', '/proc/sys/kernel/random/boot_id').decode().strip()
                require(boot != before['boot_id'], 'Boot ID did not change')
                state = adb('shell', 'cmd', 'activity', 'get-started-user-state', '0').decode().strip()
                require(state == 'RUNNING_LOCKED', 'Host did not observe the user before first unlock')
                resolved = adb('shell', 'cmd', 'package', 'query-services', '--brief', '--components',
                               '--user', '0', '-n', PROTECTED + '/' + PROTECTED + '.ServiceEmtchecker').decode().strip()
                # This is a normal, non-Direct-Boot-aware production service.
                # The system must reject it before creating its Python process.
                output = adb('shell', 'am', 'start-foreground-service', '--user', '0', '-n',
                             PROTECTED + '/' + PROTECTED + '.ServiceEmtchecker', check=False).decode()
                rejected = 'Error' in output and 'not found' in output.lower()
                pid = adb('shell', 'pidof', PROTECTED + ':service_Emtchecker', check=False).decode().strip()
                write('host-locked', {'user_state': state, 'boot_changed': True,
                      'service_hidden_while_locked': resolved == 'No services found',
                      'service_start_rejected': rejected, 'service_pid_absent': not pid,
                      'service_response': output.strip(), 'provider_posts': 0})
                require(rejected and not pid and resolved == 'No services found',
                        'Production service was not blocked before unlock')
                print(json.dumps({'bfu_observed': True, 'user_state': state,
                                  'keystore_fixture_decrypt_ok': result['keystore_fixture_decrypt_ok'],
                                  'production_service_blocked': True}), flush=True)
                return
            except RuntimeError:
                if (OUT / 'host-locked.json').exists():
                    raise
        if time.monotonic() - last_notice >= 15:
            print(json.dumps({'waiting_for_locked_boot_report': True, 'adb_connected': connected}), flush=True)
            last_notice = time.monotonic()
        time.sleep(2)
    raise TimeoutError('BFU host observation unavailable; do not mark it passed')


def verify():
    before = json.loads((OUT / 'baseline.json').read_text())
    require(adb('shell', 'cmd', 'activity', 'get-started-user-state', '0').decode().strip() ==
            'RUNNING_UNLOCKED', 'User must unlock the device locally')
    boot_id = adb('shell', 'cat', '/proc/sys/kernel/random/boot_id').decode().strip()
    require(boot_id != before['boot_id'], 'A real reboot is required')
    locked = read_report('locked-boot')
    validate_locked(locked)
    write('locked-boot-result', locked)
    adb('shell', 'am', 'broadcast', '-a', PACKAGE + '.SAMPLE', '-n', PACKAGE + '/.Probe')
    sample = read_report('sample')
    write('after-unlock-result', sample)
    for name in ('user_unlocked_before', 'user_unlocked_after', 'ce_secret_readable',
                 'ce_write_succeeded', 'keystore_fixture_decrypt_ok'):
        require(sample.get(name) is True, 'After-unlock fixture failed: ' + name)
    validate_components(sample, available=True)
    seed = json.loads((OUT / 'seed-result.json').read_text())
    require(sample['ce_secret_sha256'] == seed['ce_secret_sha256'], 'Fixture ENC changed across reboot')
    after_config = protected_config()
    after_hashes = protected_hashes()
    write('protected-after', after_hashes)
    write('protected-config-after', after_config)
    result = {'ok': after_hashes == before['hashes'] and after_config == before['config'],
              'real_bfu_observed': True, 'credential_storage_read_write_blocked': True,
              'real_reboot_confirmed': True,
              'fixture_ciphertext_preserved': True, 'production_components_unavailable_bfu': True,
              'host_service_start_attempt': 'not_run_due_to_usb_unlock_requirement',
              'protected_hashes_unchanged': after_hashes == before['hashes'],
              'two_real_keys_reopened': after_config['key_count'] == 2,
              'keystore_fixture_decrypt_during_bfu': locked['keystore_fixture_decrypt_ok'],
              'provider_posts': 0}
    write('device-result', result)
    require(result['ok'], 'Protected data or config changed after reboot')
    print(json.dumps(result))


def cleanup():
    require(json.loads((OUT / 'device-result.json').read_text())['ok'], 'Successful acceptance required')
    require(adb('uninstall', PACKAGE, timeout=60).decode().strip() == 'Success', 'Fixture uninstall failed')
    final = {'fixture_package_removed': not adb('shell', 'pm', 'list', 'packages', PACKAGE).strip(),
             'protected_hashes_unchanged': protected_hashes() == json.loads((OUT / 'baseline.json').read_text())['hashes'],
             'protected_fixture_service_stopped': not adb('shell', 'pidof', PROTECTED + ':service_Emtchecker', check=False).strip(),
             'protected_temp_allowlist_removed': PROTECTED not in adb('shell', 'cmd', 'deviceidle', 'tempwhitelist').decode()}
    write('final-state', final)
    require(all(final.values()), 'Fixture cleanup failed')
    print(json.dumps(final))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'reboot', 'observe', 'verify', 'cleanup'))
    args = parser.parse_args()
    globals()[args.action]()


if __name__ == '__main__':
    main()

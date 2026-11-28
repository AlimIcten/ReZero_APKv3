"""Build staging cannot inherit personal config, keys or runtime files."""
import json
import io
from pathlib import Path
import tempfile
import tarfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from tools.prepare_android_build import prepare, verify
from tools.build_android import build_environment, check_local_sockets, run


class AndroidPackagingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.root = self.directory / 'source'; self.root.mkdir()
        self.destination = self.directory / 'build'
        for name in ('main.py', 'src/config.py', 'service/main.py', 'libs/bs4/__init__.py',
                     'glossary.json', 'icon/app.png', 'icon/presplash.png', 'fonts/emt_merged.ttf',
                     'android_native/p4a_hook.py',
                     'android_native/org/emt/background/TranslationForegroundService.java',
                     'android_native/org/emt/background/UpdateCheckJobService.java',
                     'android_native/org/emt/background/EpubContentProvider.java'):
            path = self.root / name; path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{}' if name.endswith('.json') else '# fixture')
        source_spec = Path(__file__).resolve().parents[1] / 'buildozer.spec'
        (self.root / 'buildozer.spec').write_bytes(source_spec.read_bytes())

    def test_personal_files_are_excluded_and_config_is_generated(self):
        private = 'personal-fixture-must-not-ship'
        for name in ('.env', 'config.json', 'user_settings.json', 'user_models.json',
                     'user_glossary.json', 'gemini_api_key.enc', '.settings-transaction.json',
                     'chapter_titles_cache.json', 'resume_cursor.json', 'release_tracker.json', 'checkpoints/chapter.json', 'logs/private.txt',
                     'tests/fixture.py', 'src/.hidden.py'):
            path = self.root / name; path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(private)
        manifest = prepare(self.root, self.destination)
        for path in self.destination.rglob('*'):
            if path.is_file(): self.assertNotIn(private.encode(), path.read_bytes())
        self.assertEqual(json.loads((self.destination / 'app/config.json').read_text()), {})
        self.assertEqual(set(manifest['files']), {'main.py', 'src/config.py', 'service/main.py',
                                                'libs/bs4/__init__.py', 'glossary.json', 'icon/app.png',
                                                'icon/presplash.png', 'fonts/emt_merged.ttf', 'config.json',
                                                'android_native/p4a_hook.py',
                                                'android_native/org/emt/background/TranslationForegroundService.java',
                                                'android_native/org/emt/background/UpdateCheckJobService.java',
                                                'android_native/org/emt/background/EpubContentProvider.java'})

    def test_unused_images_are_not_packaged(self):
        (self.root / 'icon/header-night.jpg').write_bytes(b'unused-header-fixture')
        (self.root / 'icon/personal.png').write_bytes(b'must-not-ship')
        manifest = prepare(self.root, self.destination)
        self.assertNotIn('icon/header-night.jpg', manifest['files'])
        self.assertNotIn('icon/personal.png', manifest['files'])
        self.assertEqual(verify(self.destination), manifest)

    def test_manifests_are_repeatable_and_source_change_is_detected(self):
        first = prepare(self.root, self.destination)
        second = prepare(self.root, self.directory / 'second')
        self.assertEqual(first, second)
        (self.root / 'src/config.py').write_text('# changed')
        third = prepare(self.root, self.directory / 'third')
        self.assertNotEqual(first['files']['src/config.py'], third['files']['src/config.py'])

    def test_device_acceptance_build_has_separate_identity_with_identical_app_sources(self):
        import configparser
        original_spec = (self.root / 'buildozer.spec').read_bytes()
        normal = prepare(self.root, self.destination)
        isolated_dir = self.directory / 'acceptance'
        isolated = prepare(self.root, isolated_dir, test_build=True)
        spec = configparser.ConfigParser(interpolation=None)
        spec.read(isolated_dir / 'buildozer.spec')
        self.assertEqual(spec['app']['package.domain'], 'org.emt.acceptance')
        self.assertEqual(spec['app']['package.name'], 'emttranslator')
        self.assertEqual(spec['app']['title'], 'EMT Translator Test')
        self.assertEqual(normal['files'], isolated['files'])
        self.assertNotEqual(normal['buildozer_spec_sha256'], isolated['buildozer_spec_sha256'])
        self.assertEqual((self.root / 'buildozer.spec').read_bytes(), original_spec)
        self.assertEqual(verify(isolated_dir), isolated)

    def test_disposable_restore_build_cannot_replace_either_existing_package(self):
        import configparser
        original = prepare(self.root, self.destination)
        restore_dir = self.directory / 'restore'
        restored = prepare(self.root, restore_dir, storage_test_build=True)
        spec = configparser.ConfigParser(interpolation=None)
        spec.read(restore_dir / 'buildozer.spec')
        self.assertEqual(spec['app']['package.domain'], 'org.emt.storageacceptance')
        self.assertEqual(spec['app']['package.name'], 'emttranslator')
        self.assertEqual(spec['app']['title'], 'EMT Storage Test')
        self.assertEqual(original['files'], restored['files'])
        self.assertEqual(verify(restore_dir), restored)
        conflicting_dir = self.directory / 'conflicting'
        with self.assertRaises(ValueError):
            prepare(self.root, conflicting_dir, test_build=True, storage_test_build=True)
        self.assertFalse(conflicting_dir.exists())

    def test_verification_rejects_contamination_or_changed_sources_and_spec(self):
        manifest = prepare(self.root, self.destination)
        self.assertEqual(verify(self.destination), manifest)
        private = self.destination / 'app/user_models.json'
        private.write_text('["personal"]')
        with self.assertRaises(ValueError): verify(self.destination)
        private.unlink()
        (self.destination / 'app/main.py').write_text('# changed')
        with self.assertRaises(ValueError): verify(self.destination)
        (self.destination / 'app/main.py').write_text('# fixture')
        (self.destination / 'buildozer.spec').write_text('changed')
        with self.assertRaises(ValueError): verify(self.destination)

    def test_verification_rejects_a_symlink_directory_even_when_not_traversed(self):
        prepare(self.root, self.destination)
        (self.destination / 'app/extra').symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError): verify(self.destination)

    def test_local_p4a_must_match_pinned_commit_and_have_no_modifications(self):
        import configparser
        spec = configparser.ConfigParser(interpolation=None)
        spec.read(self.root / 'buildozer.spec')
        head = spec['app']['p4a.commit']
        for outputs in [('wrong', ''), (head, ' M recipe.py')]:
            with patch('tools.prepare_android_build.subprocess.check_output', side_effect=outputs):
                with self.assertRaises(ValueError): prepare(self.root, self.destination, p4a_source=self.root)
        with patch('tools.prepare_android_build.subprocess.check_output', side_effect=[head, '']):
            prepare(self.root, self.destination, p4a_source=self.root)
        verify(self.destination)

    def test_builder_does_not_inherit_api_or_ci_tokens_or_arbitrary_options(self):
        parent = {'PATH': '/usr/bin:/bin', 'JAVA_HOME': '/fixture/jdk',
                  'GEMINI_API_KEYS': 'private-fixture', 'ACTIONS_RUNTIME_TOKEN': 'private-fixture',
                  'GRADLE_OPTS': '-Dsecret=private-fixture', 'PYTHONPATH': '/private-fixture'}
        env = build_environment(self.destination, parent)
        self.assertNotIn('private-fixture', json.dumps(env))
        self.assertEqual(env['JAVA_HOME'], '/fixture/jdk')
        self.assertEqual(env['GRADLE_USER_HOME'], str(self.destination / 'gradle'))

    def test_builder_hook_import_keeps_verified_staging_unchanged(self):
        import subprocess
        import sys
        manifest = prepare(self.root, self.destination)
        hook = self.destination / 'app/android_native/p4a_hook.py'
        subprocess.run([sys.executable, '-c',
                        'import importlib.util, sys; '
                        'spec = importlib.util.spec_from_file_location("p4a_hook", sys.argv[1]); '
                        'spec.loader.exec_module(importlib.util.module_from_spec(spec))', str(hook)],
                       env=build_environment(self.destination), check=True,
                       capture_output=True)
        self.assertEqual(verify(self.destination), manifest)

    def test_successful_builder_exit_requires_a_valid_apk_and_records_actual_toolchain(self):
        prepare(self.root, self.destination)
        import configparser
        spec = configparser.ConfigParser(interpolation=None)
        spec.read(self.destination / 'buildozer.spec')
        expected_commit = spec['app']['p4a.commit']
        mode = 'missing'
        def command(args, **kwargs):
            if '--worker' in args:
                self.assertNotIn('GEMINI_API_KEYS', kwargs['env'])
                output = self.destination / 'bin'; output.mkdir(exist_ok=True)
                apk = output / 'fixture.apk'
                if mode == 'invalid': apk.write_bytes(b'invalid zip')
                if mode == 'valid':
                    private = io.BytesIO()
                    with tarfile.open(fileobj=private, mode='w:gz') as archive:
                        for source in (self.destination / 'app').rglob('*'):
                            if source.is_file(): archive.add(source, arcname=str(source.relative_to(self.destination / 'app')))
                        env = b'P4A_MINSDK=26\n'
                        info = tarfile.TarInfo('p4a_env_vars.txt'); info.size = len(env)
                        archive.addfile(info, io.BytesIO(env))
                    with zipfile.ZipFile(apk, 'w') as archive:
                        archive.writestr('AndroidManifest.xml', b'fixture')
                        archive.writestr('classes.dex', b'fixture')
                        archive.writestr('assets/private.tar', private.getvalue())
            return SimpleNamespace(returncode=0, stdout=expected_commit if args[0] == 'git' else 'fixture-version', stderr='')
        with patch('tools.build_android.check_local_sockets', return_value={'ok': True, 'checks': []}), \
                patch('tools.build_android.subprocess.run', side_effect=command):
            self.assertEqual(run(self.destination), 1)  # No output is not success.
            mode = 'invalid'
            self.assertEqual(run(self.destination), 1)
            (self.destination / 'bin/fixture.apk').unlink()
            mode = 'valid'
            self.assertEqual(run(self.destination), 0)
        report = json.loads((self.destination / 'toolchain.json').read_text())
        self.assertEqual(report['p4a_actual_commit'], expected_commit)
        self.assertIsInstance(report['packages'], dict)
        self.assertIn('p4a.commit', report['android_spec'])
        verification = json.loads((self.destination / 'apk-verification.json').read_text())
        self.assertEqual(verification[0]['app_files_verified'], 13)

    def test_stale_apk_is_not_accepted_and_is_never_deleted(self):
        prepare(self.root, self.destination)
        output = self.destination / 'bin'; output.mkdir()
        apk = output / 'old.apk'; apk.write_text('previous-build-fixture')
        with patch('tools.build_android.subprocess.run') as command:
            with self.assertRaises(ValueError): run(self.destination)
        command.assert_not_called()
        self.assertEqual(apk.read_text(), 'previous-build-fixture')

    def test_successful_worker_with_wrong_p4a_commit_is_failure(self):
        prepare(self.root, self.destination)
        with patch('tools.build_android.check_local_sockets', return_value={'ok': True, 'checks': []}), \
                patch('tools.build_android.subprocess.run', return_value=SimpleNamespace(
                    returncode=0, stdout='wrong-fixture-commit', stderr='')):
            self.assertEqual(run(self.destination), 1)

    def test_denied_sockets_stop_before_java_or_builder_and_record_safe_diagnostics(self):
        prepare(self.root, self.destination)
        with patch('tools.build_android.socket.socket', side_effect=PermissionError(1, 'private-fixture')), \
                patch('tools.build_android.platform.platform', return_value='fixture-platform'), \
                patch('tools.build_android.subprocess.run') as command:
            self.assertEqual(run(self.destination), 1)
        command.assert_not_called()
        report_text = (self.destination / 'toolchain.json').read_text()
        report = json.loads(report_text)
        self.assertEqual(report['build_status'], 'preflight_failed')
        self.assertEqual(report['preflight']['checks'], [
            {'protocol': protocol, 'ok': False, 'error_type': 'PermissionError', 'errno': 1}
            for protocol in ('tcp', 'udp')])
        self.assertNotIn('private-fixture', report_text)
        log = (self.destination / 'build.log').read_text()
        self.assertIn('derlemesi başlatılmadı', log)
        self.assertNotIn('private-fixture', log)
        self.assertFalse((self.destination / 'apk-verification.json').exists())

    def test_preflight_only_checks_both_loopback_sockets_without_starting_builder(self):
        prepare(self.root, self.destination)
        with patch('tools.build_android.socket.socket') as sockets, \
                patch('tools.build_android.platform.platform', return_value='fixture-platform'), \
                patch('tools.build_android.subprocess.run') as command:
            self.assertEqual(run(self.destination, preflight_only=True), 0)
        command.assert_not_called()
        self.assertEqual(sockets.call_count, 2)
        sockets.return_value.__enter__.return_value.bind.assert_called_with(('127.0.0.1', 0))
        self.assertEqual(sockets.return_value.__exit__.call_count, 2)
        report = json.loads((self.destination / 'toolchain.json').read_text())
        self.assertEqual(report['build_status'], 'preflight_passed')
        self.assertTrue(report['preflight']['ok'])
        self.assertFalse((self.destination / 'apk-verification.json').exists())

    def test_bind_failure_closes_sockets_and_does_not_report_success(self):
        with patch('tools.build_android.socket.socket') as sockets:
            sockets.return_value.__enter__.return_value.bind.side_effect = OSError(13, 'fixture')
            report = check_local_sockets()
        self.assertFalse(report['ok'])
        self.assertEqual([check['errno'] for check in report['checks']], [13, 13])
        self.assertEqual(sockets.return_value.__exit__.call_count, 2)

    def test_existing_destination_is_never_removed_or_overwritten(self):
        self.destination.mkdir()
        marker = self.destination / 'keep'; marker.write_text('keep')
        with self.assertRaises(ValueError): prepare(self.root, self.destination)
        self.assertEqual(marker.read_text(), 'keep')

    def test_missing_asset_and_symlink_leave_no_partial_destination(self):
        target = self.root / 'icon/app.png'; target.unlink()
        for mode in ('missing', 'symlink'):
            if mode == 'symlink': target.symlink_to(self.root / 'main.py')
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                prepare(self.root, self.destination)
            self.assertFalse(self.destination.exists())
            self.assertEqual(list(self.directory.glob('.emt-stage-*')), [])

    def test_key_pattern_in_code_or_assets_is_rejected_without_exposing_value(self):
        key = 'AIza' + 'X' * 35
        (self.root / 'main.py').write_text(key)
        with self.assertRaises(ValueError) as error: prepare(self.root, self.destination)
        self.assertNotIn(key, str(error.exception))
        self.assertFalse(self.destination.exists())

    def test_presplash_spec_and_hook_configure_dark_splash_and_png(self):
        import configparser
        import xml.etree.ElementTree as ET
        from android_native.p4a_hook import after_apk_build

        spec = configparser.ConfigParser(interpolation=None)
        spec.read(Path(__file__).resolve().parents[1] / 'buildozer.spec', encoding='utf-8')
        self.assertEqual(spec['app']['presplash.filename'], '%(source.dir)s/icon/presplash.png')
        self.assertEqual(spec['app']['android.presplash_color'], '#0E1014')

        dist = self.directory / 'dist'
        res_values = dist / 'src/main/res/values'
        res_drawable = dist / 'src/main/res/drawable'
        res_values.mkdir(parents=True)
        res_drawable.mkdir(parents=True)
        (dist / 'src/main/AndroidManifest.xml').write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="org.emt.test">'
            '<application><service android:name="org.emt.background.TranslationForegroundService"/></application>'
            '</manifest>',
            encoding='utf-8',
        )
        (dist / 'AndroidManifest.xml').write_text((dist / 'src/main/AndroidManifest.xml').read_text(), encoding='utf-8')
        (res_values / 'strings.xml').write_text(
            '<?xml version="1.0" encoding="utf-8"?><resources><style name="KivySupportCutout">'
            '<item name="android:windowNoTitle">true</item></style></resources>',
            encoding='utf-8',
        )
        (res_drawable / 'presplash.jpg').write_bytes(b'\x89PNG\r\n\x1a\nfake-png')

        after_apk_build(SimpleNamespace(_dist=SimpleNamespace(dist_dir=dist)))
        colors = ET.parse(res_values / 'colors.xml').getroot()
        self.assertEqual(colors.find("./color[@name='emt_presplash_bg']").text, '#0E1014')
        styles_v31 = ET.parse(dist / 'src/main/res/values-v31/styles.xml').getroot()
        items = {el.get('name'): el.text for el in styles_v31.findall("./style[@name='KivySupportCutout']/item")}
        self.assertEqual(items.get('android:windowSplashScreenBackground'), '@color/emt_presplash_bg')
        self.assertEqual(items.get('android:windowBackground'), '@color/emt_presplash_bg')
        self.assertFalse((res_drawable / 'presplash.jpg').exists())
        self.assertTrue((res_drawable / 'presplash.png').is_file())

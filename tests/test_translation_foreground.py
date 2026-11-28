"""Foreground lifetime, cancellation and packaging; Java is mocked here."""
import sys
import threading
from types import SimpleNamespace
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from android_native.p4a_hook import ANDROID, SERVICE, UPDATE_SERVICE, after_apk_build, configure_manifest
from src.exceptions import TranslationCancelledError
from src.translation_foreground import TranslationForegroundGuard


class ForegroundGuardTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        self.service = Mock()
        self.service.getState.return_value = 'running'
        self.context = object()
        self.activity = Mock()
        self.activity.getApplicationContext.return_value = self.context
        self.jnius = SimpleNamespace(autoclass=Mock(side_effect=lambda name:
            SimpleNamespace(mActivity=self.activity) if name.endswith('PythonActivity') else self.service))
        self.patch = patch.dict(sys.modules, {'jnius': self.jnius})
        self.patch.start(); self.addCleanup(self.patch.stop)
        self.guard = TranslationForegroundGuard(self.cancel, enabled=True, timeout=.1)
        self.addCleanup(self.guard.close)

    def test_native_begin_has_only_context_and_token_and_cleanup_stops_watcher(self):
        self.guard.start()
        self.service.begin.assert_called_once_with(self.context, self.guard.token)
        with self.guard:
            self.assertTrue(self.guard._watcher.is_alive())
        self.assertFalse(self.guard._watcher.is_alive())
        self.service.finish.assert_called_once_with(self.context, self.guard.token)
        self.assertFalse(self.cancel.is_set())
        self.guard.close()
        self.service.finish.assert_called_once()

    def test_desktop_never_imports_jnius_or_starts_threads(self):
        guard = TranslationForegroundGuard(self.cancel)
        guard.start()
        with guard:
            self.assertIsNone(guard._watcher)
        self.jnius.autoclass.assert_not_called()

    def test_no_activity_and_start_failure_do_not_own_a_native_service(self):
        self.activity = None
        with self.assertRaises(RuntimeError): self.guard.start()
        self.service.begin.assert_not_called()
        self.activity = Mock()
        self.service.begin.side_effect = RuntimeError('fixture')
        with self.assertRaises(RuntimeError): self.guard.start()
        self.guard.close()
        self.service.finish.assert_not_called()

    def test_worker_waits_for_running_before_entering(self):
        self.service.getState.side_effect = ['starting', 'starting', 'running']
        self.guard.timeout = 1
        self.guard.start()
        with self.guard:
            self.assertEqual(self.service.getState.call_count, 3)

    def test_start_timeout_failure_and_cancel_all_leave_no_watcher(self):
        for state, cancelled, error in [('starting', False, RuntimeError),
                                        ('failed', False, RuntimeError),
                                        ('running', True, TranslationCancelledError)]:
            with self.subTest(state=state, cancelled=cancelled):
                guard = TranslationForegroundGuard(self.cancel, enabled=True, timeout=0)
                self.service.getState.return_value = state
                guard.start()
                if cancelled: self.cancel.set()
                try:
                    with self.assertRaises(error): guard.__enter__()
                    self.assertIsNone(guard._watcher)
                finally:
                    guard.close()
                    self.cancel.clear()
        self.assertEqual(self.service.finish.call_count, 3)

    def test_service_loss_timeout_and_jni_failure_cancel_the_translation(self):
        for state in ('stopped', 'timeout', 'jni-error'):
            with self.subTest(state=state):
                guard = TranslationForegroundGuard(self.cancel, enabled=True)
                self.service.getState.side_effect = None
                self.service.getState.return_value = 'running'
                guard.start(); guard.__enter__()
                if state == 'jni-error':
                    self.service.getState.side_effect = RuntimeError('fixture')
                else:
                    self.service.getState.return_value = state
                try:
                    self.assertTrue(self.cancel.wait(2))
                    self.assertIn('süre sınırı' if state == 'timeout' else 'servisi durdu', guard.failure)
                finally:
                    guard.close(); self.cancel.clear()


class ForegroundManifestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.manifest = self.root / 'AndroidManifest.xml'
        self.text = ('<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
                     '<uses-permission android:name="android.permission.INTERNET"/>'
                     '<application><activity android:name="fixture.Activity"/>'
                     '<service android:name="' + SERVICE + '"/>'
                     '<service android:name="fixture.Checker" android:process=":checker"/>'
                     '</application></manifest>')
        self.manifest.write_text(self.text)

    def test_service_shares_the_application_process_and_keeps_other_components(self):
        configure_manifest(self.manifest)
        first = self.manifest.read_bytes()
        configure_manifest(self.manifest)
        self.assertEqual(self.manifest.read_bytes(), first)
        root = ET.parse(self.manifest)
        services = root.findall('./application/service')
        self.assertEqual(services[0].attrib, {ANDROID + 'name': SERVICE,
            ANDROID + 'exported': 'false', ANDROID + 'foregroundServiceType': 'dataSync',
            ANDROID + 'stopWithTask': 'true'})
        self.assertEqual(services[1].get(ANDROID + 'process'), ':checker')
        self.assertEqual(services[2].attrib, {ANDROID + 'name': UPDATE_SERVICE,
            ANDROID + 'exported': 'true', ANDROID + 'permission': 'android.permission.BIND_JOB_SERVICE',
            ANDROID + 'process': ':update_checker'})
        self.assertEqual(len(root.findall('./application/activity')), 1)
        self.assertEqual(len(root.findall('./uses-permission')), 1)

    def test_missing_duplicate_and_separate_process_are_rejected_without_writing(self):
        for text in (self.text.replace(SERVICE, 'fixture.Other'),
                     self.text.replace('<service android:name="' + SERVICE + '"/>',
                                       ('<service android:name="' + SERVICE + '"/>') * 2),
                     self.text.replace(SERVICE + '"/', SERVICE + '" android:process=":other"/')):
            self.manifest.write_text(text)
            with self.assertRaises(ValueError): configure_manifest(self.manifest)
            self.assertEqual(self.manifest.read_text(), text)

    def test_hook_changes_both_generated_manifests(self):
        nested = self.root / 'src/main/AndroidManifest.xml'
        nested.parent.mkdir(parents=True)
        nested.write_text(self.text)
        after_apk_build(SimpleNamespace(_dist=SimpleNamespace(dist_dir=self.root)))
        self.assertEqual(self.manifest.read_bytes(), nested.read_bytes())

    def test_backups_preserve_user_data_and_exclude_runtime_logs_and_partial_migration(self):
        nested = self.root / 'src/main/AndroidManifest.xml'
        nested.parent.mkdir(parents=True)
        nested.write_text(self.text)
        after_apk_build(SimpleNamespace(_dist=SimpleNamespace(dist_dir=self.root)))
        application = ET.parse(nested).find('./application')
        for attribute, resource in [('fullBackupContent', 'emt_backup_rules'),
                                    ('dataExtractionRules', 'emt_data_extraction_rules')]:
            self.assertEqual(application.get(ANDROID + attribute), '@xml/' + resource)
        resources = self.root / 'src/main/res/xml'
        legacy = ET.parse(resources / 'emt_backup_rules.xml').getroot()
        modern = ET.parse(resources / 'emt_data_extraction_rules.xml').getroot()
        self.assertEqual(legacy.tag, 'full-backup-content')
        self.assertEqual(modern.tag, 'data-extraction-rules')
        for policy in (legacy, modern.find('cloud-backup'), modern.find('device-transfer')):
            includes = [rule.attrib for rule in policy.findall('include')]
            excludes = [rule.attrib for rule in policy.findall('exclude')]
            for path in ('emt-data/checkpoints/arc7_chapter75B.json',
                         'emt-data/checkpoints/arc7_chapter75B.backup.json',
                         'emt-data/output/fixture.epub', 'emt-data/user_settings.json',
                         'emt-data/user_glossary.json',
                         'emt-data/.api-budget.json', 'emt-data/.storage-v1.json'):
                self.assertTrue(any(rule['domain'] == 'file' and path.startswith(rule['path'])
                                    for rule in includes), path)
                self.assertFalse(any(rule['domain'] == 'file' and path.startswith(rule['path'])
                                     for rule in excludes), path)
            for path in ('app/_python_bundle/stdlib.zip', '.emt-data.pending/user_settings.json'):
                self.assertFalse(any(rule['domain'] == 'file' and path.startswith(rule['path'])
                                     for rule in includes), path)
            self.assertIn({'domain': 'file', 'path': 'emt-data/logs/'}, excludes)
            self.assertIn({'domain': 'file', 'path': 'emt-data/gemini_api_key.enc'}, excludes)
            self.assertIn({'domain': 'file', 'path': 'emt-data/.settings-transaction.json'}, excludes)

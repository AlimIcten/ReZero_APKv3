"""Finished APK gate with synthetic ZIP/gzip/TAR fixtures; never installs APKs."""
import gzip
import io
import json
from pathlib import Path
import struct
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from tools.prepare_android_build import prepare
from tools.verify_apk import (APKVerificationError, BUILDOZER_SERVICE_HEADER,
                              BUILDOZER_SITECUSTOMIZE, verify_apk)


def tar_bytes(files, special=()):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w:gz', format=tarfile.USTAR_FORMAT) as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name); info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        for info in special:
            archive.addfile(info, io.BytesIO(b''))
    return stream.getvalue()


def elf64_fixture(alignment=16384):
    data = bytearray(256)
    data[:7] = b'\x7fELF\x02\x01\x01'
    struct.pack_into('<HHIQQQIHHHHHH', data, 16,
                     3, 183, 1, 0, 64, 0, 0, 64, 56, 1, 0, 0, 0)
    struct.pack_into('<IIQQQQQQ', data, 64, 1, 5, 0, 0, 0, len(data), len(data), alignment)
    return bytes(data)


class APKVerificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        source = self.root / 'source'; source.mkdir()
        for name in ('main.py', 'src/config.py', 'service/main.py', 'libs/bs4/__init__.py',
                     'glossary.json', 'icon/app.png', 'icon/presplash.png', 'fonts/emt_merged.ttf',
                     'android_native/p4a_hook.py',
                     'android_native/org/emt/background/TranslationForegroundService.java',
                     'android_native/org/emt/background/UpdateCheckJobService.java',
                     'android_native/org/emt/background/EpubContentProvider.java'):
            path = source / name; path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{}' if name.endswith('.json') else '# fixture')
        spec = Path(__file__).resolve().parents[1] / 'buildozer.spec'
        (source / 'buildozer.spec').write_bytes(spec.read_bytes())
        self.stage = self.root / 'stage'
        self.manifest = prepare(source, self.stage)
        self.files = {name: (self.stage / 'app' / name).read_bytes() for name in self.manifest['files']}
        self.files['p4a_env_vars.txt'] = b'P4A_MINSDK=26\n'
        self.apk = self.root / 'fixture.apk'

    def make_apk(self, files=None, *, extra=(), special=(), include_private=True):
        with zipfile.ZipFile(self.apk, 'w') as archive:
            archive.writestr('AndroidManifest.xml', b'fixture-manifest')
            archive.writestr('classes.dex', b'fixture-dex')
            if include_private:
                archive.writestr('assets/private.tar', tar_bytes(self.files if files is None else files, special))
            for name, data in extra:
                archive.writestr(name, data)
        return self.apk

    def test_valid_app_archive_matches_every_staged_file_and_scans_python_bundle(self):
        bundle = tar_bytes({'modules/kivy/__init__.py': b'# public library fixture'})
        self.make_apk(extra=[('lib/arm64-v8a/libpybundle.so', bundle)])
        report = verify_apk(self.apk, self.stage)
        self.assertEqual(report['app_files_verified'], len(self.manifest['files']))
        self.assertGreater(report['payloads_scanned'], len(self.files))
        self.assertEqual(len(report['apk_sha256']), 64)
        self.assertEqual(list(self.root.glob('modules')), [])  # No extraction.

    def test_changed_missing_or_extra_app_file_and_pyc_only_source_are_rejected(self):
        for change in ('changed', 'missing', 'extra', 'compiled'):
            files = dict(self.files)
            if change == 'changed': files['main.py'] = b'# different build'
            elif change == 'missing': del files['main.py']
            elif change == 'extra': files['untracked.py'] = b'# stale build-cache fixture'
            else: files['main.pyc'] = files.pop('main.py')
            with self.subTest(change=change):
                self.make_apk(files)
                with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)

    def test_exact_buildozer_runtime_adapters_preserve_verified_app_content(self):
        files = dict(self.files)
        files['sitecustomize.py'] = BUILDOZER_SITECUSTOMIZE
        files['service/main.py'] = BUILDOZER_SERVICE_HEADER + files['service/main.py']
        self.make_apk(files)
        report = verify_apk(self.apk, self.stage)
        self.assertEqual(report['app_files_verified'], len(self.manifest['files']))
        self.assertEqual(len(report['builder_adjustments']), 2)

    def test_16kb_load_alignment_is_checked_in_outer_and_nested_python_libraries(self):
        for nested in (False, True):
            for alignment in (4096, 16384, 65536):
                payload = elf64_fixture(alignment)
                extra = [('lib/arm64-v8a/libfixture.so', payload)]
                if nested:
                    extra = [('lib/arm64-v8a/libpybundle.so', tar_bytes({'modules/fixture.so': payload}))]
                with self.subTest(nested=nested, alignment=alignment):
                    self.make_apk(extra=extra)
                    if alignment < 16384:
                        with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)
                    else:
                        self.assertEqual(verify_apk(self.apk, self.stage)['elf64_files_checked'], 1)

    def test_truncated_or_invalid_elf_program_table_is_rejected(self):
        for change in ('truncated', 'offset', 'entry_size', 'empty', 'file_size'):
            payload = bytearray(elf64_fixture())
            if change == 'truncated': payload = payload[:80]
            elif change == 'offset': struct.pack_into('<Q', payload, 32, 255)
            elif change == 'entry_size': struct.pack_into('<H', payload, 54, 1)
            elif change == 'empty': struct.pack_into('<H', payload, 56, 0)
            else: struct.pack_into('<Q', payload, 64 + 32, 10000)
            with self.subTest(change=change):
                self.make_apk(extra=[('lib/arm64-v8a/libfixture.so', payload)])
                with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)

    def test_aligned_host_library_cannot_ship_inside_arm64_python_bundle(self):
        payload = bytearray(elf64_fixture())
        struct.pack_into('<H', payload, 18, 62)  # A validly aligned host x86-64 wheel.
        self.make_apk(extra=[('lib/arm64-v8a/libpybundle.so',
                             tar_bytes({'modules/host-extension.so': payload}))])
        with self.assertRaisesRegex(APKVerificationError, 'ABI'):
            verify_apk(self.apk, self.stage)

    def test_buildozer_adapters_cannot_hide_modified_or_repeated_service_content(self):
        for change in ('site', 'service', 'repeated_header', 'missing_site'):
            files = dict(self.files)
            files['sitecustomize.py'] = BUILDOZER_SITECUSTOMIZE
            files['service/main.py'] = BUILDOZER_SERVICE_HEADER + files['service/main.py']
            if change == 'site': files['sitecustomize.py'] += b'# unverified code\n'
            elif change == 'service': files['service/main.py'] += b'# unverified code\n'
            elif change == 'repeated_header': files['service/main.py'] = BUILDOZER_SERVICE_HEADER + files['service/main.py']
            else: del files['sitecustomize.py']
            with self.subTest(change=change):
                self.make_apk(files)
                with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)

    def test_personal_data_is_rejected_in_private_outer_or_nested_archives(self):
        for name in ('.env', 'user_settings.json', 'resume_cursor.json', 'release_tracker.json', '.settings-transaction.json', 'checkpoints/chapter.json'):
            for location in ('private', 'outer', 'bundle'):
                files = dict(self.files); extra = []
                if location == 'private': files[name] = b'private-fixture'
                elif location == 'outer': extra = [('assets/' + name, b'private-fixture')]
                else: extra = [('lib/arm64-v8a/libpybundle.so', tar_bytes({name: b'private-fixture'}))]
                with self.subTest(name=name, location=location):
                    self.make_apk(files, extra=extra)
                    with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)

    def test_key_in_nested_zip_inside_python_bundle_is_rejected_without_logging_value(self):
        secret = 'AIza' + 'Z' * 35
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('fixture.txt', secret)
        self.make_apk(extra=[('lib/arm64-v8a/libpybundle.so', tar_bytes({'stdlib.zip': stream.getvalue()}))])
        with self.assertRaises(APKVerificationError) as error:
            verify_apk(self.apk, self.stage)
        self.assertNotIn(secret, str(error.exception))
        self.assertNotIn('fixture.txt', str(error.exception))

    def test_unsafe_paths_links_and_duplicate_tar_entries_are_rejected(self):
        for name in ('../escape', '/absolute', 'a/../../escape', 'a\\escape'):
            files = dict(self.files); files[name] = b'fixture'
            with self.subTest(name=name):
                self.make_apk(files)
                with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.REGTYPE):
            info = tarfile.TarInfo('main.py' if kind == tarfile.REGTYPE else 'link')
            info.type = kind; info.linkname = 'main.py'
            with self.subTest(kind=kind):
                self.make_apk(special=[info])
                with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)

    def test_missing_private_archive_and_duplicate_zip_entries_are_rejected(self):
        self.make_apk(include_private=False)
        with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            self.make_apk(extra=[('classes.dex', b'duplicate')])
        with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)

    def test_corrupt_crc_and_nested_compression_bomb_fail_closed(self):
        self.make_apk()
        contents = self.apk.read_bytes().replace(b'fixture-manifest', b'changed-manifest', 1)
        self.apk.write_bytes(contents)
        with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)
        self.make_apk(extra=[('assets/compressed.bin', gzip.compress(b'A' * 131072))])
        with patch('tools.verify_apk.MAX_FILE_BYTES', 65536):
            with self.assertRaises(APKVerificationError): verify_apk(self.apk, self.stage)

    def test_staging_must_still_match_its_manifest(self):
        self.make_apk()
        (self.stage / 'app/config.json').write_text('{"fixture":"changed"}')
        with self.assertRaises(ValueError): verify_apk(self.apk, self.stage)


if __name__ == '__main__':
    unittest.main()

"""Inspect APK and nested p4a archives without extracting or executing contents."""
import argparse
import configparser
import gzip
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import stat
import struct
import tarfile
import zipfile

try:
    from .prepare_android_build import KEY_PATTERN, verify
except ImportError:
    from prepare_android_build import KEY_PATTERN, verify

MAX_FILE_BYTES = 256 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
MAX_FILES = 100000
PRIVATE_NAMES = {'.env', 'gemini_api_key.enc', 'user_settings.json', 'user_models.json',
                 'user_glossary.json', 'chapter_titles_cache.json', 'arc_translations.json',
                 '.settings-transaction.json', '.api-budget.json', 'resume_cursor.json', 'release_tracker.json',
                 'illustrations_index.json', 'illustrations_cache', 'read_status.json'}
# Exact Buildozer 1.6.0 runtime adapters; arbitrary generated Python is rejected.
BUILDOZER_SITECUSTOMIZE = (b'from os.path import join, dirname\nimport sys\n'
                         b"sys.path.append(join(dirname(__file__), '_applibs'))\n")
BUILDOZER_SERVICE_HEADER = (b'import sys, os; '
                           b'sys.path = [os.path.join(os.getcwd(),'
                           b'"..", "_applibs")] + sys.path\n')


class APKVerificationError(ValueError):
    """Generic messages deliberately omit archive names and matching secrets."""


def safe_name(name):
    if '\\' in name or '\x00' in name or name.startswith('/'):
        raise APKVerificationError('APK arşivinde geçersiz yol.')
    path = PurePosixPath(name)
    if '..' in path.parts or ':' in name:
        raise APKVerificationError('APK arşivinde geçersiz yol.')
    if path.name in PRIVATE_NAMES or {'checkpoints', 'output', 'logs'} & set(path.parts):
        raise APKVerificationError('APK arşivinde kişisel veri yolu bulundu.')
    return str(path)


class ArchiveScanner:
    def __init__(self, expected_machines=None):
        self.total_bytes = 0
        self.files = 0
        self.entries = 0
        self.elf64_files_checked = 0
        self.expected_machines = expected_machines

    def check_elf_alignment(self, data):
        if not data.startswith(b'\x7fELF'):
            return
        if len(data) < 20 or data[4] not in (1, 2) or data[5] not in (1, 2):
            raise APKVerificationError('APK içinde bozuk ELF başlığı.')
        endian = '<' if data[5] == 1 else '>'
        machine = struct.unpack_from(endian + 'H', data, 18)[0]
        if self.expected_machines is not None and machine not in self.expected_machines:
            raise APKVerificationError('APK ELF mimarisi hedef Android ABI ile eşleşmiyor.')
        if data[4] == 1 or machine not in (62, 183):
            return
        if len(data) < 64:
            raise APKVerificationError('APK içinde bozuk ELF başlığı.')
        offset = struct.unpack_from(endian + 'Q', data, 32)[0]
        entry_size, count = struct.unpack_from(endian + 'HH', data, 54)
        if (offset < 64 or entry_size < 56 or not count
                or offset + entry_size * count > len(data)):
            raise APKVerificationError('APK içinde bozuk ELF program tablosu.')
        loads = 0
        for index in range(count):
            kind, _, file_offset, address, _, file_size, _, alignment = struct.unpack_from(
                endian + 'IIQQQQQQ', data, offset + index * entry_size)
            if kind != 1:
                continue
            loads += 1
            if (alignment < 16384 or alignment & (alignment - 1)
                    or file_offset % alignment != address % alignment
                    or file_offset + file_size > len(data)):
                raise APKVerificationError('APK 64-bit ELF yükleme segmenti 16 KB uyumlu değil.')
        if not loads:
            raise APKVerificationError('APK ELF yükleme segmenti bulunamadı.')
        self.elf64_files_checked += 1

    def count_entry(self):
        self.entries += 1
        if self.entries > MAX_FILES:
            raise APKVerificationError('APK arşivi tarama sınırını aşıyor.')

    def read(self, stream, size=None):
        if size is not None and size > MAX_FILE_BYTES:
            raise APKVerificationError('APK arşivi tarama sınırını aşıyor.')
        data = stream.read(min(MAX_FILE_BYTES, MAX_TOTAL_BYTES - self.total_bytes) + 1)
        self.total_bytes += len(data)
        if len(data) > MAX_FILE_BYTES or self.total_bytes > MAX_TOTAL_BYTES:
            raise APKVerificationError('APK arşivi tarama sınırını aşıyor.')
        return data

    def scan(self, data, *, depth=0, capture=False):
        self.files += 1
        if depth > 6 or self.files > MAX_FILES:
            raise APKVerificationError('APK arşivi tarama sınırını aşıyor.')
        if KEY_PATTERN.search(data):
            raise APKVerificationError('APK içinde API anahtarı biçimi bulundu.')
        self.check_elf_alignment(data)
        if data.startswith(b'\x1f\x8b'):
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                return self.scan(self.read(stream), depth=depth + 1, capture=capture)
        if data.startswith((b'PK\x03\x04', b'PK\x05\x06')):
            if capture:
                raise APKVerificationError('p4a uygulama arşivi beklenen TAR biçiminde değil.')
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                self.scan_zip(archive, depth=depth + 1)
        elif data[257:262] == b'ustar':
            return self.scan_tar(data, depth=depth + 1, capture=capture)
        elif capture:
            raise APKVerificationError('p4a uygulama arşivi okunamadı.')
        return None

    def scan_tar(self, data, *, depth, capture):
        names, hashes = set(), {}
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as archive:
            for member in archive:
                self.count_entry()
                name = safe_name(member.name)
                if name in names:
                    raise APKVerificationError('APK arşivinde yinelenen yol.')
                names.add(name)
                if member.isdir():
                    continue
                if not member.isfile():
                    raise APKVerificationError('APK arşivinde bağlantı veya özel dosya.')
                with archive.extractfile(member) as stream:
                    contents = self.read(stream, member.size)
                self.scan(contents, depth=depth)
                if capture:
                    hashes[name] = hashlib.sha256(contents).hexdigest()
        return hashes if capture else None

    def scan_zip(self, archive, *, depth=0):
        names, private = set(), None
        for member in archive.infolist():
            self.count_entry()
            name = safe_name(member.filename)
            if name in names:
                raise APKVerificationError('APK arşivinde yinelenen yol.')
            names.add(name)
            mode = member.external_attr >> 16
            if stat.S_ISLNK(mode) or member.flag_bits & 1:
                raise APKVerificationError('APK arşivinde bağlantı veya şifreli dosya.')
            if member.is_dir():
                continue
            with archive.open(member) as stream:
                contents = self.read(stream, member.file_size)
            capture = depth == 0 and name == 'assets/private.tar'
            result = self.scan(contents, depth=depth, capture=capture)
            if capture:
                private = result
        if depth == 0:
            if not {'AndroidManifest.xml', 'classes.dex', 'assets/private.tar'} <= names or private is None:
                raise APKVerificationError('APK manifest/dex/uygulama arşivi eksik.')
            return private
        return None


def verify_apk(apk, stage):
    manifest = verify(stage)
    spec = configparser.ConfigParser(interpolation=None)
    spec.read(Path(stage) / 'buildozer.spec')
    machines = {'arm64-v8a': 183, 'armeabi-v7a': 40, 'x86_64': 62, 'x86': 3}
    expected_machines = {machines[arch.strip()] for arch in spec['app']['android.archs'].split(',')}
    scanner = ArchiveScanner(expected_machines)
    try:
        with zipfile.ZipFile(apk) as archive:
            private = scanner.scan_zip(archive)
        extras = set(private) - set(manifest['files'])
        if (not set(manifest['files']) <= set(private) or 'p4a_env_vars.txt' not in extras
                or extras - {'p4a_env_vars.txt', 'sitecustomize.py'}):
            raise APKVerificationError('APK uygulama dosyaları staging manifestiyle eşleşmiyor.')
        adjustments = []
        if 'sitecustomize.py' in extras:
            if private['sitecustomize.py'] != hashlib.sha256(BUILDOZER_SITECUSTOMIZE).hexdigest():
                raise APKVerificationError('APK derleyici ek dosyası beklenen içerikle eşleşmiyor.')
            adjustments.append('Buildozer 1.6.0 sitecustomize.py')
        for name, digest in manifest['files'].items():
            if private[name] == digest:
                continue
            if name == 'service/main.py' and 'sitecustomize.py' in extras:
                original = (Path(stage) / 'app' / name).read_bytes()
                if private[name] == hashlib.sha256(BUILDOZER_SERVICE_HEADER + original).hexdigest():
                    adjustments.append('Buildozer 1.6.0 service/main.py applibs header')
                    continue
            raise APKVerificationError('APK uygulama içeriği staging manifestiyle eşleşmiyor.')
    except APKVerificationError:
        raise
    except (OSError, EOFError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile, tarfile.TarError):
        raise APKVerificationError('APK veya iç arşivleri doğrulanamadı.') from None
    return {'apk_file': Path(apk).name, 'apk_sha256': hashlib.sha256(Path(apk).read_bytes()).hexdigest(),
            'app_files_verified': len(manifest['files']), 'payloads_scanned': scanner.files,
            'bytes_scanned': scanner.total_bytes, 'builder_adjustments': adjustments,
            'elf64_files_checked': scanner.elf64_files_checked,
            'scope': 'ZIP/TAR integrity, app hashes, API-key patterns, ELF architecture and 64-bit LOAD alignment; not signature/16 KB runtime/device acceptance.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--apk', required=True, type=Path)
    args = parser.parse_args()
    try:
        report = verify_apk(args.apk, args.stage)
    except (OSError, ValueError):
        parser.exit(1, 'APK içerik doğrulaması başarısız; dosya içeriği/sır loglanmadı.\n')
    print(json.dumps(report))


if __name__ == '__main__':
    main()

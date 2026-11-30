"""Unit tests for GitHub Releases app-update checker, verified APK downloader, and Android installer."""

import hashlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock
from urllib import error as urllib_error

from src.android_notify import AndroidBackgroundManager
from src.app_update import (
    AppUpdateManager,
    ReleaseInfo,
    is_newer_version,
    parse_release_payload,
    parse_sha256_sums,
    parse_version,
    validate_github_url,
)
from src.read_status import ReadStatusStore


class _FakeHTTPResponse:
    def __init__(self, payload: bytes, *, status: int = 200, headers=None):
        self._buf = io.BytesIO(payload)
        self.status = status
        self.headers = dict(headers or {})

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeOpener:
    def __init__(self, handler):
        self._handler = handler
        self.requests = []

    def open(self, req, timeout=12.0):
        self.requests.append((req.full_url, dict(req.header_items())))
        return self._handler(req, timeout)


class AppUpdateTests(unittest.TestCase):
    def test_semantic_version_comparison(self):
        self.assertEqual(parse_version("v1.2.0"), (1, 2, 0))
        self.assertEqual(parse_version("1.10.3-beta1"), (1, 10, 3))
        self.assertTrue(is_newer_version("v1.2.0", "1.1.2"))
        self.assertTrue(is_newer_version("1.10.0", "1.2.9"))
        self.assertFalse(is_newer_version("v1.2.0", "1.2.0"))
        self.assertFalse(is_newer_version("1.1.2", "1.2.0"))

    def test_url_validation_and_sha256_parsing(self):
        self.assertEqual(
            validate_github_url("https://github.com/AlimIcten/ReZero_APKv3/releases/tag/v1.2.0"),
            "https://github.com/AlimIcten/ReZero_APKv3/releases/tag/v1.2.0",
        )
        self.assertEqual(
            validate_github_url("https://objects.githubusercontent.com/some/path.apk"),
            "https://objects.githubusercontent.com/some/path.apk",
        )
        with self.assertRaises(ValueError):
            validate_github_url("http://github.com/AlimIcten/ReZero_APKv3")
        with self.assertRaises(ValueError):
            validate_github_url("https://evil.example.com/fake.apk")

        h = "a" * 64
        sums = f"{h}  EMT_Translator-1.2.0-arm64-v8a.apk\n"
        self.assertEqual(parse_sha256_sums(sums, "EMT_Translator-1.2.0-arm64-v8a.apk"), h)
        self.assertEqual(parse_sha256_sums(sums, "other.apk"), h)

    def test_24h_throttle_etag_304_and_dismiss(self):
        release_json = json.dumps({
            "tag_name": "v1.3.0",
            "name": "v1.3.0",
            "body": "- Yeni özellikler",
            "html_url": "https://github.com/AlimIcten/ReZero_APKv3/releases/tag/v1.3.0",
            "published_at": "2026-11-30T20:00:00Z",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "EMT_Translator-1.3.0-arm64-v8a.apk",
                    "browser_download_url": "https://github.com/AlimIcten/ReZero_APKv3/releases/download/v1.3.0/EMT_Translator-1.3.0-arm64-v8a.apk",
                    "size": 23000000,
                },
                {
                    "name": "SHA256SUMS.txt",
                    "browser_download_url": "https://github.com/AlimIcten/ReZero_APKv3/releases/download/v1.3.0/SHA256SUMS.txt",
                    "size": 100,
                },
            ],
        }).encode("utf-8")

        def handler(req, timeout):
            hdrs = {k.lower(): v for k, v in req.header_items()}
            if hdrs.get("if-none-match") == 'W/"abc123"':
                raise urllib_error.HTTPError(req.full_url, 304, "Not Modified", {}, None)
            return _FakeHTTPResponse(release_json, headers={"ETag": 'W/"abc123"'})

        with tempfile.TemporaryDirectory() as tmp:
            mgr = AppUpdateManager(Path(tmp), check_interval_seconds=24 * 3600)
            opener = _FakeOpener(handler)

            # 1st check hits network.
            res1 = mgr.check_for_update("1.2.0", now=1_700_000_000, opener=opener)
            self.assertTrue(res1.checked_network)
            self.assertTrue(res1.update_available)
            self.assertFalse(res1.dismissed)
            self.assertEqual(res1.release.version, "1.3.0")
            self.assertEqual(len(opener.requests), 1)

            # 2nd check 2 hours later does NOT hit network (returns cached result).
            res2 = mgr.check_for_update("1.2.0", now=1_700_000_000 + 7200, opener=opener)
            self.assertFalse(res2.checked_network)
            self.assertTrue(res2.update_available)
            self.assertEqual(len(opener.requests), 1)

            # Dismissing v1.3.0 marks it dismissed in cached result.
            mgr.dismiss_version("1.3.0")
            res3 = mgr.check_for_update("1.2.0", now=1_700_000_000 + 7500, opener=opener)
            self.assertTrue(res3.dismissed)
            self.assertEqual(len(opener.requests), 1)

            # After 24 hours, hits network with If-None-Match and handles 304 gracefully.
            res4 = mgr.check_for_update("1.2.0", now=1_700_000_000 + 24 * 3600 + 10, opener=opener)
            self.assertTrue(res4.checked_network)
            self.assertTrue(res4.update_available)
            self.assertTrue(res4.dismissed)
            self.assertEqual(len(opener.requests), 2)

            # Force check bypasses throttle and dismissed flag.
            res5 = mgr.check_for_update("1.2.0", force=True, now=1_700_000_000 + 24 * 3600 + 20, opener=opener)
            self.assertTrue(res5.checked_network)
            self.assertFalse(res5.dismissed)
            self.assertEqual(len(opener.requests), 3)

    def test_download_apk_verifies_sha256_and_cleans_stale_files(self):
        apk_bytes = b"PK\x03\x04" + b"fake-apk-payload" * 128
        good_hash = hashlib.sha256(apk_bytes).hexdigest()
        sums_bytes = f"{good_hash}  EMT_Translator-1.3.0-arm64-v8a.apk\n".encode("utf-8")

        rel = ReleaseInfo(
            tag_name="v1.3.0",
            version="1.3.0",
            name="v1.3.0",
            body="",
            html_url="https://github.com/AlimIcten/ReZero_APKv3/releases/tag/v1.3.0",
            apk_url="https://github.com/AlimIcten/ReZero_APKv3/releases/download/v1.3.0/EMT_Translator-1.3.0-arm64-v8a.apk",
            apk_name="EMT_Translator-1.3.0-arm64-v8a.apk",
            apk_size=len(apk_bytes),
            sha256_url="https://github.com/AlimIcten/ReZero_APKv3/releases/download/v1.3.0/SHA256SUMS.txt",
        )

        def handler(req, timeout):
            if req.full_url.endswith("SHA256SUMS.txt"):
                return _FakeHTTPResponse(sums_bytes)
            return _FakeHTTPResponse(apk_bytes, headers={"Content-Length": str(len(apk_bytes))})

        with tempfile.TemporaryDirectory() as tmp:
            mgr = AppUpdateManager(Path(tmp))
            dest = Path(tmp) / "updates"
            dest.mkdir()
            stale = dest / "EMT_Translator-1.0.0-arm64-v8a.apk"
            stale.write_bytes(b"PK\x03\x04old")

            progress_events = []
            apk_path, verified = mgr.download_apk(
                rel,
                dest,
                progress_callback=lambda dl, tot: progress_events.append((dl, tot)),
                opener=_FakeOpener(handler),
            )
            self.assertTrue(verified)
            self.assertTrue(apk_path.is_file())
            self.assertEqual(apk_path.read_bytes(), apk_bytes)
            self.assertFalse(stale.exists())
            self.assertTrue(progress_events)

            # Corrupt hash must fail and not leave .part files behind.
            bad_sums = f"{'0' * 64}  EMT_Translator-1.3.0-arm64-v8a.apk\n".encode("utf-8")

            def bad_handler(req, timeout):
                if req.full_url.endswith("SHA256SUMS.txt"):
                    return _FakeHTTPResponse(bad_sums)
                return _FakeHTTPResponse(apk_bytes)

            with self.assertRaises(ValueError):
                mgr.download_apk(rel, dest, opener=_FakeOpener(bad_handler))
            self.assertEqual(list(dest.glob("*.part")), [])

    def test_android_install_apk_permission_and_content_uri_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            cache_dir.mkdir()
            apk_file = Path(tmp) / "EMT_Translator-1.3.0-arm64-v8a.apk"
            apk_file.write_bytes(b"PK\x03\x04apk")

            launched = []
            can_install_state = [False]

            class _FakePathObj:
                def __init__(self, p):
                    self._p = str(p)

                def getAbsolutePath(self):
                    return self._p

            class _FakePM:
                def canRequestPackageInstalls(self):
                    return can_install_state[0]

            class _FakeCtx:
                def getPackageName(self):
                    return "org.emt.test"

                def getCacheDir(self):
                    return _FakePathObj(cache_dir)

                def getPackageManager(self):
                    return _FakePM()

                def startActivity(self, intent):
                    launched.append(intent)

            class _FakeIntent:
                ACTION_VIEW = "android.intent.action.VIEW"
                FLAG_GRANT_READ_URI_PERMISSION = 1
                FLAG_ACTIVITY_NEW_TASK = 268435456

                def __init__(self, action, uri=None):
                    self.action = action
                    self.uri = uri
                    self.mime = None
                    self.flags = 0

                def setDataAndType(self, uri, mime):
                    self.uri = uri
                    self.mime = mime

                def addFlags(self, flag):
                    self.flags |= flag

            class _FakeUri:
                @staticmethod
                def parse(text):
                    return text

            class _FakeSettings:
                ACTION_MANAGE_UNKNOWN_APP_SOURCES = "android.settings.MANAGE_UNKNOWN_APP_SOURCES"

            class _FakeBuildVersion:
                SDK_INT = 34

            class _FakePythonActivity:
                mActivity = _FakeCtx()

            fake_jnius = types.ModuleType("jnius")

            def _autoclass(name):
                mapping = {
                    "org.kivy.android.PythonActivity": _FakePythonActivity,
                    "android.content.Intent": _FakeIntent,
                    "android.net.Uri": _FakeUri,
                    "android.os.Build$VERSION": _FakeBuildVersion,
                    "android.provider.Settings": _FakeSettings,
                    "java.lang.String": lambda s: str(s),
                }
                return mapping[name]

            fake_jnius.autoclass = _autoclass

            mgr = AndroidBackgroundManager()
            mgr.is_android = True
            mgr._context = _FakePythonActivity.mActivity
            with mock.patch.dict(sys.modules, {"jnius": fake_jnius}), mock.patch.object(
                mgr, "_init_android_handles", return_value=True
            ):
                # Without install permission -> opens settings screen.
                ok1, msg1 = mgr.install_apk_file(str(apk_file))
                self.assertFalse(ok1)
                self.assertIn("izin", msg1.lower())
                self.assertEqual(launched[-1].action, "android.settings.MANAGE_UNKNOWN_APP_SOURCES")
                self.assertEqual(launched[-1].uri, "package:org.emt.test")

                # With permission -> stages APK and launches ACTION_VIEW with content://.../updates/
                can_install_state[0] = True
                ok2, msg2 = mgr.install_apk_file(str(apk_file))
                self.assertTrue(ok2)
                self.assertEqual(launched[-1].action, "android.intent.action.VIEW")
                self.assertEqual(
                    launched[-1].uri,
                    "content://org.emt.test.epubprovider/updates/EMT_Translator-1.3.0-arm64-v8a.apk",
                )
                self.assertEqual(launched[-1].mime, "application/vnd.android.package-archive")
                self.assertTrue((cache_dir / "emt-updates" / "EMT_Translator-1.3.0-arm64-v8a.apk").is_file())

        # Also verify EpubContentProvider.java serves /updates/*.apk with APK MIME type.
        java_src = (
            Path(__file__).resolve().parents[1]
            / "android_native/org/emt/background/EpubContentProvider.java"
        ).read_text(encoding="utf-8")
        self.assertIn("application/vnd.android.package-archive", java_src)
        self.assertIn('"updates".equals(rootKey)', java_src)
        self.assertIn("emt-updates", java_src)

    def test_read_status_store_positions_backward_compatible(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Legacy schema-1 file without 'positions' must load cleanly.
            legacy_path = Path(tmp) / "read_status.json"
            legacy_path.write_text(
                json.dumps({"schema_version": 1, "read_ids": ["arc9_chapter1"]}),
                encoding="utf-8",
            )
            store = ReadStatusStore(Path(tmp))
            self.assertTrue(store.is_read("arc9_chapter1"))
            self.assertIsNone(store.get_position("arc9_chapter1"))

            store.set_position("arc9_chapter1", block_index=14, progress=0.42)
            pos = store.get_position("arc9_chapter1")
            self.assertEqual(pos["block_index"], 14)
            self.assertAlmostEqual(pos["progress"], 0.42, places=3)
            self.assertTrue(store.is_read("arc9_chapter1"))


if __name__ == "__main__":
    unittest.main()

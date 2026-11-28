"""Offline unit tests for Re:Zero Wiki Arc-to-LN illustration discovery and local cache."""

import json
import os
from pathlib import Path
import tempfile
import time
import unittest
import urllib.parse

from src.illustration_cache import IllustrationCache, detect_image_extension
from src.wiki_illustrations import (
    DEFAULT_ARC_VOLUMES,
    IllustrationItem,
    IllustrationRepository,
    WikiIllustrationClient,
    build_fandom_image_url,
    classify_illustration_kind,
    is_illustration_filename,
)

# Minimal valid JPEG and PNG headers for magic-byte validation
_FAKE_JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
_FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


class WikiIllustrationTests(unittest.TestCase):
    def test_fandom_url_normalization_forces_original_and_width(self):
        raw = "https://static.wikia.nocookie.net/rezero/images/a/ab/Volume_26_Cover.png/revision/latest?cb=20210301"
        thumb = build_fandom_image_url(raw, max_width=420)
        self.assertIn("/revision/latest/scale-to-width-down/420", thumb)
        self.assertIn("format=original", thumb)

        scaled = "https://static.wikia.nocookie.net/rezero/images/a/ab/Volume_26_Cover.png/revision/latest/scale-to-width-down/1000?cb=1"
        full = build_fandom_image_url(scaled, max_width=1400)
        self.assertIn("/revision/latest/scale-to-width-down/1400", full)
        self.assertNotIn("scale-to-width-down/1000", full)

        self.assertEqual(build_fandom_image_url("javascript:alert(1)", max_width=420), "")

    def test_filename_filtering_and_classification(self):
        self.assertTrue(is_illustration_filename("Volume_26_Cover.png"))
        self.assertTrue(is_illustration_filename("Volume_26_1.jpeg"))
        self.assertFalse(is_illustration_filename("Wiki_Logo.png"))
        self.assertFalse(is_illustration_filename("Navbox_icon.png"))
        self.assertFalse(is_illustration_filename("Diagram.svg"))

        self.assertEqual(classify_illustration_kind("Volume_26_Cover.png", 26), "cover")
        self.assertEqual(classify_illustration_kind("Volume_26.png", 26), "cover")
        self.assertEqual(classify_illustration_kind("Volume_26_Color_1.jpg", 26), "color")
        self.assertEqual(classify_illustration_kind("Volume_26_Illustration_2.png", 26), "illustration")

    def test_discover_arc_volumes_merges_new_and_ignores_unrelated_crossrefs(self):
        def fake_get_json(url: str):
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            page = qs.get("page", [""])[0]
            if page == "Arc_10":
                return {
                    "parse": {
                        "links": [
                            {"title": "Re:Zero Light Novel Volume 1"},  # unrelated footnote
                            {"title": "Re:Zero Light Novel Volume 44"},
                            {"title": "Re:Zero Light Novel Volume 45"},
                            {"title": "Re:Zero Light Novel Volume 47"},  # newly published volume
                        ]
                    }
                }
            if page == "Arc_7":
                # Navbox contains all volumes 1..43; Arc 7 must stay strictly within 26..33
                return {
                    "parse": {
                        "links": [{"title": f"Re:Zero Light Novel Volume {v}"} for v in range(1, 44)]
                    }
                }
            raise RuntimeError("network offline")

        client = WikiIllustrationClient(http_get_json=fake_get_json)
        self.assertEqual(client.discover_arc_volumes(10), [44, 45, 46, 47])
        self.assertEqual(client.discover_arc_volumes(7), list(DEFAULT_ARC_VOLUMES[7]))
        # Offline fallback uses verified baseline
        self.assertEqual(client.discover_arc_volumes(6), list(DEFAULT_ARC_VOLUMES[6]))

    def test_fetch_volume_illustrations_filters_small_icons_and_sorts_naturally(self):
        def fake_get_json(url: str):
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            action = qs.get("action", [""])[0]
            if action == "parse":
                return {
                    "parse": {
                        "images": [
                            "Wiki_Logo.png",
                            "Tiny_Badge.png",
                            "Volume_26_10.png",
                            "Volume_26_2.png",
                            "Volume_26_Color_1.png",
                            "Volume_26_Cover.png",
                        ]
                    }
                }
            return {
                "query": {
                    "pages": [
                        {
                            "title": "File:Tiny Badge.png",
                            "imageinfo": [{"url": "https://static.wikia.nocookie.net/rezero/images/t.png", "width": 64, "height": 64}],
                        },
                        {
                            "title": "File:Volume 26 10.png",
                            "imageinfo": [{"url": "https://static.wikia.nocookie.net/rezero/images/10.png", "width": 800, "height": 1200}],
                        },
                        {
                            "title": "File:Volume 26 2.png",
                            "imageinfo": [{"url": "https://static.wikia.nocookie.net/rezero/images/2.png", "width": 800, "height": 1200}],
                        },
                        {
                            "title": "File:Volume 26 Color 1.png",
                            "imageinfo": [{"url": "https://static.wikia.nocookie.net/rezero/images/c1.png", "width": 1200, "height": 900}],
                        },
                        {
                            "title": "File:Volume 26 Cover.png",
                            "imageinfo": [{"url": "https://static.wikia.nocookie.net/rezero/images/cov.png", "width": 900, "height": 1300}],
                        },
                    ]
                }
            }

        client = WikiIllustrationClient(http_get_json=fake_get_json)
        items = client.fetch_volume_illustrations(26)
        self.assertEqual([it.kind for it in items], ["cover", "color", "illustration", "illustration"])
        self.assertEqual([it.filename for it in items], [
            "Volume_26_Cover.png",
            "Volume_26_Color_1.png",
            "Volume_26_2.png",
            "Volume_26_10.png",
        ])
        self.assertEqual(items[0].title, "Cilt 26 · Kapak")
        self.assertIn("scale-to-width-down/280", items[0].thumb_url)
        self.assertIn("scale-to-width-down/1400", items[0].full_url)

    def test_discover_available_arcs_skips_empty_stubs_and_adds_real_new_arcs(self):
        def fake_get_json(url: str):
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            if qs.get("list") == ["allpages"]:
                return {
                    "query": {
                        "allpages": [
                            {"title": "Arc 10"},
                            {"title": "Arc 11"},
                            {"title": "Arc 12"},
                            {"title": "Arc 7/Gallery"},
                        ]
                    }
                }
            page = qs.get("page", [""])[0]
            if page == "Arc_11":
                return {
                    "parse": {
                        "links": [
                            {"title": "Re:Zero Light Novel Volume 1"},  # navbox old link
                            {"title": "Re:Zero Light Novel Volume 47"},  # real new volume
                        ]
                    }
                }
            # Arc_12 is an empty future stub with only old navbox links
            return {
                "parse": {
                    "links": [{"title": "Re:Zero Light Novel Volume 1"}]
                }
            }

        client = WikiIllustrationClient(http_get_json=fake_get_json)
        arcs = client.discover_available_arcs()
        self.assertIn(11, arcs)
        self.assertNotIn(12, arcs)

    def test_toc_manager_available_arcs_excludes_phantom_arc11_until_real_chapter_exists(self):
        from src.toc_manager import TOCManager
        with tempfile.TemporaryDirectory() as tmp:
            mgr = TOCManager(Path(tmp))
            self.assertEqual(mgr.get_available_arcs("wct"), list(range(1, 11)))
            self.assertNotIn(11, mgr.get_available_arcs("wct"))

            # When a real Arc 11 chapter is discovered and stored, Arc 11 appears automatically
            mgr.data["wct"]["11"] = {"1": {"orig": "Arc 11 Ch 1", "tr": ""}}
            self.assertEqual(mgr.get_available_arcs("wct"), list(range(1, 12)))

    def test_gallery_repository_hides_empty_future_arc11_stub_from_available_arcs(self):
        import json
        from src.wiki_illustrations import IllustrationRepository, INDEX_SCHEMA_VERSION

        with tempfile.TemporaryDirectory() as tmp:
            idx_path = Path(tmp) / "illustrations_index.json"
            idx_path.write_text(
                json.dumps({
                    "schema_version": INDEX_SCHEMA_VERSION,
                    "available_arcs": list(range(1, 12)),
                    "arcs": {
                        "10": {"volumes": [44, 45, 46], "fetched_at": 100.0},
                        "11": {"volumes": [], "fetched_at": 100.0},
                    },
                    "volumes": {},
                }),
                encoding="utf-8",
            )
            repo = IllustrationRepository(Path(tmp))
            arcs = repo.get_available_arcs()
            self.assertEqual(arcs, list(range(1, 11)))
            self.assertNotIn(11, arcs)

            # Once Arc 11 genuinely has a volume, it appears automatically
            idx_path.write_text(
                json.dumps({
                    "schema_version": INDEX_SCHEMA_VERSION,
                    "available_arcs": list(range(1, 12)),
                    "arcs": {
                        "10": {"volumes": [44, 45, 46], "fetched_at": 100.0},
                        "11": {"volumes": [47], "fetched_at": 100.0},
                    },
                    "volumes": {},
                }),
                encoding="utf-8",
            )
            repo2 = IllustrationRepository(Path(tmp))
            self.assertIn(11, repo2.get_available_arcs())

    def test_repository_persists_index_and_respects_ttl_and_corrupt_file(self):
        calls = {"discover": 0, "fetch": 0}

        class StubClient:
            def discover_arc_volumes(self, arc: int):
                calls["discover"] += 1
                return [1]

            def fetch_volume_illustrations(self, volume: int):
                calls["fetch"] += 1
                return [
                    IllustrationItem(
                        volume=volume,
                        filename=f"Volume_{volume}_Cover.png",
                        title=f"Cilt {volume} · Kapak",
                        kind="cover",
                        thumb_url="https://static.wikia.nocookie.net/rezero/images/1.jpg",
                        full_url="https://static.wikia.nocookie.net/rezero/images/1_full.jpg",
                        width=900,
                        height=1300,
                    )
                ]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = IllustrationRepository(root, client=StubClient(), ttl_seconds=3600)
            cat1 = repo.refresh_arc(1)
            self.assertEqual(len(cat1.items), 1)
            self.assertFalse(cat1.from_cache)
            self.assertEqual(calls, {"discover": 1, "fetch": 1})

            # Fresh cache avoids network
            cat2 = repo.refresh_arc(1)
            self.assertTrue(cat2.from_cache)
            self.assertEqual(calls, {"discover": 1, "fetch": 1})

            # New repository instance reads persisted JSON
            repo2 = IllustrationRepository(root, client=StubClient(), ttl_seconds=3600)
            cached = repo2.get_cached_arc(1)
            self.assertEqual(len(cached.items), 1)
            self.assertEqual(cached.items[0].title, "Cilt 1 · Kapak")

            # Corrupt index degrades gracefully instead of crashing
            (root / "illustrations_index.json").write_text("{broken", encoding="utf-8")
            repo3 = IllustrationRepository(root, client=StubClient(), ttl_seconds=3600)
            self.assertEqual(repo3.get_cached_arc(1).items, [])


class IllustrationCacheTests(unittest.TestCase):
    def test_magic_byte_detection_and_rejection(self):
        self.assertEqual(detect_image_extension(_FAKE_JPG), ".jpg")
        self.assertEqual(detect_image_extension(_FAKE_PNG), ".png")
        self.assertIsNone(detect_image_extension(b"<html>404</html>"))
        self.assertIsNone(detect_image_extension(b"RIFF\x00\x00\x00\x00WEBP"))

    def test_cache_download_hit_eviction_and_clear(self):
        downloads = []

        def fake_get(url: str) -> bytes:
            downloads.append(url)
            if "bad" in url:
                return b"<html>error</html>"
            if "png" in url:
                return _FAKE_PNG
            return _FAKE_JPG + (b"x" * (600 * 1024))  # ~600 KiB

        with tempfile.TemporaryDirectory() as tmp:
            cache = IllustrationCache(Path(tmp), max_bytes=1024 * 1024, http_get_bytes=fake_get)
            p1 = cache.fetch_to_cache("https://example.test/a.jpg", tier="thumb")
            self.assertIsNotNone(p1)
            self.assertTrue(p1.is_file())
            self.assertEqual(p1.suffix, ".jpg")
            # Second fetch is a disk hit
            p1_again = cache.fetch_to_cache("https://example.test/a.jpg", tier="thumb")
            self.assertEqual(p1, p1_again)
            self.assertEqual(len(downloads), 1)

            # Invalid HTML response raises and leaves no partial file
            with self.assertRaises(ValueError):
                cache.fetch_to_cache("https://example.test/bad.jpg", tier="thumb")

            # Trigger LRU eviction (> 1 MiB budget)
            os.utime(p1, (time.time() - 100, time.time() - 100))
            p2 = cache.fetch_to_cache("https://example.test/b.jpg", tier="full")
            self.assertTrue(p2.is_file())
            self.assertFalse(p1.exists())
            self.assertEqual(cache.stats().file_count, 1)

            removed = cache.clear()
            self.assertEqual(removed, 1)
            self.assertEqual(cache.stats().file_count, 0)

    def test_full_tier_prefers_unscaled_fandom_origin_and_falls_back_on_503(self):
        from src.illustration_cache import build_download_candidates

        scaled_url = (
            "https://static.wikia.nocookie.net/rezero/images/1/1f/Re_Zero_Light_Novel_44_2.png"
            "/revision/latest/scale-to-width-down/1400?cb=20260324152715&format=original"
        )
        cands = build_download_candidates(scaled_url, tier="full")
        self.assertEqual(len(cands), 3)
        self.assertNotIn("scale-to-width-down", cands[0])
        self.assertEqual(cands[1], scaled_url)
        self.assertIn("scale-to-width-down/1000", cands[2])

        seen = []

        def fake_get(u: str) -> bytes:
            seen.append(u)
            if "scale-to-width-down" in u:
                raise RuntimeError("HTTP 503")
            return _FAKE_PNG

        with tempfile.TemporaryDirectory() as tmp:
            cache = IllustrationCache(Path(tmp), http_get_bytes=fake_get)
            saved = cache.fetch_to_cache(scaled_url, tier="full")
            self.assertIsNotNone(saved)
            self.assertTrue(saved.is_file())
            self.assertEqual(saved.suffix, ".png")
            # Raw origin succeeded on first try without hitting the 503 resizer
            self.assertEqual(seen, [cands[0]])
            # Subsequent lookup by original full_url is an immediate cache hit
            self.assertEqual(cache.get_cached_path(scaled_url, tier="full"), saved)

            # Also verify fallback works if raw origin fails (e.g. >20 MiB) and 1000px succeeds
            seen2 = []

            def fake_fallback(u: str) -> bytes:
                seen2.append(u)
                if "scale-to-width-down/1000" not in u:
                    raise RuntimeError("HTTP 503")
                return _FAKE_JPG

            cache2 = IllustrationCache(Path(tmp) / "c2", http_get_bytes=fake_fallback)
            saved2 = cache2.fetch_to_cache(scaled_url, tier="full")
            self.assertIsNotNone(saved2)
            self.assertEqual(saved2.suffix, ".jpg")
            self.assertEqual(seen2, cands)


if __name__ == "__main__":
    unittest.main()

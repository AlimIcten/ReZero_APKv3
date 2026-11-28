"""Durable local budgets under real process/thread contention; no network."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from src.api_budget import APIBudget
from src.api_manager import APIKeyManager, APIKeySlot
from src import config
from src.exceptions import (APIBudgetError, APIHTTPError, APIPairUnavailableError, AllKeysExhaustedError,
                            ConfigValidationError, TranslationCancelledError)
from src.gemini_client import GeminiClient
from src.rate_limiter import RateLimiter
from test_stress_suite import inline_to_thread


class APIBudgetTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.now = 1793059200.0
        self.budget = APIBudget(self.root, 120, 0, clock=lambda: self.now)

    def test_limits_survive_new_instances_without_storing_keys_or_content(self):
        key = "fixture-key-must-not-appear-on-disk"
        for _ in range(3):
            attempt, wait, unavailable = self.budget.reserve(key, "model", 3, 3)
            self.assertIsNotNone(attempt)
            self.budget.finish(attempt, 7)
        other = APIBudget(self.root, 120, 0, clock=lambda: self.now)
        self.assertEqual(other.reserve(key, "model", 3, 3), (None, 0.0, True))
        self.assertEqual(other.stats([key, key]), {"requests": 3, "tokens": 21, "unknown": 0, "failed": 0})
        self.assertNotIn(key, self.budget.path.read_text())
        self.assertNotIn("model", self.budget.path.read_text())
        self.assertEqual(self.budget.path.stat().st_mode & 0o777, 0o600)

    def test_pair_limit_leaves_other_models_and_keys_available(self):
        self.budget.reserve("one", "first", 3, 1)
        self.assertEqual(self.budget.reserve("one", "first", 3, 1)[2], True)
        self.assertIsNotNone(self.budget.reserve("one", "second", 3, 2)[0])
        self.assertIsNotNone(self.budget.reserve("two", "first", 3, 1)[0])

    def test_explicit_reenable_only_changes_selected_disabled_flags(self):
        attempt, _, _ = self.budget.reserve('one', 'first', 1, 1)
        self.budget.finish(attempt, 17, failed=True)
        self.budget.block('one', 'first', disabled=True, whole_key=True, seconds=60)
        for key, model in [('one', 'first'), ('one', 'other'), ('two', 'first')]:
            self.budget.block(key, model, disabled=True, seconds=30)
        before = json.loads(self.budget.path.read_text())
        self.assertEqual(self.budget.reenable([('one', 'first'), ('one', 'first')]), 2)
        after = json.loads(self.budget.path.read_text())
        key_id, pair_id = self.budget.identifiers('one', 'first')
        before['keys'][key_id]['disabled'] = False
        before['pairs'][pair_id]['disabled'] = False
        self.assertEqual(after, before)
        # Reopening never bypasses the daily limit or Retry-After.
        self.assertTrue(self.budget.reserve('one', 'first', 1, 1)[2])
        self.assertEqual(self.budget.reserve('one', 'first', 10, 10), (None, 60.0, False))
        self.assertTrue(self.budget.reserve('one', 'other')[2])
        self.assertTrue(self.budget.reserve('two', 'first')[2])
        self.assertEqual(self.budget.reenable([('one', 'first')]), 0)
        self.now += 60
        self.assertIsNotNone(self.budget.reserve('one', 'first', 10, 10)[0])

    def test_reenable_preserves_pending_unknown_attempts_and_fails_closed(self):
        self.budget.reserve('one', 'first')
        self.budget.block('one', 'first', disabled=True)
        before = self.budget.path.read_bytes()
        with patch('src.api_budget._atomic_write_json', side_effect=OSError('disk full')):
            with self.assertRaises(APIBudgetError):
                self.budget.reenable([('one', 'first')])
        self.assertEqual(self.budget.path.read_bytes(), before)
        self.assertTrue(self.budget.reserve('one', 'first')[2])
        self.budget.reenable([('one', 'first')])
        data = json.loads(self.budget.path.read_text())
        self.assertEqual(len(data['pending']), 1)
        self.assertEqual(self.budget.stats(['one'])['unknown'], 1)

    def test_global_sliding_window_and_minimum_delay_are_shared(self):
        self.budget.configure(2, 3)
        self.assertIsNotNone(self.budget.reserve("one", "first")[0])
        self.assertEqual(self.budget.reserve("two", "second"), (None, 3.0, False))
        self.now += 3
        self.assertIsNotNone(self.budget.reserve("two", "second")[0])
        self.assertEqual(self.budget.reserve("three", "third"), (None, 57.0, False))
        self.now += 57
        self.assertIsNotNone(self.budget.reserve("three", "third")[0])

    def test_day_reset_keeps_totals_and_clock_rollback_does_not_refill_quota(self):
        self.budget.reserve("one", "first", 1, 1)
        self.now -= 86400
        self.assertTrue(self.budget.reserve("one", "first", 1, 1)[2])
        self.now += 2 * 86400
        self.assertIsNotNone(self.budget.reserve("one", "first", 1, 1)[0])
        self.assertEqual(self.budget.stats(["one"])["requests"], 2)

    def test_clock_rollback_does_not_refill_minute_window(self):
        self.budget.configure(1, 0)
        self.budget.reserve("one", "first")
        self.now -= 30
        self.assertEqual(self.budget.reserve("two", "first"), (None, 90.0, False))

    def test_retry_after_and_permanent_failures_survive_restart(self):
        self.budget.block("one", "first", seconds=123)
        self.budget.block("one", "second", disabled=True)
        self.budget.block("two", "first", disabled=True, whole_key=True)
        other = APIBudget(self.root, clock=lambda: self.now)
        candidates = [("one", "first", 2000, 2000), ("one", "second", 2000, 2000),
                      ("two", "second", 2000, 2000), ("three", "first", 2000, 2000)]
        self.assertEqual(other.availability(candidates), [(False, 123), (False, 0), (False, 0), (True, 0)])
        self.now += 123
        self.assertEqual(other.availability(candidates)[0], (True, 0))

    def test_completion_is_idempotent_and_failed_unknown_usage_is_retained(self):
        known = self.budget.reserve("one", "first")[0]
        unknown = self.budget.reserve("one", "first")[0]
        self.budget.finish(known, 11)
        self.budget.finish(known, 11)
        self.budget.finish(unknown, failed=True)
        self.budget.finish(unknown, failed=True)
        self.assertEqual(self.budget.stats(["one"]), {"requests": 2, "tokens": 11, "unknown": 1, "failed": 1})

    def test_corrupt_ledger_is_not_replaced_with_empty_quota(self):
        for raw in ("{bad", "[]", '{"version":999}', '{"version":1,"policy":null}'):
            with self.subTest(raw=raw):
                self.budget.path.write_text(raw)
                with self.assertRaises(ConfigValidationError):
                    self.budget.reserve("one", "first")
                self.assertEqual(self.budget.path.read_text(), raw)

    def test_failed_atomic_write_does_not_reserve_or_dispatch(self):
        self.budget.reserve("one", "first")
        before = self.budget.path.read_bytes()
        manager = APIKeyManager([APIKeySlot("one", ["first"])], budget=self.budget)
        client = GeminiClient(manager, RateLimiter(120, 0), post=lambda *a: self.fail("HTTP must not run"))
        with patch("src.api_budget._atomic_write_json", side_effect=OSError("full disk")):
            with self.assertRaises(APIBudgetError):
                asyncio.run(client.generate(manager.get_next(), {}))
        self.assertEqual(self.budget.path.read_bytes(), before)

    def test_real_thread_daily_reservations_are_atomic(self):
        def reserve(_):
            local = APIBudget(self.root, 120, 0, clock=lambda: self.now)
            attempt, _, _ = local.reserve("one", "first", 17, 17)
            if attempt:
                local.finish(attempt, 3)
            return attempt is not None
        with ThreadPoolExecutor(max_workers=8) as pool:
            granted = list(pool.map(reserve, range(80)))
        self.assertEqual(sum(granted), 17)
        self.assertEqual(self.budget.stats(["one"]), {"requests": 17, "tokens": 51, "unknown": 0, "failed": 0})

    def test_real_processes_share_daily_budget(self):
        script = """
import sys
from src.api_budget import APIBudget
b = APIBudget(sys.argv[1], int(sys.argv[3]), 0, clock=lambda: 1793059200.0)
grants = 0
for _ in range(20):
    attempt, _, _ = b.reserve('fixture', 'first', int(sys.argv[2]), int(sys.argv[2]))
    if attempt:
        b.finish(attempt, 2)
        grants += 1
print(grants, flush=True)
"""
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]), KIVY_NO_CONSOLELOG="1")
        for label, daily, rpm, expected in (("daily", 11, 120, 11), ("minute", 100, 2, 2)):
            with self.subTest(limit=label):
                directory = self.root / label
                processes = [subprocess.Popen([sys.executable, "-c", script, str(directory), str(daily), str(rpm)], env=env,
                                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(3)]
                try:
                    granted = 0
                    for process in processes:
                        out, err = process.communicate(timeout=15)
                        self.assertEqual(process.returncode, 0, err.decode())
                        granted += int(out)
                    self.assertEqual(granted, expected)
                finally:
                    for process in processes:
                        if process.poll() is None:
                            process.kill(); process.communicate()
                self.assertEqual(APIBudget(directory).stats(["fixture"])["tokens"], expected * 2)

    def test_process_death_after_reservation_preserves_unknown_consumption(self):
        script = """
import os, sys
from src.api_budget import APIBudget
b = APIBudget(sys.argv[1], 120, 0, clock=lambda: 1793059200.0)
b.reserve('fixture', 'first', 1, 1)
os._exit(37)
"""
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        result = subprocess.run([sys.executable, "-c", script, str(self.root)], env=env,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 37)
        self.assertTrue(self.budget.reserve("fixture", "first", 1, 1)[2])
        self.assertEqual(self.budget.stats(["fixture"])["unknown"], 1)

    def test_cancelled_waiter_does_not_reserve_daily_budget(self):
        self.budget.configure(1, 0)
        self.budget.reserve("one", "first")
        manager = APIKeyManager([APIKeySlot("one", ["first"])], budget=self.budget)
        cancel = threading.Event()
        async def stop(*args): cancel.set()
        with patch("src.api_manager.interruptible_sleep", stop):
            with self.assertRaises(TranslationCancelledError):
                asyncio.run(manager.acquire_usage(manager.get_next(), cancel))
        self.assertEqual(self.budget.stats(["one"])["requests"], 1)

    def test_cancellation_while_waiting_for_file_lock_does_not_reserve(self):
        import fcntl
        cancel = threading.Event()
        lock = self.budget.path.with_name(f".{self.budget.path.name}.lock")
        with lock.open("a+b") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            timer = threading.Timer(0.1, cancel.set); timer.start()
            try:
                with self.assertRaises(TranslationCancelledError):
                    self.budget.reserve("one", "first", cancel_event=cancel)
            finally:
                timer.join(timeout=2)
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        self.assertFalse(self.budget.path.exists())

    def test_stale_pair_selection_is_rejected_before_http(self):
        manager = APIKeyManager([APIKeySlot("one", ["first", "second"])], budget=self.budget)
        pair = manager.get_next()
        self.budget.block("one", "first", disabled=True)
        client = GeminiClient(manager, RateLimiter(120, 0), post=lambda *a: self.fail("HTTP must not run"))
        with self.assertRaises(APIPairUnavailableError):
            asyncio.run(client.generate(pair, {}))
        self.assertEqual(manager.get_next().model_name, "second")
        self.assertEqual(manager.get_stats()["total_requests"], 0)

    def test_failed_usage_commit_stops_translator_without_another_post(self):
        from src.translator import GeminiTranslator
        manager = APIKeyManager([APIKeySlot("one", ["first"])], budget=self.budget)
        translator = GeminiTranslator(manager, RateLimiter(120, 0))
        response = {"candidates": [{"content": {"parts": [{"text": "Türkçe Başlık"}]}}],
                    "usageMetadata": {"totalTokenCount": 7}}
        with patch("src.translator._post_json_sync", return_value=response) as post, \
                patch("asyncio.to_thread", new=inline_to_thread), \
                patch.object(self.budget, "finish", side_effect=APIBudgetError("budget write failed")):
            with self.assertRaises(APIBudgetError):
                asyncio.run(translator.translate_title("Chapter 1: An English title", "wct", chapter_key="1"))
        self.assertEqual(post.call_count, 1)
        self.assertEqual(manager.get_stats()["total_requests"], 1)
        self.assertEqual(manager.get_stats()["unknown_usage_requests"], 1)

    def test_managers_share_cooldown_tokens_and_configured_pair_limits(self):
        cfg = config.Config(api_keys=[config.APIKeyEntry("fixture", ["first", "second"],
                                                        daily_limit=3, model_daily_limits={"first": 1})],
                            rate_limit=config.RateLimitConfig(120, 0))
        with patch("src.config.get_platform_paths", return_value=(self.root,) * 5):
            first = APIKeyManager.from_config(cfg)
            pair = first.get_next()
            attempt = asyncio.run(first.acquire_usage(pair))
            first.record_tokens(pair, 5, attempt)
            second = APIKeyManager.from_config(cfg)
            self.assertEqual(second.get_next().model_name, "second")
            second.apply_http_error(second.get_next(), APIHTTPError(503, 123))
            third = APIKeyManager.from_config(cfg)
            self.assertEqual(third._active_configs, [])
            self.assertGreater(third._cooldown_remaining(), 120)
            self.assertEqual(third.get_stats()["total_tokens"], 5)

    def test_job_configuration_is_copied_but_budget_remains_shared(self):
        from src.pipeline import TranslationPipeline
        from src.translator import create_translator
        cfg = config.Config(api_keys=[config.APIKeyEntry("fixture", ["first", "second"])],
                            glossary=config.GlossaryConfig(enabled=False),
                            rate_limit=config.RateLimitConfig(120, 0))
        cfg.output.checkpoint_dir = str(self.root / "cp")
        cfg.output.epub_dir = str(self.root / "books")
        with patch("src.config.get_platform_paths", return_value=(self.root,) * 5), \
                patch("src.rate_limiter._rate_limiter", None):
            pipeline = TranslationPipeline(cfg)
            old = create_translator(cfg)
            cfg.api_keys[0].models[:] = ["replacement"]
            cfg.api_keys[0].key = "new-fixture"
            newer = create_translator(cfg)
            self.assertEqual(pipeline.config.api_keys[0].key, "fixture")
            self.assertEqual(old.api_manager.keys[0].models, ["first", "second"])
            self.assertEqual(newer.api_manager.get_next().key, "new-fixture")
            self.assertEqual(old.api_manager.get_next().key, "fixture")
            old.api_manager.mark_rate_limited(old.api_manager.get_next(), cooldown=60)
            resumed = APIKeyManager.from_config(pipeline.config)
            self.assertEqual(resumed.get_next().model_name, "second")

    def test_config_budget_fields_validate_without_echoing_values(self):
        with patch("src.config.get_platform_paths", return_value=(self.root,) * 5), patch.dict(
                os.environ, {"GEMINI_API_KEYS": "", "GEMINI_API_MODELS": ""}), patch("src.config._load_env_file"):
            target = self.root / "config.json"
            for limits in ({"daily_limit": 0}, {"daily_limit": True}, {"model_daily_limits": []},
                           {"model_daily_limits": {"sensitive-model": -1}}):
                target.write_text(json.dumps({"api_keys": [{"key": "sensitive-key", **limits}]}))
                with self.assertRaises(ConfigValidationError) as caught:
                    config.ConfigManager(str(target)).load()
                self.assertNotIn("sensitive", str(caught.exception))
            target.write_text(json.dumps({"api_keys": [{"key": "fixture", "models": ["first"],
                                                       "daily_limit": "7", "model_daily_limits": {"first": "2"}}]}))
            loaded = config.ConfigManager(str(target)).load()
            self.assertEqual(loaded.api_keys[0].daily_limit, 7)
            self.assertEqual(loaded.api_keys[0].model_daily_limits, {"first": 2})

    def test_secure_android_keys_use_separate_nonsecret_budget_configuration(self):
        target = self.root / "config.json"
        target.write_text(json.dumps({"models": ["first", "second"], "api_budgets": {
            "daily_limit": "11", "model_daily_limits": {"first": "2"},
            "key_daily_limits": {"2": "7"}}}))
        with patch("src.config.get_platform_paths", return_value=(self.root,) * 5), \
                patch("src.config.platform", "android"), patch.dict(os.environ, {}, clear=False), \
                patch("src.config.load_android_secret", return_value="fixture-one,fixture-two"):
            cfg = config.ConfigManager(str(target)).load()
        self.assertEqual([entry.daily_limit for entry in cfg.api_keys], [11, 7])
        self.assertEqual([entry.model_daily_limits for entry in cfg.api_keys], [{"first": 2}, {"first": 2}])
        self.assertNotIn("fixture", target.read_text())

    def test_invalid_separate_budget_configuration_is_not_silently_ignored(self):
        from src.config_schema import normalize_config
        for value in ([], {"daily_limit": False}, {"model_daily_limits": None},
                      {"key_daily_limits": {"sensitive-slot": 1}},
                      {"key_daily_limits": {"0": 1}}, {"key_daily_limits": {"1": 1, "01": 2}}):
            with self.subTest(value=value), self.assertRaises(ConfigValidationError) as error:
                normalize_config({"api_budgets": value})
            self.assertNotIn("sensitive", str(error.exception))

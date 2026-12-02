"""UI tests for Glossary & Character Voice Sync card, startup auto-trigger, and manual scan."""
import importlib.util
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch


def _make_status(
    *,
    countdown_text="5 gün 12 saat kaldı",
    is_due=False,
    wct_cursor=None,
    syosetu_cursor=None,
    last_summary="+3 terim · 131 karakter",
    last_sync_at=1700000000.0,
    next_sync_at=1700604800.0,
    seconds_remaining=475200.0,
):
    return SimpleNamespace(
        last_sync_at=last_sync_at,
        next_sync_at=next_sync_at,
        seconds_remaining=seconds_remaining,
        is_due=is_due,
        countdown_text=countdown_text,
        wct_cursor=wct_cursor,
        syosetu_cursor=syosetu_cursor,
        last_summary=last_summary,
    )


def _make_result(
    *,
    ran=True,
    baseline_initialized=False,
    added_terms=0,
    resolved_conflicts=0,
    updated_voices=0,
    scanned_wct_chapters=0,
    scanned_syosetu_chapters=0,
    skipped_ai_reason="",
    error="",
    summary_text="Sözlük taraması tamamlandı.",
    status=None,
):
    return SimpleNamespace(
        ran=ran,
        baseline_initialized=baseline_initialized,
        added_terms=added_terms,
        resolved_conflicts=resolved_conflicts,
        updated_voices=updated_voices,
        scanned_wct_chapters=scanned_wct_chapters,
        scanned_syosetu_chapters=scanned_syosetu_chapters,
        skipped_ai_reason=skipped_ai_reason,
        error=error,
        summary_text=summary_text,
        status=status or _make_status(),
    )


@unittest.skipUnless(importlib.util.find_spec("kivy"), "Kivy runtime required")
class UIGlossarySyncTests(unittest.TestCase):
    def settle(self, ticks=10):
        from kivy.clock import Clock
        from kivy.lang import Builder
        for _ in range(ticks):
            Clock.tick()
            Builder.sync()

    def _wait_for(self, predicate, timeout=3.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.settle(ticks=4)
            if predicate():
                return True
            time.sleep(0.02)
        self.settle(ticks=6)
        return predicate()

    def test_glossary_view_renders_sync_card_and_tools_action(self):
        from tools.benchmark_ui import synthetic_layout

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            layout.switch_tab("models")
            self.settle()

            screen = layout.models_screen
            self.assertIsNotNone(getattr(screen, "gl_sync_card", None))
            self.assertIsNotNone(getattr(screen, "gl_sync_countdown_lbl", None))
            self.assertIsNotNone(getattr(screen, "gl_sync_detail_lbl", None))
            self.assertIsNotNone(getattr(screen, "btn_sync_glossary_now", None))
            self.assertIs(screen.gl_sync_card.parent, screen._glossary_root)
            self.assertEqual(screen.btn_sync_glossary_now.text, "Şimdi Tara")
            self.assertIn("Oto tarama:", screen.gl_sync_countdown_lbl.text)

            # Tools sheet includes manual sync trigger
            screen.show_tools()
            self.settle()
            self.assertIsNotNone(screen._popup)
            popup_texts = [
                getattr(w, "text", "")
                for w in screen._popup.walk()
                if isinstance(getattr(w, "text", None), str)
            ]
            self.assertIn("Sözlük ve Karakterleri Şimdi Tara", popup_texts)
            screen.dismiss_actions()

    def test_startup_skips_background_sync_when_not_due_and_shows_cached_countdown(self):
        from tools.benchmark_ui import synthetic_layout

        status = _make_status(
            countdown_text="6 gün 3 saat kaldı",
            is_due=False,
            wct_cursor={"arc": 10, "chapter": "52"},
            syosetu_cursor={"arc": 10, "chapter": "55"},
            last_summary="+3 terim · 131 karakter",
        )
        fake_mgr = MagicMock()
        fake_mgr.get_status.return_value = status
        fake_mgr.should_sync.return_value = False

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            with patch.object(layout.services, "get_glossary_sync_manager", return_value=fake_mgr):
                with patch.object(layout._ui_jobs, "start", wraps=layout._ui_jobs.start) as start_spy:
                    layout._maybe_sync_glossary_on_startup()
                    self.settle()

            fake_mgr.should_sync.assert_called_once()
            fake_mgr.sync_now.assert_not_called()
            start_spy.assert_not_called()
            self.assertFalse(layout._glossary_syncing)
            self.assertEqual(layout.gl_sync_countdown_lbl.text, "Oto tarama: 6 gün 3 saat kaldı")
            self.assertIn("+3 terim · 131 karakter", layout.gl_sync_detail_lbl.text)
            self.assertIn("WCT Arc 10/52", layout.gl_sync_detail_lbl.text)
            self.assertIn("Syo Arc 10/55", layout.gl_sync_detail_lbl.text)

    def test_startup_triggers_background_sync_when_due(self):
        from tools.benchmark_ui import synthetic_layout

        due_status = _make_status(
            countdown_text="Tarama zamanı geldi",
            is_due=True,
            last_summary="",
        )
        done_status = _make_status(
            countdown_text="7 gün kaldı",
            is_due=False,
            wct_cursor={"arc": 10, "chapter": "53"},
            syosetu_cursor={"arc": 10, "chapter": "56"},
            last_summary="+2 terim · 132 karakter",
        )
        finished = threading.Event()

        def _fake_sync_now(*, force=False, progress_cb=None, cancel_event=None):
            if progress_cb is not None:
                progress_cb("WCT MoS taranıyor…")
            finished.set()
            return _make_result(
                ran=True,
                added_terms=2,
                updated_voices=1,
                summary_text="+2 yeni terim eklendi.",
                status=done_status,
            )

        fake_mgr = MagicMock()
        fake_mgr.get_status.return_value = due_status
        fake_mgr.should_sync.return_value = True
        fake_mgr.sync_now.side_effect = _fake_sync_now

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            with patch.object(layout.services, "get_glossary_sync_manager", return_value=fake_mgr):
                layout._maybe_sync_glossary_on_startup()
                self.assertTrue(finished.wait(timeout=3.0))
                self.assertTrue(
                    self._wait_for(lambda: not layout._glossary_syncing and "7 gün kaldı" in layout.gl_sync_countdown_lbl.text)
                )

            fake_mgr.sync_now.assert_called_once()
            _, kwargs = fake_mgr.sync_now.call_args
            self.assertFalse(kwargs["force"])
            self.assertIs(kwargs["cancel_event"], layout._glossary_sync_cancel)
            self.assertEqual(layout.gl_sync_countdown_lbl.text, "Oto tarama: 7 gün kaldı")
            self.assertIn("WCT Arc 10/53", layout.gl_sync_detail_lbl.text)
            self.assertFalse(layout.btn_sync_glossary_now.disabled)
            self.assertEqual(layout.btn_sync_glossary_now.text, "Şimdi Tara")

    def test_clicking_sync_now_runs_forced_scan_and_refreshes_glossary(self):
        import main
        from tools.benchmark_ui import synthetic_layout

        done_status = _make_status(
            countdown_text="7 gün kaldı",
            is_due=False,
            wct_cursor={"arc": 10, "chapter": "54"},
            syosetu_cursor={"arc": 10, "chapter": "57"},
            last_summary="+4 terim · 135 karakter",
        )
        finished = threading.Event()

        def _fake_sync_now(*, force=False, progress_cb=None, cancel_event=None):
            if progress_cb is not None:
                progress_cb("Yeni bölümler taranıyor…")
            finished.set()
            return _make_result(
                ran=True,
                added_terms=4,
                resolved_conflicts=1,
                updated_voices=3,
                summary_text="+4 terim, 1 çakışma çözüldü.",
                status=done_status,
            )

        fake_mgr = MagicMock()
        fake_mgr.get_status.return_value = _make_status(countdown_text="3 gün kaldı", is_due=False)
        fake_mgr.should_sync.return_value = False
        fake_mgr.sync_now.side_effect = _fake_sync_now

        with tempfile.TemporaryDirectory() as directory, synthetic_layout(Path(directory)) as layout:
            with patch.object(layout.services, "get_glossary_sync_manager", return_value=fake_mgr):
                layout.switch_tab("models")
                self.settle()
                self.assertEqual(layout.gl_sync_countdown_lbl.text, "Oto tarama: 3 gün kaldı")

                with patch.object(layout, "refresh_glossary_list", wraps=layout.refresh_glossary_list) as refresh_spy:
                    layout.btn_sync_glossary_now.dispatch("on_release")
                    self.assertTrue(finished.wait(timeout=3.0))
                    self.assertTrue(
                        self._wait_for(
                            lambda: not layout._glossary_syncing and "7 gün kaldı" in layout.gl_sync_countdown_lbl.text
                        )
                    )
                    self.assertGreaterEqual(refresh_spy.call_count, 1)

            fake_mgr.sync_now.assert_called_once()
            _, kwargs = fake_mgr.sync_now.call_args
            self.assertTrue(kwargs["force"])
            self.assertFalse(layout.btn_sync_glossary_now.disabled)
            self.assertEqual(layout.btn_sync_glossary_now.text, "Şimdi Tara")
            self.assertIn("+4 terim · 135 karakter", layout.gl_sync_detail_lbl.text)

            # Verify on_stop signals cancellation event cleanly
            app = main.EMTTranslatorApp(services=layout.services)
            app.root = layout
            self.assertFalse(layout._glossary_sync_cancel.is_set())
            app.on_stop()
            self.assertTrue(layout._glossary_sync_cancel.is_set())

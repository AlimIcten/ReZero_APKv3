import threading
import unittest

from src.cancellation import CancellationSignal, combine_cancellation


class CancellationSignalTests(unittest.TestCase):
    def test_child_cancel_does_not_cancel_its_parent_or_sibling(self):
        parent = threading.Event()
        first, second = CancellationSignal(parent), CancellationSignal(parent)
        first.set()
        self.assertTrue(first.is_set())
        self.assertFalse(parent.is_set()); self.assertFalse(second.is_set())
        first.clear(); self.assertFalse(first.is_set())
        parent.set()
        self.assertTrue(first.is_set()); self.assertTrue(second.is_set())
        first.clear(); self.assertTrue(first.is_set())

    def test_existing_combination_is_reused_and_legacy_event_is_unchanged(self):
        parent, job = threading.Event(), threading.Event()
        token = combine_cancellation(parent, job)
        self.assertIs(combine_cancellation(parent, token), token)
        self.assertIs(combine_cancellation(None, job), job)
        job.set(); self.assertTrue(token.is_set())
        self.assertFalse(parent.is_set())

    def test_wait_observes_parent_signal_and_zero_timeout(self):
        parent = threading.Event()
        token = CancellationSignal(parent)
        self.assertFalse(token.wait(0))
        timer = threading.Timer(.05, parent.set); timer.start()
        try: self.assertTrue(token.wait(1))
        finally: timer.join(1)

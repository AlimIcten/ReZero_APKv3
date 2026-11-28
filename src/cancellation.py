"""Combine job cancellation with its owning session without mutating either."""
import threading
import time


class CancellationSignal:
    def __init__(self, *parents):
        self._parents = tuple(parent for parent in parents if parent is not None)
        self._local = threading.Event()

    def includes(self, signal):
        return any(parent is signal or isinstance(parent, CancellationSignal) and parent.includes(signal)
                   for parent in self._parents)

    def is_set(self):
        return self._local.is_set() or any(parent.is_set() for parent in self._parents)

    def set(self):
        self._local.set()

    def clear(self):
        self._local.clear()

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + max(0, timeout)
        while not self.is_set():
            remaining = .05 if deadline is None else min(.05, deadline - time.monotonic())
            if remaining <= 0:
                return False
            self._local.wait(remaining)
        return True


def combine_cancellation(parent, job=None):
    if parent is None:
        return job
    if isinstance(job, CancellationSignal) and job.includes(parent):
        return job
    return CancellationSignal(parent, job)

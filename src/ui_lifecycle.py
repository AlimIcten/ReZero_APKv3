"""UI-owned workers and delayed callbacks, independent of Kivy/Java."""
import threading
import time


class UIWorkController:
    def __init__(self, schedule, thread_factory=threading.Thread):
        self._schedule = schedule
        self._thread_factory = thread_factory
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._closed = False
        self._workers = set()
        self._callbacks = {}
        self._latest = {}
        self._in_flight_threads = {}
        self.cancel_event = threading.Event()

    def schedule(self, callback, delay=0, *, cancel_event=None):
        token = object()

        def guarded(dt):
            tid = threading.get_ident()
            with self._lock:
                if token not in self._callbacks:
                    return
                self._callbacks.pop(token)
                if self._closed or (cancel_event and cancel_event.is_set()):
                    return
                self._in_flight_threads[tid] = self._in_flight_threads.get(tid, 0) + 1
            try:
                callback(dt)
            finally:
                with self._lock:
                    remaining = self._in_flight_threads.get(tid, 1) - 1
                    if remaining <= 0:
                        self._in_flight_threads.pop(tid, None)
                    else:
                        self._in_flight_threads[tid] = remaining
                    self._cond.notify_all()

        with self._lock:
            if self._closed:
                return None
            self._callbacks[token] = (callback, None)
            try:
                event = self._schedule(guarded, delay)
            except BaseException:
                self._callbacks.pop(token, None)
                raise
            if token in self._callbacks:
                self._callbacks[token] = (callback, event)
            return event

    def unschedule(self, callback):
        with self._lock:
            tokens = [t for t, (cb, _) in self._callbacks.items() if cb == callback]
            for token in tokens:
                _, event = self._callbacks.pop(token)
                if event is not None:
                    event.cancel()

    def schedule_latest(self, key, callback, delay=0, *, cancel_event=None):
        """Keep only the newest pending presentation update, in event order."""
        with self._lock:
            if self._closed:
                return None
            previous = self._latest.pop(key, None)
            if previous is not None:
                self.unschedule(previous)

            def latest(dt):
                with self._lock:
                    if self._latest.get(key) is latest:
                        self._latest.pop(key, None)
                if not (cancel_event and cancel_event.is_set()):
                    callback(dt)

            self._latest[key] = latest
            try:
                return self.schedule(latest, delay)
            except BaseException:
                self._latest.pop(key, None)
                raise

    def start(self, target, args=()):
        def run():
            try:
                if not self.cancel_event.is_set():
                    target(*args)
            finally:
                with self._lock:
                    self._workers.discard(worker)
        with self._lock:
            if self._closed:
                return None
            worker = self._thread_factory(target=run, daemon=True)
            self._workers.add(worker)
            try:
                worker.start()
            except BaseException:
                self._workers.discard(worker)
                raise
            return worker

    def close(self, timeout=2.0):
        current_tid = threading.get_ident()
        deadline = time.monotonic() + timeout
        with self._lock:
            self._closed = True
            self.cancel_event.set()
            for _, event in self._callbacks.values():
                if event is not None:
                    event.cancel()
            self._callbacks.clear()
            self._latest.clear()
            workers = tuple(self._workers)
            while any(tid != current_tid for tid in self._in_flight_threads):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(timeout=remaining)
        for worker in workers:
            if worker is not threading.current_thread():
                worker.join(timeout=max(0, deadline - time.monotonic()))

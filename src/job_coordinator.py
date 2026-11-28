"""Own long-running jobs across processes without holding repository write locks."""
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from functools import wraps
import hashlib
import inspect
from pathlib import Path
import time

from .exceptions import JobBusyError, TranslationCancelledError

try:
    import fcntl
except ImportError:
    fcntl = None

_owned_jobs = ContextVar("emt_owned_jobs", default=None)


class JobCoordinator:
    def __init__(self, directory, timeout=5.0):
        self.directory = Path(directory) / ".jobs"
        self.timeout = timeout

    @asynccontextmanager
    async def claim(self, resource, cancel_event=None):
        if fcntl is None:
            raise JobBusyError("İş sahipliği kilidi bu platformda kullanılamıyor.")
        if cancel_event and cancel_event.is_set():
            raise TranslationCancelledError()
        self.directory.mkdir(parents=True, exist_ok=True)
        name = hashlib.sha256(resource.encode("utf-8")).hexdigest() + ".lock"
        # Never unlink a live lock inode. Closing/death releases ownership.
        with (self.directory / name).open("a+b") as stream:
            deadline = time.monotonic() + self.timeout
            while True:
                if cancel_event and cancel_event.is_set():
                    raise TranslationCancelledError()
                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise JobBusyError("Aynı veri için başka bir iş çalışıyor; bitince yeniden deneyin.") from None
                    await asyncio.sleep(min(0.05, max(0, deadline - time.monotonic())))
            try:
                if cancel_event and cancel_event.is_set():
                    raise TranslationCancelledError()
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def owned_job(resource, directory):
    """Guard public worker entry points, including direct non-UI callers."""
    def decorate(function):
        signature = inspect.signature(function)
        @wraps(function)
        async def run(owner, *args, **kwargs):
            bound = signature.bind(owner, *args, **kwargs)
            cancel = bound.arguments.get("cancel_event", getattr(owner, "cancel_event", None))
            services = getattr(owner, "services", None)
            if services is not None:
                cancel = services.cancellation(cancel)
            coordinator = JobCoordinator(directory(owner))
            identity = (str(coordinator.directory.resolve()), resource)
            inherited = _owned_jobs.get() or {}
            task = asyncio.current_task()
            # Fallback may re-enter the public pipeline in the same task.
            # Child tasks inherit contextvars but do not inherit ownership.
            if task is not None and inherited.get(identity) is task:
                if cancel and cancel.is_set():
                    raise TranslationCancelledError()
                return await function(owner, *args, **kwargs)
            async with coordinator.claim(resource, cancel):
                token = _owned_jobs.set({**inherited, identity: task})
                try:
                    return await function(owner, *args, **kwargs)
                finally:
                    _owned_jobs.reset(token)
        return run
    return decorate

"""Persistent, process-safe local API budgets. No keys or request text on disk."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import time
import uuid

from .config import _atomic_write_json, _settings_write_lock
from .settings_coordinator import configuration_guard
from .exceptions import APIBudgetError, ConfigValidationError


@contextmanager
def _budget_errors():
    try:
        yield
    except APIBudgetError:
        raise
    except (OSError, ConfigValidationError, ValueError, TypeError, KeyError, UnicodeError, AttributeError):
        raise APIBudgetError("API bütçe kaydı doğrulanamadı veya kaydedilemedi; yeni istekler durduruldu.") from None


class APIBudget:
    def __init__(self, directory, rpm=12, min_delay=2.0, *, clock=None):
        self.path = Path(directory) / ".api-budget.json"
        self.initial_policy = {"rpm": rpm, "delay": min_delay}
        self.clock = clock or time.time

    @staticmethod
    def identifiers(key, model):
        key_id = hashlib.sha256(key.encode("utf-8")).hexdigest()
        pair_id = hashlib.sha256((key_id + "\0" + model).encode("utf-8")).hexdigest()
        return key_id, pair_id

    @staticmethod
    def _number(value):
        return type(value) in (int, float) and math.isfinite(value) and value >= 0

    @classmethod
    def _validate(cls, data):
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ValueError("invalid budget version")
        policy = data["policy"]
        if type(policy["rpm"]) is not int or not 1 <= policy["rpm"] <= 120 or not cls._number(policy["delay"]):
            raise ValueError("invalid policy")
        if not isinstance(data["window"], list) or not all(cls._number(n) for n in data["window"]):
            raise ValueError("invalid window")
        if data["last"] is not None and not cls._number(data["last"]):
            raise ValueError("invalid last request")
        for kind in ("keys", "pairs"):
            if not isinstance(data[kind], dict):
                raise ValueError("invalid accounts")
            for identity, entry in data[kind].items():
                if len(identity) != 64 or any(c not in "0123456789abcdef" for c in identity):
                    raise ValueError("invalid identity")
                if not isinstance(entry["day"], str) or type(entry["disabled"]) is not bool:
                    raise ValueError("invalid account")
                if not cls._number(entry["until"]):
                    raise ValueError("invalid cooldown")
                for field in ("daily", "requests", "tokens", "unknown", "failed"):
                    if type(entry[field]) is not int or entry[field] < 0:
                        raise ValueError("invalid counter")
        if not isinstance(data["pending"], dict):
            raise ValueError("invalid pending requests")
        for attempt in data["pending"].values():
            if (attempt["key"] not in data["keys"] or attempt["pair"] not in data["pairs"]
                    or not cls._number(attempt["at"])):
                raise ValueError("invalid pending request")
        return data

    @contextmanager
    def _transaction(self, *, write=True, cancel_event=None):
        with _budget_errors(), configuration_guard(self.path.parent, cancel_event), _settings_write_lock(self.path, cancel_event):
            try:
                existed = self.path.exists()
                if existed:
                    data = self._validate(json.loads(self.path.read_text(encoding="utf-8")))
                else:
                    data = {"version": 1, "policy": dict(self.initial_policy), "window": [],
                            "last": None, "keys": {}, "pairs": {}, "pending": {}}
                    self._validate(data)
            except (ValueError, TypeError, KeyError, UnicodeError, AttributeError):
                raise APIBudgetError("API bütçe kaydı bozuk; dosya korunarak işlem durduruldu.") from None
            original = deepcopy(data) if write else None
            yield data
            if write and (not existed or data != original):
                _atomic_write_json(self.path, self._validate(data))

    def configure(self, rpm, min_delay):
        with self._transaction() as data:
            data["policy"] = {"rpm": rpm, "delay": min_delay}

    def _account(self, table, identity, now):
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        entry = table.setdefault(identity, {"day": day, "daily": 0, "requests": 0,
                                           "tokens": 0, "unknown": 0, "failed": 0,
                                           "disabled": False, "until": 0.0})
        if entry["day"] < day:
            entry["day"], entry["daily"] = day, 0
        return entry

    def _availability(self, data, key, model, key_limit, pair_limit, now):
        key_id, pair_id = self.identifiers(key, model)
        accounts = (self._account(data["keys"], key_id, now),
                    self._account(data["pairs"], pair_id, now))
        if any(e["disabled"] or e["daily"] >= limit for e, limit in zip(accounts, (key_limit, pair_limit))):
            return False, 0.0
        wait = max(0.0, *(e["until"] - now for e in accounts))
        return wait == 0, wait

    def availability(self, candidates):
        """Read a consistent snapshot for an ordered set of key/model pairs."""
        with self._transaction(write=False) as data:
            now = self.clock()
            return [self._availability(data, *candidate, now) for candidate in candidates]

    def reserve(self, key, model, key_limit=2000, pair_limit=2000, cancel_event=None):
        """Return (attempt_id, wait, unavailable); reserve immediately before POST."""
        with self._transaction(cancel_event=cancel_event) as data:
            now = self.clock()
            available, wait = self._availability(data, key, model, key_limit, pair_limit, now)
            if not available:
                return None, wait, wait == 0
            # A backward wall-clock adjustment is conservative: old grants stay
            # in the window and no extra budget is made available.
            data["window"] = sorted(t for t in data["window"] if now - t < 60)
            policy = data["policy"]
            if len(data["window"]) >= policy["rpm"]:
                wait = max(wait, 60 - (now - data["window"][-policy["rpm"]]))
            if data["last"] is not None:
                wait = max(wait, policy["delay"] - (now - data["last"]))
            if wait > 0:
                return None, min(wait, 300.0), False
            key_id, pair_id = self.identifiers(key, model)
            for table, identity in ((data["keys"], key_id), (data["pairs"], pair_id)):
                entry = self._account(table, identity, now)
                entry["daily"] += 1
                entry["requests"] += 1
                entry["unknown"] += 1
            data["last"] = now
            data["window"].append(now)
            # Old abandoned attempts retain their unknown counters; they no
            # longer need individual completion handles after seven days.
            data["pending"] = {k: v for k, v in data["pending"].items() if now - v["at"] < 7 * 86400}
            attempt = uuid.uuid4().hex
            data["pending"][attempt] = {"key": key_id, "pair": pair_id, "at": now}
            return attempt, 0.0, False

    def finish(self, attempt_id, tokens=None, *, failed=False):
        """Idempotent accounting. A crash leaves a counted, unknown attempt."""
        if tokens is not None and (type(tokens) is not int or tokens < 0):
            raise ValueError("invalid token count")
        with self._transaction() as data:
            attempt = data["pending"].pop(attempt_id, None)
            if attempt is None:
                return
            for table, identity in ((data["keys"], attempt["key"]), (data["pairs"], attempt["pair"])):
                entry = table[identity]
                if tokens is not None:
                    entry["tokens"] += tokens
                    entry["unknown"] -= 1
                if failed:
                    entry["failed"] += 1

    def block(self, key, model, *, seconds=0, disabled=False, whole_key=False):
        key_id, pair_id = self.identifiers(key, model)
        with self._transaction() as data:
            now = self.clock()
            entry = self._account(data["keys"] if whole_key else data["pairs"],
                                  key_id if whole_key else pair_id, now)
            entry["until"] = max(entry["until"], now + max(0, seconds))
            entry["disabled"] = entry["disabled"] or disabled

    def reenable(self, candidates):
        """Explicitly reopen configured keys/pairs; keep all usage and cooldowns.

        Unlisted pairs stay disabled even when their shared key is reopened.
        Existing managers retain their in-memory error state until the next job.
        """
        identities = [self.identifiers(key, model) for key, model in candidates]
        changed = 0
        with self._transaction() as data:
            for table, selected in ((data["keys"], {k for k, _ in identities}),
                                    (data["pairs"], {p for _, p in identities})):
                for identity in selected:
                    entry = table.get(identity)
                    if entry is not None and entry["disabled"]:
                        entry["disabled"] = False
                        changed += 1
        return changed

    def stats(self, keys):
        with self._transaction(write=False) as data:
            identities = {self.identifiers(key, "")[0] for key in keys}
            entries = [data["keys"][identity] for identity in identities if identity in data["keys"]]
            return {field: sum(e[field] for e in entries)
                    for field in ("requests", "tokens", "unknown", "failed")}

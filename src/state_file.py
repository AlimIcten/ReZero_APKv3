"""Small versioned records: process-safe read/modify/atomic durable replacement."""
import json
import os
from pathlib import Path
import tempfile

from .config import _settings_write_lock


class StateFile:
    def __init__(self, path, default, validate):
        self.path = Path(path)
        self.default, self.validate = default, validate

    def _read(self):
        data = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else self.default()
        self.validate(data)  # Corrupt or future schemas never become empty history.
        return data

    def read(self):
        with _settings_write_lock(self.path):
            return self._read()

    def update(self, mutate, cancel_event=None):
        with _settings_write_lock(self.path, cancel_event):
            data = self._read()
            result = mutate(data)
            self.validate(data)
            fd, name = tempfile.mkstemp(prefix='.' + self.path.name, suffix='.tmp', dir=self.path.parent)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                    json.dump(data, stream, ensure_ascii=False, allow_nan=False)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(name, self.path)
                directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                Path(name).unlink(missing_ok=True)
            return result

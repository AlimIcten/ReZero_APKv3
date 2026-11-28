"""Process-safe read/unread tracking for completed chapters without modifying checkpoint schema."""

from pathlib import Path
from typing import Dict, Set

from .state_file import StateFile

READ_STATUS_SCHEMA = 1


def _default_state() -> dict:
    return {"schema_version": READ_STATUS_SCHEMA, "read_ids": []}


def _validate_state(data: dict) -> None:
    if not isinstance(data, dict):
        raise ValueError("Okundu kaydı sözlük olmalıdır.")
    if data.get("schema_version") != READ_STATUS_SCHEMA:
        raise ValueError("Desteklenmeyen okundu kaydı şema sürümü.")
    read_ids = data.get("read_ids")
    if not isinstance(read_ids, list) or not all(isinstance(x, str) for x in read_ids):
        raise ValueError("Okundu listesi geçersiz.")


class ReadStatusStore:
    """Stores chapter read markers in a standalone atomic StateFile."""

    def __init__(self, directory: Path):
        self.path = Path(directory) / "read_status.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._state = StateFile(self.path, _default_state, _validate_state)

    def get_read_ids(self) -> Set[str]:
        try:
            data = self._state.read()
            return set(data.get("read_ids", []))
        except Exception:
            return set()

    def is_read(self, chapter_id: str) -> bool:
        return str(chapter_id or "") in self.get_read_ids()

    def set_read(self, chapter_id: str, value: bool) -> bool:
        key = str(chapter_id or "").strip()
        if not key:
            return False

        def mutate(data: Dict):
            current = list(data.get("read_ids", []))
            if value:
                if key not in current:
                    current.append(key)
            else:
                current = [item for item in current if item != key]
            data["read_ids"] = current
            return value

        return bool(self._state.update(mutate))

    def toggle_read(self, chapter_id: str) -> bool:
        key = str(chapter_id or "").strip()
        if not key:
            return False

        def mutate(data: Dict):
            current = list(data.get("read_ids", []))
            if key in current:
                data["read_ids"] = [item for item in current if item != key]
                return False
            current.append(key)
            data["read_ids"] = current
            return True

        return bool(self._state.update(mutate))

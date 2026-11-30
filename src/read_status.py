"""Process-safe read/unread and reading-position tracking for chapters without modifying checkpoint schema."""

import time
from pathlib import Path
from typing import Dict, Optional, Set

from .state_file import StateFile

READ_STATUS_SCHEMA = 1
_MAX_SAVED_POSITIONS = 500


def _default_state() -> dict:
    return {"schema_version": READ_STATUS_SCHEMA, "read_ids": [], "positions": {}}


def _validate_state(data: dict) -> None:
    if not isinstance(data, dict):
        raise ValueError("Okundu kaydı sözlük olmalıdır.")
    if data.get("schema_version") != READ_STATUS_SCHEMA:
        raise ValueError("Desteklenmeyen okundu kaydı şema sürümü.")
    read_ids = data.get("read_ids")
    if not isinstance(read_ids, list) or not all(isinstance(x, str) for x in read_ids):
        raise ValueError("Okundu listesi geçersiz.")
    positions = data.get("positions")
    if positions is not None and not isinstance(positions, dict):
        raise ValueError("Okuma konumu kaydı geçersiz.")


class ReadStatusStore:
    """Stores chapter read markers and last reading positions in a standalone atomic StateFile."""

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

    def get_position(self, chapter_id: str) -> Optional[Dict[str, object]]:
        """Return saved reading position ``{'block_index': int, 'progress': float, 'updated_at': int}``."""
        key = str(chapter_id or "").strip()
        if not key:
            return None
        try:
            data = self._state.read()
            positions = data.get("positions")
            if not isinstance(positions, dict):
                return None
            entry = positions.get(key)
            if not isinstance(entry, dict):
                return None
            block_idx = max(0, int(entry.get("block_index") or 0))
            progress = max(0.0, min(1.0, float(entry.get("progress") or 0.0)))
            updated_at = int(entry.get("updated_at") or 0)
            return {
                "block_index": block_idx,
                "progress": progress,
                "updated_at": updated_at,
            }
        except Exception:
            return None

    def set_position(self, chapter_id: str, *, block_index: int = 0, progress: float = 0.0) -> None:
        """Persist the user's current reading position for ``chapter_id``."""
        key = str(chapter_id or "").strip()
        if not key:
            return
        try:
            idx = max(0, int(block_index))
        except (TypeError, ValueError):
            idx = 0
        try:
            prog = max(0.0, min(1.0, float(progress)))
        except (TypeError, ValueError):
            prog = 0.0

        def mutate(data: Dict):
            positions = data.get("positions")
            if not isinstance(positions, dict):
                positions = {}
            if idx == 0 and prog <= 0.005:
                positions.pop(key, None)
            else:
                positions[key] = {
                    "block_index": idx,
                    "progress": round(prog, 4),
                    "updated_at": int(time.time()),
                }
                if len(positions) > _MAX_SAVED_POSITIONS:
                    ordered = sorted(
                        positions.items(),
                        key=lambda kv: int((kv[1] or {}).get("updated_at") or 0) if isinstance(kv[1], dict) else 0,
                        reverse=True,
                    )
                    positions = dict(ordered[:_MAX_SAVED_POSITIONS])
            data["positions"] = positions
            return True

        try:
            self._state.update(mutate)
        except Exception:
            pass

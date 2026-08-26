from __future__ import annotations

import hashlib
from pathlib import Path

from .models import SessionState
from .storage import FileLock, atomic_write_json, read_json


class SessionStore:
    def __init__(self, data_root: Path, workspace_root: Path, session_id: str):
        identity = f"{workspace_root.resolve()}\0{session_id}".encode("utf-8", errors="replace")
        key = hashlib.sha256(identity).hexdigest()
        self.path = data_root / "sessions" / f"{key}.json"
        self.lock_path = data_root / "sessions" / f"{key}.lock"

    def lock(self) -> FileLock:
        return FileLock(self.lock_path, timeout=15.0)

    def load(self) -> SessionState:
        value = read_json(self.path)
        if not isinstance(value, dict):
            return SessionState()
        return SessionState.from_dict(value)

    def save(self, state: SessionState) -> None:
        atomic_write_json(self.path, state.to_dict())

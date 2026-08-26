from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Optional


class LockTimeout(TimeoutError):
    pass


class FileLock:
    """Small cross-platform inter-process lock based on atomic directory creation."""

    def __init__(self, path: Path, timeout: float = 5.0, stale_after: float = 120.0):
        self.path = path
        self.timeout = timeout
        self.stale_after = stale_after
        self._held = False

    def __enter__(self) -> "FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self.path.mkdir()
                self._held = True
                return self
            except FileExistsError:
                self._remove_if_stale()
                if time.monotonic() >= deadline:
                    raise LockTimeout(f"timed out waiting for lock {self.path}")
                time.sleep(0.025)

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        if not self._held:
            return
        try:
            self.path.rmdir()
        except FileNotFoundError:
            pass
        self._held = False

    def _remove_if_stale(self) -> None:
        try:
            age = time.time() - self.path.stat().st_mtime
            if age > self.stale_after:
                self.path.rmdir()
        except (FileNotFoundError, OSError):
            pass


def atomic_write_text(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    temporary_path = Path(temporary_name)
    try:
        os.chmod(temporary_path, mode)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(temporary_path), str(path))
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass
        raise


def atomic_write_json(path: Path, value: Any) -> None:
    atomic_write_text(path, json.dumps(value, indent=2, sort_keys=True) + "\n")


def read_json(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None

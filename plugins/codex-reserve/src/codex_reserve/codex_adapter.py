from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from .config import ReserveConfig
from .models import UsageSnapshot
from .storage import FileLock, atomic_write_json, read_json
from .usage import snapshot_from_response


class UsageUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class UsageResult:
    snapshot: Optional[UsageSnapshot]
    diagnostic: Optional[str] = None
    cached: bool = False


class CodexAppServerUsageProvider:
    """Read structured account limits through Codex's app-server protocol."""

    def __init__(self, codex_binary: Optional[str] = None):
        self.codex_binary = codex_binary

    def fetch(self, config: ReserveConfig) -> UsageSnapshot:
        binary = self.codex_binary or shutil.which("codex")
        if not binary:
            raise UsageUnavailable("codex executable was not found on PATH")

        child_env = dict(os.environ)
        child_env["CODEX_RESERVE_INTERNAL"] = "1"
        try:
            process = subprocess.Popen(
                [binary, "app-server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                env=child_env,
            )
        except OSError as error:
            raise UsageUnavailable(f"could not start codex app-server: {error}") from error

        messages: "queue.Queue[object]" = queue.Queue()
        reader = threading.Thread(
            target=_read_messages,
            args=(process, messages),
            name="codex-reserve-app-server-reader",
            daemon=True,
        )
        reader.start()
        deadline = time.monotonic() + config.monitoring.fetch_timeout_seconds
        try:
            _send(
                process,
                {
                    "method": "initialize",
                    "id": 1,
                    "params": {
                        "clientInfo": {
                            "name": "codex-reserve",
                            "title": "Codex Reserve",
                            "version": "0.1.0",
                        },
                        "capabilities": {"experimentalApi": True},
                    },
                },
            )
            _await_response(messages, 1, deadline)
            _send(process, {"method": "initialized"})
            _send(process, {"method": "account/rateLimits/read", "id": 2})
            response = _await_response(messages, 2, deadline)
            if "error" in response:
                error = response.get("error") or {}
                message = error.get("message", "unknown app-server error")
                raise UsageUnavailable(f"account/rateLimits/read failed: {message}")
            result = response.get("result")
            if not isinstance(result, Mapping):
                raise UsageUnavailable("account/rateLimits/read returned no structured result")
            snapshot = snapshot_from_response(result, config.limits)
            if snapshot.effective_percent is None and not snapshot.emergency:
                raise UsageUnavailable("account/rateLimits/read returned no enabled usage windows")
            return snapshot
        finally:
            _stop_process(process)


class UsageMonitor:
    def __init__(self, provider: Optional[CodexAppServerUsageProvider] = None):
        self.provider = provider or CodexAppServerUsageProvider()

    def read(
        self,
        config: ReserveConfig,
        data_root: Path,
        *,
        force: bool = False,
        allow_stale: bool = False,
    ) -> UsageResult:
        cache_path = data_root / "usage-cache.json"
        lock_path = data_root / "usage-cache.lock"
        cache_key = _cache_key(config)
        try:
            with FileLock(lock_path, timeout=float(config.monitoring.fetch_timeout_seconds + 2)):
                cached = _read_cached(cache_path, cache_key)
                now = time.time()
                if (
                    not force
                    and cached is not None
                    and (
                        allow_stale
                        or now - cached.fetched_at <= config.monitoring.cache_seconds
                    )
                ):
                    return UsageResult(snapshot=cached, cached=True)
                try:
                    snapshot = self.provider.fetch(config)
                except Exception as error:
                    return UsageResult(snapshot=None, diagnostic=str(error))
                atomic_write_json(
                    cache_path,
                    {"config_key": cache_key, "snapshot": snapshot.to_dict()},
                )
                return UsageResult(snapshot=snapshot)
        except Exception as error:
            return UsageResult(snapshot=None, diagnostic=f"usage cache unavailable: {error}")


def _cache_key(config: ReserveConfig) -> str:
    return json.dumps(
        {
            "short_term": config.limits.short_term,
            "weekly": config.limits.weekly,
            "other": config.limits.other,
            "spend_control": config.limits.spend_control,
            "disabled_limit_ids": sorted(config.limits.disabled_limit_ids),
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _read_cached(path: Path, cache_key: str) -> Optional[UsageSnapshot]:
    value = read_json(path)
    if (
        not isinstance(value, dict)
        or value.get("config_key") != cache_key
        or not isinstance(value.get("snapshot"), dict)
    ):
        return None
    try:
        return UsageSnapshot.from_dict(value["snapshot"])
    except (KeyError, TypeError, ValueError):
        return None


def _send(process: subprocess.Popen[str], value: Dict[str, Any]) -> None:
    if process.stdin is None:
        raise UsageUnavailable("codex app-server stdin is unavailable")
    try:
        process.stdin.write(json.dumps(value, separators=(",", ":")) + "\n")
        process.stdin.flush()
    except (BrokenPipeError, OSError) as error:
        raise UsageUnavailable("codex app-server closed unexpectedly") from error


def _read_messages(process: subprocess.Popen[str], output: "queue.Queue[object]") -> None:
    if process.stdout is None:
        output.put(UsageUnavailable("codex app-server stdout is unavailable"))
        return
    try:
        for line in process.stdout:
            try:
                output.put(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError as error:
        output.put(error)
    finally:
        output.put(EOFError("codex app-server closed before responding"))


def _await_response(
    messages: "queue.Queue[object]",
    response_id: int,
    deadline: float,
) -> Dict[str, Any]:
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise UsageUnavailable("timed out reading Codex usage")
        try:
            value = messages.get(timeout=remaining)
        except queue.Empty as error:
            raise UsageUnavailable("timed out reading Codex usage") from error
        if isinstance(value, BaseException):
            raise UsageUnavailable(str(value)) from value
        if isinstance(value, dict) and value.get("id") == response_id:
            return value


def _stop_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=1)

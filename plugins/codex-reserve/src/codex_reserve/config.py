from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class LimitsConfig:
    short_term: bool = True
    weekly: bool = True
    other: bool = True
    spend_control: bool = True
    disabled_limit_ids: Tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckpointConfig:
    enabled: bool = True
    resume: bool = True


@dataclass(frozen=True)
class BehaviorConfig:
    block_new_subagents: bool = True
    block_expensive_tools: bool = True


@dataclass(frozen=True)
class MonitoringConfig:
    cache_seconds: int = 60
    fetch_timeout_seconds: int = 10


@dataclass(frozen=True)
class ReserveConfig:
    enabled: bool = True
    warning_percent: int = 80
    safe_stop_percent: int = 90
    debug: bool = False
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    checkpoint: CheckpointConfig = field(default_factory=CheckpointConfig)
    behavior: BehaviorConfig = field(default_factory=BehaviorConfig)
    monitoring: MonitoringConfig = field(default_factory=MonitoringConfig)
    sources: Tuple[Path, ...] = ()

    @property
    def reserve_percent(self) -> int:
        return 100 - self.safe_stop_percent


_SCHEMA: Dict[str, type] = {
    "reserve.enabled": bool,
    "reserve.warning_percent": int,
    "reserve.safe_stop_percent": int,
    "reserve.reserve_percent": int,
    "reserve.debug": bool,
    "reserve.limits.short_term": bool,
    "reserve.limits.weekly": bool,
    "reserve.limits.other": bool,
    "reserve.limits.spend_control": bool,
    "reserve.limits.disabled_limit_ids": list,
    "reserve.checkpoint.enabled": bool,
    "reserve.checkpoint.resume": bool,
    "reserve.behavior.block_new_subagents": bool,
    "reserve.behavior.block_expensive_tools": bool,
    "reserve.monitoring.cache_seconds": int,
    "reserve.monitoring.fetch_timeout_seconds": int,
}


def load_config(cwd: Path, environ: Optional[Mapping[str, str]] = None) -> ReserveConfig:
    env = dict(os.environ if environ is None else environ)
    workspace = find_workspace_root(cwd)
    codex_home = Path(env.get("CODEX_HOME", str(Path.home() / ".codex"))).expanduser()
    candidates = [
        codex_home / "reserve" / "config.toml",
        workspace / ".codex" / "reserve" / "config.toml",
    ]
    override = env.get("CODEX_RESERVE_CONFIG")
    if override:
        candidates.append(Path(override).expanduser())

    merged: Dict[str, Any] = {}
    explicit: Set[str] = set()
    sources: List[Path] = []
    for path in candidates:
        if not path.is_file():
            continue
        parsed = parse_reserve_toml(path.read_text(encoding="utf-8"), str(path))
        if (
            "reserve.reserve_percent" in parsed
            and "reserve.safe_stop_percent" not in parsed
        ):
            merged.pop("reserve.safe_stop_percent", None)
            explicit.discard("reserve.safe_stop_percent")
        elif (
            "reserve.safe_stop_percent" in parsed
            and "reserve.reserve_percent" not in parsed
        ):
            merged.pop("reserve.reserve_percent", None)
            explicit.discard("reserve.reserve_percent")
        merged.update(parsed)
        explicit.update(parsed)
        sources.append(path)

    if env.get("CODEX_RESERVE_DEBUG") == "1":
        merged["reserve.debug"] = True
        explicit.add("reserve.debug")

    return config_from_values(merged, explicit=explicit, sources=sources)


def config_from_values(
    values: Mapping[str, Any],
    *,
    explicit: Optional[Set[str]] = None,
    sources: Iterable[Path] = (),
) -> ReserveConfig:
    explicit = set(values) if explicit is None else set(explicit)
    unknown = sorted(set(values) - set(_SCHEMA))
    if unknown:
        raise ConfigError("unknown Codex Reserve setting(s): " + ", ".join(unknown))

    checked: Dict[str, Any] = {}
    for key, value in values.items():
        expected = _SCHEMA[key]
        if expected is int and (not isinstance(value, int) or isinstance(value, bool)):
            raise ConfigError(f"{key} must be an integer")
        if expected is bool and not isinstance(value, bool):
            raise ConfigError(f"{key} must be true or false")
        if expected is list:
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ConfigError(f"{key} must be an array of strings")
        checked[key] = value

    safe_stop = int(checked.get("reserve.safe_stop_percent", 90))
    if "reserve.reserve_percent" in explicit:
        reserve = int(checked["reserve.reserve_percent"])
        if reserve < 0 or reserve > 99:
            raise ConfigError("reserve.reserve_percent must be between 0 and 99")
        derived = 100 - reserve
        if "reserve.safe_stop_percent" in explicit and safe_stop != derived:
            raise ConfigError(
                "reserve.safe_stop_percent and reserve.reserve_percent disagree "
                f"({safe_stop} != 100 - {reserve})"
            )
        safe_stop = derived

    warning = int(checked.get("reserve.warning_percent", 80))
    if safe_stop < 1 or safe_stop > 100:
        raise ConfigError("reserve.safe_stop_percent must be between 1 and 100")
    if warning < 0 or warning > 99:
        raise ConfigError("reserve.warning_percent must be between 0 and 99")
    if warning >= safe_stop:
        raise ConfigError("reserve.warning_percent must be less than reserve.safe_stop_percent")

    cache_seconds = int(checked.get("reserve.monitoring.cache_seconds", 60))
    timeout = int(checked.get("reserve.monitoring.fetch_timeout_seconds", 10))
    if cache_seconds < 0 or cache_seconds > 3600:
        raise ConfigError("reserve.monitoring.cache_seconds must be between 0 and 3600")
    if timeout < 1 or timeout > 60:
        raise ConfigError("reserve.monitoring.fetch_timeout_seconds must be between 1 and 60")

    disabled = tuple(checked.get("reserve.limits.disabled_limit_ids", []))
    if any(not item.strip() for item in disabled):
        raise ConfigError("reserve.limits.disabled_limit_ids cannot contain blank values")

    return ReserveConfig(
        enabled=checked.get("reserve.enabled", True),
        warning_percent=warning,
        safe_stop_percent=safe_stop,
        debug=checked.get("reserve.debug", False),
        limits=LimitsConfig(
            short_term=checked.get("reserve.limits.short_term", True),
            weekly=checked.get("reserve.limits.weekly", True),
            other=checked.get("reserve.limits.other", True),
            spend_control=checked.get("reserve.limits.spend_control", True),
            disabled_limit_ids=disabled,
        ),
        checkpoint=CheckpointConfig(
            enabled=checked.get("reserve.checkpoint.enabled", True),
            resume=checked.get("reserve.checkpoint.resume", True),
        ),
        behavior=BehaviorConfig(
            block_new_subagents=checked.get("reserve.behavior.block_new_subagents", True),
            block_expensive_tools=checked.get("reserve.behavior.block_expensive_tools", True),
        ),
        monitoring=MonitoringConfig(cache_seconds=cache_seconds, fetch_timeout_seconds=timeout),
        sources=tuple(sources),
    )


def parse_reserve_toml(text: str, source: str = "<config>") -> Dict[str, Any]:
    """Parse the small, documented TOML subset used by Codex Reserve.

    Python 3.10 is still shipped in supported Codex environments, so v0.1 avoids
    requiring `tomli` just for booleans, integers, strings, and string arrays.
    """

    section = ""
    result: Dict[str, Any] = {}
    for line_number, raw_line in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", section):
                raise ConfigError(f"{source}:{line_number}: invalid section name")
            continue
        if "=" not in line:
            raise ConfigError(f"{source}:{line_number}: expected key = value")
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            raise ConfigError(f"{source}:{line_number}: invalid key")
        full_key = f"{section}.{key}" if section else key
        if full_key in result:
            raise ConfigError(f"{source}:{line_number}: duplicate setting {full_key}")
        result[full_key] = _parse_value(raw_value.strip(), source, line_number)
    return result


def find_workspace_root(cwd: Path) -> Path:
    cwd = cwd.resolve()
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(cwd),
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            return Path(completed.stdout.strip()).resolve()
    except (OSError, subprocess.SubprocessError):
        pass
    return cwd


def _strip_comment(line: str) -> str:
    quote: Optional[str] = None
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote == '"':
            escaped = True
            continue
        if char in {'"', "'"}:
            if quote == char:
                quote = None
            elif quote is None:
                quote = char
            continue
        if char == "#" and quote is None:
            return line[:index]
    return line


def _parse_value(raw: str, source: str, line_number: int) -> Any:
    if raw == "true":
        return True
    if raw == "false":
        return False
    if re.fullmatch(r"[+-]?\d+", raw):
        return int(raw)
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {'"', "'"}:
        return _unquote(raw)
    if raw.startswith("[") and raw.endswith("]"):
        body = raw[1:-1].strip()
        if not body:
            return []
        return [_unquote(item.strip()) for item in _split_array(body, source, line_number)]
    raise ConfigError(f"{source}:{line_number}: unsupported TOML value {raw!r}")


def _unquote(raw: str) -> str:
    if len(raw) < 2 or raw[0] != raw[-1] or raw[0] not in {'"', "'"}:
        raise ConfigError(f"expected a quoted string, got {raw!r}")
    if raw[0] == "'":
        return raw[1:-1]
    try:
        value = json.loads(raw)
        if not isinstance(value, str):
            raise ValueError("not a string")
        return value
    except (json.JSONDecodeError, ValueError) as error:
        raise ConfigError(f"invalid string escape in {raw!r}") from error


def _split_array(body: str, source: str, line_number: int) -> List[str]:
    items: List[str] = []
    start = 0
    quote: Optional[str] = None
    escaped = False
    for index, char in enumerate(body):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote == '"':
            escaped = True
            continue
        if char in {'"', "'"}:
            if quote == char:
                quote = None
            elif quote is None:
                quote = char
            continue
        if char == "," and quote is None:
            items.append(body[start:index])
            start = index + 1
    if quote is not None:
        raise ConfigError(f"{source}:{line_number}: unterminated array string")
    items.append(body[start:])
    if any(not item.strip() for item in items):
        raise ConfigError(f"{source}:{line_number}: invalid string array")
    return items

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class ReserveState(str, Enum):
    NORMAL = "NORMAL"
    WARNING = "WARNING"
    SAFE_SHUTDOWN = "SAFE_SHUTDOWN"
    CHECKPOINTING = "CHECKPOINTING"
    STOPPED = "STOPPED"
    ERROR = "ERROR"


@dataclass(frozen=True)
class UsageWindow:
    limit_id: str
    kind: str
    label: str
    used_percent: float
    window_minutes: Optional[int] = None
    resets_at: Optional[int] = None

    @property
    def remaining_percent(self) -> float:
        return max(0.0, 100.0 - self.used_percent)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "UsageWindow":
        return cls(
            limit_id=str(value["limit_id"]),
            kind=str(value["kind"]),
            label=str(value["label"]),
            used_percent=float(value["used_percent"]),
            window_minutes=_optional_int(value.get("window_minutes")),
            resets_at=_optional_int(value.get("resets_at")),
        )


@dataclass(frozen=True)
class UsageSnapshot:
    windows: List[UsageWindow]
    fetched_at: float
    source: str = "account/rateLimits/read"
    emergency: bool = False
    emergency_reason: Optional[str] = None

    @property
    def effective_percent(self) -> Optional[float]:
        if not self.windows:
            return None
        return max(window.used_percent for window in self.windows)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "windows": [window.to_dict() for window in self.windows],
            "fetched_at": self.fetched_at,
            "source": self.source,
            "emergency": self.emergency,
            "emergency_reason": self.emergency_reason,
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "UsageSnapshot":
        return cls(
            windows=[UsageWindow.from_dict(item) for item in value.get("windows", [])],
            fetched_at=float(value["fetched_at"]),
            source=str(value.get("source", "account/rateLimits/read")),
            emergency=bool(value.get("emergency", False)),
            emergency_reason=value.get("emergency_reason"),
        )


@dataclass
class SessionState:
    state: ReserveState = ReserveState.NORMAL
    warning_notified: bool = False
    safe_shutdown_notified: bool = False
    resume_notified: bool = False
    checkpoint_written: bool = False
    checkpoint_path: Optional[str] = None
    tests_observed: List[str] = field(default_factory=list)
    diagnostic: Optional[str] = None
    updated_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        value = asdict(self)
        value["state"] = self.state.value
        return value

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "SessionState":
        raw_state = value.get("state", ReserveState.NORMAL.value)
        try:
            state = ReserveState(raw_state)
        except ValueError:
            state = ReserveState.ERROR
        return cls(
            state=state,
            warning_notified=bool(value.get("warning_notified", False)),
            safe_shutdown_notified=bool(value.get("safe_shutdown_notified", False)),
            resume_notified=bool(value.get("resume_notified", False)),
            checkpoint_written=bool(value.get("checkpoint_written", False)),
            checkpoint_path=value.get("checkpoint_path"),
            tests_observed=list(value.get("tests_observed", []))[-20:],
            diagnostic=value.get("diagnostic"),
            updated_at=float(value.get("updated_at", 0.0)),
        )


@dataclass(frozen=True)
class Transition:
    previous: ReserveState
    current: ReserveState
    entered_warning: bool = False
    entered_safe_shutdown: bool = False
    emergency: bool = False


def _optional_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    return int(value)

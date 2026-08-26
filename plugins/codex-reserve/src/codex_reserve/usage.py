from __future__ import annotations

import time
from typing import Any, Dict, Iterable, List, Mapping, Optional

from .config import LimitsConfig
from .models import UsageSnapshot, UsageWindow


def snapshot_from_response(
    result: Mapping[str, Any],
    limits: LimitsConfig,
    *,
    fetched_at: Optional[float] = None,
) -> UsageSnapshot:
    buckets = _rate_limit_buckets(result)
    windows: List[UsageWindow] = []
    emergency_reasons: List[str] = []

    for fallback_id, bucket in buckets:
        limit_id = str(bucket.get("limitId") or fallback_id or "codex")
        if limit_id in limits.disabled_limit_ids:
            continue
        if limit_id != "codex" and not limits.other:
            continue

        reached = bucket.get("rateLimitReachedType")
        if reached:
            emergency_reasons.append(f"{limit_id}: {reached}")
        if limits.spend_control and bucket.get("spendControlReached") is True:
            emergency_reasons.append(f"{limit_id}: spend control reached")

        if limits.short_term:
            window = _window_from_wire(limit_id, "primary", bucket.get("primary"))
            if window:
                windows.append(window)
        if limits.weekly:
            window = _window_from_wire(limit_id, "secondary", bucket.get("secondary"))
            if window:
                windows.append(window)
        if limits.spend_control:
            individual = bucket.get("individualLimit")
            if isinstance(individual, Mapping):
                remaining = _number(individual.get("remainingPercent"))
                if remaining is not None:
                    used = max(0.0, min(100.0, 100.0 - remaining))
                    windows.append(
                        UsageWindow(
                            limit_id=limit_id,
                            kind="spend_control",
                            label=f"{limit_id} spend control",
                            used_percent=used,
                            resets_at=_integer(individual.get("resetsAt")),
                        )
                    )

    return UsageSnapshot(
        windows=windows,
        fetched_at=time.time() if fetched_at is None else fetched_at,
        emergency=bool(emergency_reasons),
        emergency_reason="; ".join(emergency_reasons) or None,
    )


def _rate_limit_buckets(result: Mapping[str, Any]) -> Iterable[tuple[str, Mapping[str, Any]]]:
    by_id = result.get("rateLimitsByLimitId")
    if isinstance(by_id, Mapping) and by_id:
        for limit_id, value in by_id.items():
            if isinstance(value, Mapping):
                yield str(limit_id), value
        return
    single = result.get("rateLimits")
    if isinstance(single, Mapping):
        yield str(single.get("limitId") or "codex"), single


def _window_from_wire(
    limit_id: str,
    kind: str,
    value: Any,
) -> Optional[UsageWindow]:
    if not isinstance(value, Mapping):
        return None
    used = _number(value.get("usedPercent"))
    if used is None or used < 0 or used > 100:
        return None
    minutes = _integer(value.get("windowDurationMins"))
    return UsageWindow(
        limit_id=limit_id,
        kind=kind,
        label=_window_label(limit_id, minutes, kind),
        used_percent=used,
        window_minutes=minutes,
        resets_at=_integer(value.get("resetsAt")),
    )


def _window_label(limit_id: str, minutes: Optional[int], kind: str) -> str:
    if minutes == 300:
        window = "5-hour"
    elif minutes == 10080:
        window = "weekly"
    elif minutes and minutes % 1440 == 0:
        window = f"{minutes // 1440}-day"
    elif minutes and minutes % 60 == 0:
        window = f"{minutes // 60}-hour"
    elif minutes:
        window = f"{minutes}-minute"
    else:
        window = kind
    return window if limit_id == "codex" else f"{limit_id} {window}"


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _integer(value: Any) -> Optional[int]:
    number = _number(value)
    return None if number is None else int(number)

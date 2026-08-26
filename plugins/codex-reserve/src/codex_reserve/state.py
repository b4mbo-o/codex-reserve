from __future__ import annotations

from .config import ReserveConfig
from .models import ReserveState, Transition, UsageSnapshot


class ReserveStateMachine:
    """Monotonic within one Codex session; a new session can observe a reset."""

    _LANDED = {
        ReserveState.SAFE_SHUTDOWN,
        ReserveState.CHECKPOINTING,
        ReserveState.STOPPED,
    }

    def evaluate(
        self,
        current: ReserveState,
        usage: UsageSnapshot | None,
        config: ReserveConfig,
    ) -> Transition:
        if not config.enabled:
            return Transition(previous=current, current=ReserveState.NORMAL)
        if current in self._LANDED:
            return Transition(previous=current, current=current)
        if usage is None or (usage.effective_percent is None and not usage.emergency):
            if current == ReserveState.WARNING:
                return Transition(previous=current, current=current)
            return Transition(previous=current, current=ReserveState.ERROR)

        effective = usage.effective_percent or 0.0
        if usage.emergency or effective >= config.safe_stop_percent:
            return Transition(
                previous=current,
                current=ReserveState.SAFE_SHUTDOWN,
                entered_safe_shutdown=current != ReserveState.SAFE_SHUTDOWN,
                emergency=usage.emergency,
            )
        if effective >= config.warning_percent:
            return Transition(
                previous=current,
                current=ReserveState.WARNING,
                entered_warning=current != ReserveState.WARNING,
            )
        if current == ReserveState.WARNING:
            return Transition(previous=current, current=current)
        return Transition(previous=current, current=ReserveState.NORMAL)

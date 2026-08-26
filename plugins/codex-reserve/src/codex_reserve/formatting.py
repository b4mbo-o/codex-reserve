from __future__ import annotations

import time
from typing import List, Optional

from .config import ReserveConfig
from .models import ReserveState, UsageSnapshot, UsageWindow


def format_status(
    usage: Optional[UsageSnapshot],
    config: ReserveConfig,
    state: ReserveState,
    diagnostic: Optional[str] = None,
) -> str:
    lines = ["Codex Reserve", ""]
    if usage and usage.windows:
        for window in usage.windows:
            lines.extend(
                [
                    window.label,
                    f"{_bar(window.used_percent)} {window.used_percent:g}%",
                ]
            )
            if window.resets_at:
                lines.append(f"reset          {_relative_reset(window.resets_at)}")
            lines.append("")
    else:
        lines.extend(["usage          unavailable", ""])
    lines.extend(
        [
            f"warning        {config.warning_percent}%",
            f"safe stop      {config.safe_stop_percent}%",
            f"reserve        {config.reserve_percent}%",
            "",
            f"status         {state.value}",
        ]
    )
    if diagnostic:
        lines.append(f"diagnostic     {diagnostic}")
    return "\n".join(lines)


def warning_context(usage: UsageSnapshot, config: ReserveConfig) -> str:
    return "\n".join(
        [
            "CODEX RESERVE WARNING",
            "",
            f"Effective enabled usage is {_effective(usage)}% (warning {config.warning_percent}%, "
            f"safe stop {config.safe_stop_percent}%).",
            "",
            "Current Codex usage is approaching the configured reserve boundary.",
            "",
            "Do not begin unnecessarily large new tasks.",
            "",
            "Prefer:",
            "- finishing the current atomic operation",
            "- keeping changes in a consistent state",
            "- running important tests sooner rather than later",
            "- avoiding unnecessary exploration",
            "- preparing the task so it can be resumed safely if needed",
        ]
    )


def safe_shutdown_context(
    usage: UsageSnapshot,
    config: ReserveConfig,
    checkpoint_path: Optional[str],
) -> str:
    checkpoint = checkpoint_path or ".codex/reserve/checkpoint.md"
    return "\n".join(
        [
            "CODEX RESERVE SAFE SHUTDOWN",
            "",
            f"Effective enabled usage is {_effective(usage)}% and the configured safe-stop boundary is "
            f"{config.safe_stop_percent}%.",
            "",
            "The configured Codex usage reserve boundary has been reached.",
            "",
            "Do not begin any new feature, investigation, refactor, or unrelated task.",
            "Your only remaining job is to leave the current workspace in a safe, resumable state.",
            "",
            "Perform only the minimum actions necessary to:",
            "1. Finish the currently in-progress atomic operation if doing so is safe and inexpensive.",
            "2. Do not begin another substantial tool call.",
            "3. Do not start additional subagents.",
            "4. Preserve all existing work.",
            "5. Inspect the current repository state.",
            "6. Record what was completed and what remains unfinished.",
            "7. Record relevant modified files and tests already run.",
            "8. Record tests still needed, failures, blockers, assumptions, and unresolved questions.",
            f"9. Review and, if useful, concisely improve the automatic checkpoint at `{checkpoint}`.",
            "10. End the current task cleanly.",
            "",
            "Do not spend significant quota trying to perfect the checkpoint.",
        ]
    )


def resume_context(checkpoint_path: str) -> str:
    return "\n".join(
        [
            "CODEX RESERVE",
            "",
            "A checkpoint from a previous Codex session exists.",
            "The previous session stopped at the configured usage reserve boundary.",
            "",
            f"Read: `{checkpoint_path}`",
            "",
            "Review the repository state and continue from the checkpoint instead of restarting the task.",
            "Do not automatically resume destructive actions.",
        ]
    )


def _bar(percent: float) -> str:
    filled = max(0, min(20, int(round(percent / 5))))
    return "█" * filled + "░" * (20 - filled)


def _relative_reset(timestamp: int) -> str:
    seconds = max(0, timestamp - int(time.time()))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes = seconds // 60
    parts: List[str] = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return " ".join(parts)


def _effective(usage: UsageSnapshot) -> str:
    effective = usage.effective_percent
    return "unknown" if effective is None else f"{effective:g}"

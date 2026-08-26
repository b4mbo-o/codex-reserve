from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, List, Mapping, Optional

from .config import ReserveConfig
from .models import UsageSnapshot
from .storage import FileLock, atomic_write_text


class CheckpointManager:
    def checkpoint_path(self, workspace_root: Path) -> Path:
        return workspace_root / ".codex" / "reserve" / "checkpoint.md"

    def exists(self, workspace_root: Path) -> bool:
        return self.checkpoint_path(workspace_root).is_file()

    def create(
        self,
        workspace_root: Path,
        session_id: str,
        usage: Optional[UsageSnapshot],
        config: ReserveConfig,
        hook_input: Mapping[str, Any],
        tests_observed: Iterable[str],
        *,
        emergency: bool = False,
    ) -> Path:
        path = self.checkpoint_path(workspace_root)
        content = self.render(
            workspace_root,
            usage,
            config,
            hook_input,
            tests_observed,
            emergency=emergency,
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(path.parent / ".checkpoint.lock", timeout=15.0):
            staged = path.parent / f".{path.name}.{os.getpid()}.{time.time_ns()}.new"
            atomic_write_text(staged, content)
            archived: Optional[Path] = None
            try:
                if path.exists():
                    archived = self._archive_path(path, session_id)
                    archived.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(str(path), str(archived))
                os.replace(str(staged), str(path))
            except BaseException:
                if archived is not None and archived.exists() and not path.exists():
                    os.replace(str(archived), str(path))
                try:
                    staged.unlink()
                except FileNotFoundError:
                    pass
                raise
        return path

    def render(
        self,
        workspace_root: Path,
        usage: Optional[UsageSnapshot],
        config: ReserveConfig,
        hook_input: Mapping[str, Any],
        tests_observed: Iterable[str],
        *,
        emergency: bool,
    ) -> str:
        reason = (
            "Codex reported a structured usage-limit condition; an emergency checkpoint was created."
            if emergency
            else "Codex Reserve safe-stop threshold reached."
        )
        objective = _objective(hook_input) or "Not recovered automatically; review the session transcript and current diff."
        status_lines = _git_status(workspace_root)
        tests = list(dict.fromkeys(tests_observed))[-20:]
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")

        lines = [
            "# Codex Reserve Checkpoint",
            "",
            "## Reason",
            "",
            reason,
            "",
            f"Created: {timestamp}",
            "",
            "## Usage",
            "",
        ]
        if usage and usage.windows:
            lines.extend(
                f"- {window.label}: {window.used_percent:g}% used, "
                f"{window.remaining_percent:g}% remaining"
                for window in usage.windows
            )
        else:
            lines.append("- Structured usage was unavailable while writing this checkpoint.")
        lines.extend(
            [
                f"- warning threshold: {config.warning_percent}%",
                f"- safe-stop threshold: {config.safe_stop_percent}%",
                "",
                "## Objective",
                "",
                objective.strip()[:4000],
                "",
                "## Completed",
                "",
                "- Automatic checkpoint creation completed at a lifecycle boundary.",
                "- Review the current diff and transcript before claiming additional work complete.",
                "",
                "## Current state",
                "",
                "The repository was left untouched except for this checkpoint. Codex should update this section "
                "with a concise, accurate handoff before ending if quota permits.",
                "",
                "## Modified files",
                "",
            ]
        )
        lines.extend(status_lines or ["- No modified files reported by `git status --short`."])
        lines.extend(["", "## Tests run", ""])
        lines.extend(
            [f"- `{test}`" for test in tests]
            or ["- None observed by Codex Reserve hooks."]
        )
        lines.extend(
            [
                "",
                "## Remaining work",
                "",
                "- Review the objective, current diff, and session transcript.",
                "- Replace this automatic fallback with specific remaining steps if quota permits.",
                "",
                "## Known issues",
                "",
                "- Automatic checkpoints cannot reliably infer semantic completion from lifecycle metadata alone.",
                "",
                "## Resume instructions",
                "",
                "Review this checkpoint and `git status`/`git diff` before changing files. Continue the prior "
                "objective from the current workspace state; do not repeat completed work or resume destructive actions automatically.",
                "",
            ]
        )
        return "\n".join(lines)

    def _archive_path(self, current: Path, session_id: str) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_session = re.sub(r"[^A-Za-z0-9_-]", "", session_id)[:12] or "session"
        base = current.parent / "history" / f"checkpoint-{stamp}-{safe_session}.md"
        if not base.exists():
            return base
        for index in range(1, 1000):
            candidate = base.with_name(f"{base.stem}-{index}{base.suffix}")
            if not candidate.exists():
                return candidate
        raise RuntimeError("could not allocate a checkpoint history path")


def extract_observed_test(hook_input: Mapping[str, Any]) -> Optional[str]:
    if hook_input.get("hook_event_name") != "PostToolUse" or hook_input.get("tool_name") != "Bash":
        return None
    tool_input = hook_input.get("tool_input")
    if not isinstance(tool_input, Mapping):
        return None
    command = tool_input.get("command")
    if not isinstance(command, str) or len(command) > 500:
        return None
    if re.search(
        r"(^|\s)(pytest|test|cargo\s+test|go\s+test|npm\s+(run\s+)?test|pnpm\s+(run\s+)?test|"
        r"yarn\s+test|typecheck|lint|check)(\s|$)",
        command,
        re.IGNORECASE,
    ):
        return " ".join(command.split())
    return None


def _objective(hook_input: Mapping[str, Any]) -> Optional[str]:
    prompt = hook_input.get("prompt")
    if isinstance(prompt, str) and prompt.strip():
        return prompt.strip()
    transcript = hook_input.get("transcript_path")
    if not isinstance(transcript, str) or not transcript:
        return None
    return _last_user_message(Path(transcript))


def _last_user_message(path: Path) -> Optional[str]:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 1024 * 1024))
            data = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    messages: List[str] = []
    for line in data.splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        payload = item.get("payload") if isinstance(item, dict) else None
        if not isinstance(payload, dict):
            continue
        if payload.get("type") == "user_message" and isinstance(payload.get("message"), str):
            messages.append(payload["message"])
        elif payload.get("role") == "user" and isinstance(payload.get("content"), list):
            text = "\n".join(
                part.get("text", "")
                for part in payload["content"]
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ).strip()
            if text:
                messages.append(text)
    return messages[-1].strip()[:4000] if messages else None


def _git_status(workspace_root: Path) -> List[str]:
    try:
        completed = subprocess.run(
            ["git", "status", "--short", "--untracked-files=all"],
            cwd=str(workspace_root),
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ["- Git status was unavailable."]
    if completed.returncode != 0:
        return ["- Git status was unavailable."]
    entries = [line.rstrip() for line in completed.stdout.splitlines() if line.strip()]
    visible = [f"- `{entry[:500]}`" for entry in entries[:100]]
    if len(entries) > 100:
        visible.append(f"- … and {len(entries) - 100} more entries")
    return visible

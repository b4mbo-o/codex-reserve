from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Mapping

from .config import ReserveConfig
from .models import ReserveState


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    reason: str = ""


_READ_ONLY_FUNCTION_TOOLS = {
    "get_goal",
    "list_dir",
    "read_file",
    "view_image",
}


class ShutdownPolicy:
    def decide(
        self,
        state: ReserveState,
        tool_name: str,
        tool_input: Any,
        config: ReserveConfig,
    ) -> PolicyDecision:
        if state not in {
            ReserveState.SAFE_SHUTDOWN,
            ReserveState.CHECKPOINTING,
            ReserveState.STOPPED,
        }:
            return PolicyDecision(True)

        if tool_name == "spawn_agent" and config.behavior.block_new_subagents:
            return PolicyDecision(False, "Codex Reserve safe shutdown blocks new subagents.")
        if not config.behavior.block_expensive_tools:
            return PolicyDecision(True)
        if tool_name in _READ_ONLY_FUNCTION_TOOLS:
            return PolicyDecision(True)
        if tool_name == "Bash":
            command = _input_command(tool_input)
            if command and _safe_shell_inspection(command):
                return PolicyDecision(True)
            return PolicyDecision(
                False,
                "Codex Reserve safe shutdown permits only small read-only repository inspection commands.",
            )
        if tool_name == "apply_patch":
            patch = _input_command(tool_input)
            if patch and _checkpoint_only_patch(patch):
                return PolicyDecision(True)
            return PolicyDecision(
                False,
                "Codex Reserve safe shutdown permits apply_patch only for .codex/reserve/checkpoint.md.",
            )
        return PolicyDecision(
            False,
            f"Codex Reserve safe shutdown blocks new tool work ({tool_name}).",
        )


def _input_command(tool_input: Any) -> str:
    if not isinstance(tool_input, Mapping):
        return ""
    value = tool_input.get("command")
    return value if isinstance(value, str) else ""


def _safe_shell_inspection(command: str) -> bool:
    if not command.strip() or len(command) > 1000:
        return False
    if re.search(r"[;&|><`\n\r]", command):
        return False
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        return False
    if not words:
        return False
    if words == ["pwd"]:
        return True
    if words[:2] == ["git", "status"]:
        return all(
            word in {"--short", "--porcelain", "--porcelain=v1", "--branch", "-sb"}
            or word.startswith("--untracked-files=")
            for word in words[2:]
        )
    if words[:2] == ["git", "rev-parse"]:
        return words[2:] in (
            ["--show-toplevel"],
            ["--show-prefix"],
            ["--is-inside-work-tree"],
        )
    if words[:2] == ["git", "diff"]:
        blocked = ("--output", "--no-index", "--ext-diff")
        return not any(
            word == option or word.startswith(option + "=")
            for word in words[2:]
            for option in blocked
        )
    if words[:2] == ["git", "ls-files"]:
        return len(words) <= 12
    return False


def _checkpoint_only_patch(patch: str) -> bool:
    paths = []
    for match in re.finditer(r"^\*\*\* (Add|Update|Delete|Move to) File: (.+)$", patch, re.MULTILINE):
        action, raw_path = match.groups()
        if action == "Delete":
            return False
        normalized = PurePosixPath(raw_path.strip().replace("\\", "/"))
        paths.append(str(normalized))
    return bool(paths) and all(path == ".codex/reserve/checkpoint.md" for path in paths)

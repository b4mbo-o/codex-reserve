from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional

from .checkpoint import CheckpointManager, extract_observed_test
from .codex_adapter import UsageMonitor, UsageResult
from .config import ConfigError, ReserveConfig, find_workspace_root, load_config
from .formatting import format_status, resume_context, safe_shutdown_context, warning_context
from .models import ReserveState, SessionState, UsageSnapshot
from .policy import ShutdownPolicy
from .session_store import SessionStore
from .state import ReserveStateMachine


ConfigLoader = Callable[[Path], ReserveConfig]


class ReserveEngine:
    def __init__(
        self,
        *,
        config_loader: ConfigLoader = load_config,
        monitor: Optional[UsageMonitor] = None,
        checkpoint_manager: Optional[CheckpointManager] = None,
    ):
        self.config_loader = config_loader
        self.monitor = monitor or UsageMonitor()
        self.checkpoints = checkpoint_manager or CheckpointManager()
        self.machine = ReserveStateMachine()
        self.policy = ShutdownPolicy()

    def handle(self, hook_input: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        if os.environ.get("CODEX_RESERVE_INTERNAL") == "1":
            return None
        event = str(hook_input.get("hook_event_name", ""))
        cwd = Path(str(hook_input.get("cwd") or Path.cwd()))
        try:
            config = self.config_loader(cwd)
        except ConfigError as error:
            return _diagnostic_output(event, f"Codex Reserve configuration error: {error}")
        if not config.enabled:
            return None

        workspace_root = find_workspace_root(cwd)
        data_root = _data_root()
        session_id = str(hook_input.get("session_id") or "unknown-session")
        store = SessionStore(data_root, workspace_root, session_id)

        try:
            with store.lock():
                state = store.load()
                usage_result = self._usage_for_event(event, state, config, data_root)
                usage = usage_result.snapshot
                state.diagnostic = usage_result.diagnostic

                observed_test = extract_observed_test(hook_input)
                if observed_test and observed_test not in state.tests_observed:
                    state.tests_observed = (state.tests_observed + [observed_test])[-20:]

                transition = self.machine.evaluate(state.state, usage, config)
                state.state = transition.current

                context_parts = []
                checkpoint_path = self.checkpoints.checkpoint_path(workspace_root)
                existing_checkpoint = checkpoint_path.is_file()
                if (
                    event == "SessionStart"
                    and config.checkpoint.resume
                    and existing_checkpoint
                    and not state.resume_notified
                ):
                    context_parts.append(resume_context(_display_path(checkpoint_path, workspace_root)))
                    state.resume_notified = True

                if transition.entered_warning and usage and not state.warning_notified:
                    context_parts.append(warning_context(usage, config))
                    state.warning_notified = True

                if (
                    state.state == ReserveState.SAFE_SHUTDOWN
                    and config.checkpoint.enabled
                    and not state.checkpoint_written
                ):
                    if event == "SessionStart" and existing_checkpoint:
                        state.checkpoint_written = True
                        state.checkpoint_path = _display_path(checkpoint_path, workspace_root)
                        state.state = ReserveState.CHECKPOINTING
                    else:
                        try:
                            created = self.checkpoints.create(
                                workspace_root,
                                session_id,
                                usage,
                                config,
                                hook_input,
                                state.tests_observed,
                                emergency=transition.emergency or bool(usage and usage.emergency),
                            )
                            state.checkpoint_written = True
                            state.checkpoint_path = _display_path(created, workspace_root)
                            state.state = ReserveState.CHECKPOINTING
                        except Exception as error:
                            state.diagnostic = f"checkpoint creation failed: {error}"

                safe_state = state.state in {
                    ReserveState.SAFE_SHUTDOWN,
                    ReserveState.CHECKPOINTING,
                    ReserveState.STOPPED,
                }
                if safe_state and usage and not state.safe_shutdown_notified:
                    context_parts.append(
                        safe_shutdown_context(usage, config, state.checkpoint_path)
                    )
                    state.safe_shutdown_notified = True

                if _is_status_prompt(hook_input):
                    context_parts.append(
                        "The user requested Codex Reserve status. Report this status block accurately:\n\n"
                        + format_status(usage, config, state.state, state.diagnostic)
                    )

                policy_decision = None
                if event == "PreToolUse":
                    policy_decision = self.policy.decide(
                        state.state,
                        str(hook_input.get("tool_name", "")),
                        hook_input.get("tool_input"),
                        config,
                    )

                should_stop_prompt = (
                    event == "UserPromptSubmit"
                    and safe_state
                    and state.safe_shutdown_notified
                    and not transition.entered_safe_shutdown
                    and not _is_status_prompt(hook_input)
                )
                should_stop_subagent = event == "SubagentStart" and safe_state

                if event in {"Stop", "SessionEnd"} and safe_state:
                    state.state = ReserveState.STOPPED
                state.updated_at = time.time()
                store.save(state)
                self._debug_log(data_root, config, event, state, usage_result)

                context = "\n\n".join(part for part in context_parts if part)
                if policy_decision is not None and not policy_decision.allowed:
                    return _pre_tool_output(False, policy_decision.reason, context)
                if should_stop_prompt:
                    return {
                        "continue": False,
                        "stopReason": "Codex Reserve has completed safe shutdown for this session. Start a new session after quota resets.",
                    }
                if should_stop_subagent:
                    output: Dict[str, Any] = {
                        "continue": False,
                        "stopReason": "Codex Reserve safe shutdown blocks new subagent work.",
                    }
                    if context:
                        output["hookSpecificOutput"] = {
                            "hookEventName": "SubagentStart",
                            "additionalContext": context,
                        }
                    return output
                return _context_output(event, context)
        except Exception as error:
            return _diagnostic_output(event, f"Codex Reserve internal error; monitoring failed open: {error}")

    def _usage_for_event(
        self,
        event: str,
        state: SessionState,
        config: ReserveConfig,
        data_root: Path,
    ) -> UsageResult:
        known_shutdown = state.state in {
            ReserveState.SAFE_SHUTDOWN,
            ReserveState.CHECKPOINTING,
            ReserveState.STOPPED,
        }
        return self.monitor.read(
            config,
            data_root,
            force=False,
            allow_stale=known_shutdown or event in {"Stop", "SessionEnd"},
        )

    def _debug_log(
        self,
        data_root: Path,
        config: ReserveConfig,
        event: str,
        state: SessionState,
        usage_result: UsageResult,
    ) -> None:
        if not config.debug:
            return
        record = {
            "timestamp": int(time.time()),
            "event": event,
            "state": state.state.value,
            "effective_percent": (
                usage_result.snapshot.effective_percent if usage_result.snapshot else None
            ),
            "cached": usage_result.cached,
            "diagnostic": state.diagnostic,
        }
        path = data_root / "debug.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")


def _data_root() -> Path:
    plugin_data = os.environ.get("PLUGIN_DATA")
    if plugin_data:
        return Path(plugin_data)
    codex_home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    return codex_home / "reserve" / "plugin-data"


def _display_path(path: Path, workspace_root: Path) -> str:
    try:
        return path.relative_to(workspace_root).as_posix()
    except ValueError:
        return str(path)


def _is_status_prompt(hook_input: Mapping[str, Any]) -> bool:
    if hook_input.get("hook_event_name") != "UserPromptSubmit":
        return False
    prompt = hook_input.get("prompt")
    if not isinstance(prompt, str):
        return False
    normalized = re.sub(r"[^a-z0-9]+", " ", prompt.lower()).strip()
    return normalized in {
        "codex reserve status",
        "show codex reserve status",
        "show me codex reserve status",
        "reserve status",
    }


def _pre_tool_output(allowed: bool, reason: str, context: str) -> Dict[str, Any]:
    specific: Dict[str, Any] = {"hookEventName": "PreToolUse"}
    if not allowed:
        specific["permissionDecision"] = "deny"
        specific["permissionDecisionReason"] = reason
    if context:
        specific["additionalContext"] = context
    return {"hookSpecificOutput": specific}


def _context_output(event: str, context: str) -> Optional[Dict[str, Any]]:
    if not context:
        return None
    if event in {"SessionStart", "UserPromptSubmit", "PostToolUse", "SubagentStart"}:
        return {
            "hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": context,
            }
        }
    if event == "PreToolUse":
        return _pre_tool_output(True, "", context)
    return None


def _diagnostic_output(event: str, message: str) -> Optional[Dict[str, Any]]:
    if event == "SessionEnd":
        return None
    return {"systemMessage": message}

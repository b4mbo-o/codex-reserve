from __future__ import annotations

import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from codex_reserve.checkpoint import CheckpointManager
from codex_reserve.codex_adapter import UsageResult
from codex_reserve.config import ReserveConfig
from codex_reserve.engine import ReserveEngine
from codex_reserve.models import UsageSnapshot, UsageWindow


def snapshot(percent: float) -> UsageSnapshot:
    return UsageSnapshot(
        windows=[
            UsageWindow("codex", "primary", "5-hour", 72, 300),
            UsageWindow("codex", "secondary", "weekly", percent, 10080),
        ],
        fetched_at=1,
    )


class FakeMonitor:
    def __init__(self, value: UsageResult):
        self.value = value
        self.calls = 0
        self.lock = threading.Lock()

    def read(self, config, data_root, *, force=False, allow_stale=False):
        with self.lock:
            self.calls += 1
        return self.value


class FailOnceCheckpointManager(CheckpointManager):
    def __init__(self):
        self.calls = 0

    def create(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            raise OSError("temporary write failure")
        return super().create(*args, **kwargs)


def hook_payload(root: Path, event: str = "PostToolUse") -> dict:
    payload = {
        "session_id": "session-1",
        "turn_id": "turn-1",
        "cwd": str(root),
        "transcript_path": None,
        "hook_event_name": event,
        "model": "gpt-test",
        "permission_mode": "default",
    }
    if event in {"PostToolUse", "PreToolUse"}:
        payload.update(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "git status --short"},
                "tool_use_id": "tool-1",
            }
        )
    if event == "PostToolUse":
        payload["tool_response"] = {"output": ""}
    return payload


class EngineTests(unittest.TestCase):
    def test_checkpoint_is_idempotent_across_repeated_shutdown_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            data = Path(temporary) / "data"
            root.mkdir()
            engine = ReserveEngine(
                config_loader=lambda cwd: ReserveConfig(),
                monitor=FakeMonitor(UsageResult(snapshot(90))),
            )
            with patch.dict("os.environ", {"PLUGIN_DATA": str(data)}, clear=False):
                first = engine.handle(hook_payload(root))
                second = engine.handle(hook_payload(root))

            checkpoint = root / ".codex" / "reserve" / "checkpoint.md"
            self.assertTrue(checkpoint.is_file())
            self.assertIn("weekly: 90% used", checkpoint.read_text(encoding="utf-8"))
            self.assertIsNotNone(first)
            self.assertIsNone(second)
            history = checkpoint.parent / "history"
            self.assertFalse(history.exists())

    def test_missing_api_continues_operating(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            data = Path(temporary) / "data"
            root.mkdir()
            engine = ReserveEngine(
                config_loader=lambda cwd: ReserveConfig(),
                monitor=FakeMonitor(UsageResult(None, "API unavailable")),
            )
            with patch.dict("os.environ", {"PLUGIN_DATA": str(data)}, clear=False):
                output = engine.handle(hook_payload(root, "PreToolUse"))
            self.assertIsNone(output)
            self.assertFalse((root / ".codex" / "reserve" / "checkpoint.md").exists())

    def test_safe_pretool_blocks_new_subagent_with_hook_contract(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            data = Path(temporary) / "data"
            root.mkdir()
            payload = hook_payload(root, "PreToolUse")
            payload["tool_name"] = "spawn_agent"
            payload["tool_input"] = {"message": "new work"}
            engine = ReserveEngine(
                config_loader=lambda cwd: ReserveConfig(),
                monitor=FakeMonitor(UsageResult(snapshot(90))),
            )
            with patch.dict("os.environ", {"PLUGIN_DATA": str(data)}, clear=False):
                output = engine.handle(payload)
            self.assertEqual(
                output["hookSpecificOutput"]["permissionDecision"], "deny"
            )
            self.assertEqual(
                output["hookSpecificOutput"]["hookEventName"], "PreToolUse"
            )
            self.assertIn(
                "CODEX RESERVE SAFE SHUTDOWN",
                output["hookSpecificOutput"]["additionalContext"],
            )

    def test_resume_checkpoint_is_injected_at_session_start(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            data = Path(temporary) / "data"
            checkpoint = root / ".codex" / "reserve" / "checkpoint.md"
            checkpoint.parent.mkdir(parents=True)
            checkpoint.write_text("# Existing checkpoint\n", encoding="utf-8")
            engine = ReserveEngine(
                config_loader=lambda cwd: ReserveConfig(),
                monitor=FakeMonitor(UsageResult(snapshot(10))),
            )
            with patch.dict("os.environ", {"PLUGIN_DATA": str(data)}, clear=False):
                output = engine.handle(hook_payload(root, "SessionStart"))
            self.assertIsNotNone(output)
            context = output["hookSpecificOutput"]["additionalContext"]
            self.assertIn("checkpoint from a previous", context)
            self.assertIn(".codex/reserve/checkpoint.md", context)

    def test_high_usage_session_start_reuses_existing_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            data = Path(temporary) / "data"
            checkpoint = root / ".codex" / "reserve" / "checkpoint.md"
            checkpoint.parent.mkdir(parents=True)
            checkpoint.write_text("# Useful prior checkpoint\n", encoding="utf-8")
            engine = ReserveEngine(
                config_loader=lambda cwd: ReserveConfig(),
                monitor=FakeMonitor(UsageResult(snapshot(95))),
            )
            with patch.dict("os.environ", {"PLUGIN_DATA": str(data)}, clear=False):
                output = engine.handle(hook_payload(root, "SessionStart"))
            self.assertEqual(
                checkpoint.read_text(encoding="utf-8"), "# Useful prior checkpoint\n"
            )
            self.assertFalse((checkpoint.parent / "history").exists())
            context = output["hookSpecificOutput"]["additionalContext"]
            self.assertIn("checkpoint from a previous", context)
            self.assertIn("CODEX RESERVE SAFE SHUTDOWN", context)

    def test_checkpoint_write_failure_retries_on_next_hook(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            data = Path(temporary) / "data"
            root.mkdir()
            manager = FailOnceCheckpointManager()
            engine = ReserveEngine(
                config_loader=lambda cwd: ReserveConfig(),
                monitor=FakeMonitor(UsageResult(snapshot(90))),
                checkpoint_manager=manager,
            )
            with patch.dict("os.environ", {"PLUGIN_DATA": str(data)}, clear=False):
                engine.handle(hook_payload(root))
                engine.handle(hook_payload(root))
            self.assertEqual(manager.calls, 2)
            self.assertTrue((root / ".codex" / "reserve" / "checkpoint.md").is_file())

    def test_concurrent_hooks_do_not_corrupt_or_duplicate_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            data = Path(temporary) / "data"
            root.mkdir()
            engine = ReserveEngine(
                config_loader=lambda cwd: ReserveConfig(),
                monitor=FakeMonitor(UsageResult(snapshot(91))),
            )
            with patch.dict("os.environ", {"PLUGIN_DATA": str(data)}, clear=False):
                with ThreadPoolExecutor(max_workers=8) as executor:
                    outputs = list(executor.map(lambda _: engine.handle(hook_payload(root)), range(16)))
            checkpoint = root / ".codex" / "reserve" / "checkpoint.md"
            self.assertTrue(checkpoint.is_file())
            self.assertTrue(checkpoint.read_text(encoding="utf-8").endswith("\n"))
            self.assertEqual(sum(output is not None for output in outputs), 1)
            self.assertFalse((checkpoint.parent / "history").exists())

    def test_existing_checkpoint_is_archived_before_new_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / ".codex" / "reserve" / "checkpoint.md"
            path.parent.mkdir(parents=True)
            path.write_text("useful old checkpoint\n", encoding="utf-8")
            manager = CheckpointManager()
            manager.create(
                root,
                "session-new",
                snapshot(95),
                ReserveConfig(),
                {"prompt": "New objective"},
                [],
            )
            archived = list((path.parent / "history").glob("checkpoint-*.md"))
            self.assertEqual(len(archived), 1)
            self.assertEqual(archived[0].read_text(encoding="utf-8"), "useful old checkpoint\n")
            self.assertIn("New objective", path.read_text(encoding="utf-8"))

    def test_concurrent_sessions_serialize_workspace_checkpoint_writes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            data = Path(temporary) / "data"
            root.mkdir()
            engine = ReserveEngine(
                config_loader=lambda cwd: ReserveConfig(),
                monitor=FakeMonitor(UsageResult(snapshot(92))),
            )

            def run(session_number: int):
                payload = hook_payload(root)
                payload["session_id"] = f"session-{session_number}"
                payload["prompt"] = f"Objective {session_number}"
                return engine.handle(payload)

            with patch.dict("os.environ", {"PLUGIN_DATA": str(data)}, clear=False):
                with ThreadPoolExecutor(max_workers=8) as executor:
                    outputs = list(executor.map(run, range(8)))

            checkpoint = root / ".codex" / "reserve" / "checkpoint.md"
            history = list((checkpoint.parent / "history").glob("checkpoint-*.md"))
            documents = [checkpoint.read_text(encoding="utf-8")]
            documents.extend(path.read_text(encoding="utf-8") for path in history)
            self.assertEqual(len(documents), 8)
            self.assertEqual(sum(output is not None for output in outputs), 8)
            for session_number in range(8):
                self.assertTrue(
                    any(f"Objective {session_number}" in document for document in documents)
                )
            self.assertFalse((checkpoint.parent / ".checkpoint.lock").exists())


if __name__ == "__main__":
    unittest.main()

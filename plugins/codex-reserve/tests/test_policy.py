from __future__ import annotations

import unittest

from codex_reserve.config import ReserveConfig
from codex_reserve.models import ReserveState
from codex_reserve.policy import ShutdownPolicy


class PolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = ShutdownPolicy()
        self.config = ReserveConfig()

    def test_normal_allows_new_work(self) -> None:
        decision = self.policy.decide(
            ReserveState.NORMAL, "spawn_agent", {"message": "work"}, self.config
        )
        self.assertTrue(decision.allowed)

    def test_safe_shutdown_blocks_subagent(self) -> None:
        decision = self.policy.decide(
            ReserveState.CHECKPOINTING, "spawn_agent", {"message": "work"}, self.config
        )
        self.assertFalse(decision.allowed)

    def test_safe_shutdown_allows_small_git_inspection(self) -> None:
        decision = self.policy.decide(
            ReserveState.CHECKPOINTING,
            "Bash",
            {"command": "git status --short --branch"},
            self.config,
        )
        self.assertTrue(decision.allowed)

    def test_safe_shutdown_blocks_arbitrary_shell(self) -> None:
        decision = self.policy.decide(
            ReserveState.CHECKPOINTING,
            "Bash",
            {"command": "npm install"},
            self.config,
        )
        self.assertFalse(decision.allowed)

    def test_checkpoint_only_patch_is_allowed(self) -> None:
        patch = "*** Begin Patch\n*** Update File: .codex/reserve/checkpoint.md\n@@\n-old\n+new\n*** End Patch"
        decision = self.policy.decide(
            ReserveState.CHECKPOINTING,
            "apply_patch",
            {"command": patch},
            self.config,
        )
        self.assertTrue(decision.allowed)


if __name__ == "__main__":
    unittest.main()

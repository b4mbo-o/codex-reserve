from __future__ import annotations

import unittest

from codex_reserve.config import LimitsConfig, ReserveConfig
from codex_reserve.models import ReserveState, UsageSnapshot, UsageWindow
from codex_reserve.state import ReserveStateMachine
from codex_reserve.usage import snapshot_from_response


def usage(percent: float) -> UsageSnapshot:
    return UsageSnapshot(
        windows=[UsageWindow("codex", "primary", "5-hour", percent, 300)],
        fetched_at=1,
    )


class StateMachineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.machine = ReserveStateMachine()
        self.config = ReserveConfig()

    def test_threshold_boundaries(self) -> None:
        expected = {
            79: ReserveState.NORMAL,
            80: ReserveState.WARNING,
            89: ReserveState.WARNING,
            90: ReserveState.SAFE_SHUTDOWN,
            100: ReserveState.SAFE_SHUTDOWN,
        }
        for percent, state in expected.items():
            with self.subTest(percent=percent):
                transition = self.machine.evaluate(ReserveState.NORMAL, usage(percent), self.config)
                self.assertEqual(transition.current, state)

    def test_multiple_limits_use_maximum(self) -> None:
        snapshot = UsageSnapshot(
            windows=[
                UsageWindow("codex", "primary", "5-hour", 50),
                UsageWindow("codex", "secondary", "weekly", 91),
            ],
            fetched_at=1,
        )
        transition = self.machine.evaluate(ReserveState.NORMAL, snapshot, self.config)
        self.assertEqual(transition.current, ReserveState.SAFE_SHUTDOWN)

    def test_missing_usage_fails_open_in_error_state(self) -> None:
        transition = self.machine.evaluate(ReserveState.NORMAL, None, self.config)
        self.assertEqual(transition.current, ReserveState.ERROR)

    def test_safe_shutdown_is_monotonic_within_session(self) -> None:
        transition = self.machine.evaluate(ReserveState.SAFE_SHUTDOWN, usage(5), self.config)
        self.assertEqual(transition.current, ReserveState.SAFE_SHUTDOWN)


class UsageParsingTests(unittest.TestCase):
    RESPONSE = {
        "rateLimitsByLimitId": {
            "codex": {
                "limitId": "codex",
                "primary": {
                    "usedPercent": 95,
                    "windowDurationMins": 300,
                    "resetsAt": 200,
                },
                "secondary": {
                    "usedPercent": 40,
                    "windowDurationMins": 10080,
                    "resetsAt": 300,
                },
                "spendControlReached": False,
                "rateLimitReachedType": None,
            }
        }
    }

    def test_disabled_short_term_window_is_ignored(self) -> None:
        snapshot = snapshot_from_response(
            self.RESPONSE,
            LimitsConfig(short_term=False, weekly=True),
            fetched_at=1,
        )
        self.assertEqual(snapshot.effective_percent, 40)

    def test_disabled_limit_id_is_ignored(self) -> None:
        snapshot = snapshot_from_response(
            self.RESPONSE,
            LimitsConfig(disabled_limit_ids=("codex",)),
            fetched_at=1,
        )
        self.assertIsNone(snapshot.effective_percent)

    def test_structured_reached_type_is_emergency(self) -> None:
        response = {"rateLimits": dict(self.RESPONSE["rateLimitsByLimitId"]["codex"])}
        response["rateLimits"]["rateLimitReachedType"] = "rate_limit_reached"
        snapshot = snapshot_from_response(response, LimitsConfig(), fetched_at=1)
        self.assertTrue(snapshot.emergency)
        self.assertIn("rate_limit_reached", snapshot.emergency_reason or "")


if __name__ == "__main__":
    unittest.main()

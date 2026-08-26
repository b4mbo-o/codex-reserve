from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from codex_reserve.codex_adapter import UsageMonitor
from codex_reserve.config import LimitsConfig, MonitoringConfig, ReserveConfig
from codex_reserve.models import UsageSnapshot, UsageWindow


class FakeProvider:
    def __init__(self) -> None:
        self.calls = 0

    def fetch(self, config: ReserveConfig) -> UsageSnapshot:
        self.calls += 1
        percent = 10 if config.limits.short_term else 20
        return UsageSnapshot(
            windows=[UsageWindow("codex", "primary", "5-hour", percent)],
            fetched_at=1,
        )


class AdapterCacheTests(unittest.TestCase):
    def test_fresh_cache_debounces_provider(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            provider = FakeProvider()
            monitor = UsageMonitor(provider)
            config = ReserveConfig(monitoring=MonitoringConfig(cache_seconds=3600))
            # The fake timestamp is old, so allow_stale explicitly exercises the no-refetch path.
            first = monitor.read(config, Path(temporary))
            second = monitor.read(config, Path(temporary), allow_stale=True)
            self.assertIsNotNone(first.snapshot)
            self.assertTrue(second.cached)
            self.assertEqual(provider.calls, 1)

    def test_cache_is_keyed_by_enabled_limit_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            provider = FakeProvider()
            monitor = UsageMonitor(provider)
            first_config = ReserveConfig()
            second_config = ReserveConfig(limits=LimitsConfig(short_term=False))
            monitor.read(first_config, Path(temporary), allow_stale=True)
            result = monitor.read(second_config, Path(temporary), allow_stale=True)
            self.assertEqual(provider.calls, 2)
            self.assertEqual(result.snapshot.effective_percent, 20)


if __name__ == "__main__":
    unittest.main()

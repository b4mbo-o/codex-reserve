from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from codex_reserve.config import ConfigError, config_from_values, load_config, parse_reserve_toml


class ConfigTests(unittest.TestCase):
    def test_defaults(self) -> None:
        config = config_from_values({})
        self.assertEqual(config.warning_percent, 80)
        self.assertEqual(config.safe_stop_percent, 90)
        self.assertEqual(config.reserve_percent, 10)

    def test_reserve_percent_derives_safe_stop(self) -> None:
        config = config_from_values({"reserve.reserve_percent": 17})
        self.assertEqual(config.safe_stop_percent, 83)

    def test_equivalent_representations_are_valid(self) -> None:
        config = config_from_values(
            {"reserve.safe_stop_percent": 90, "reserve.reserve_percent": 10}
        )
        self.assertEqual(config.safe_stop_percent, 90)

    def test_invalid_thresholds_have_useful_errors(self) -> None:
        cases = [
            ({"reserve.warning_percent": 90}, "must be less"),
            ({"reserve.safe_stop_percent": 101}, "between 1 and 100"),
            ({"reserve.safe_stop_percent": 0}, "between 1 and 100"),
            ({"reserve.reserve_percent": -1}, "between 0 and 99"),
            ({"reserve.reserve_percent": 100}, "between 0 and 99"),
            (
                {"reserve.safe_stop_percent": 91, "reserve.reserve_percent": 10},
                "disagree",
            ),
        ]
        for values, expected in cases:
            with self.subTest(values=values), self.assertRaisesRegex(ConfigError, expected):
                config_from_values(values)

    def test_toml_subset_parses_documented_schema(self) -> None:
        parsed = parse_reserve_toml(
            """
            [reserve]
            enabled = true
            warning_percent = 75
            [reserve.limits]
            disabled_limit_ids = ["code-review", 'other']
            """
        )
        self.assertEqual(parsed["reserve.enabled"], True)
        self.assertEqual(parsed["reserve.warning_percent"], 75)
        self.assertEqual(
            parsed["reserve.limits.disabled_limit_ids"], ["code-review", "other"]
        )

    def test_project_config_overrides_global_config(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            codex_home = root / "home"
            workspace = root / "workspace"
            (codex_home / "reserve").mkdir(parents=True)
            (workspace / ".codex" / "reserve").mkdir(parents=True)
            (codex_home / "reserve" / "config.toml").write_text(
                "[reserve]\nwarning_percent = 70\n", encoding="utf-8"
            )
            (workspace / ".codex" / "reserve" / "config.toml").write_text(
                "[reserve]\nwarning_percent = 85\nsafe_stop_percent = 95\n",
                encoding="utf-8",
            )
            config = load_config(workspace, {"CODEX_HOME": str(codex_home)})
            self.assertEqual(config.warning_percent, 85)
            self.assertEqual(config.safe_stop_percent, 95)

    def test_project_reserve_representation_overrides_global_safe_stop(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            codex_home = root / "home"
            workspace = root / "workspace"
            (codex_home / "reserve").mkdir(parents=True)
            (workspace / ".codex" / "reserve").mkdir(parents=True)
            (codex_home / "reserve" / "config.toml").write_text(
                "[reserve]\nsafe_stop_percent = 95\n", encoding="utf-8"
            )
            (workspace / ".codex" / "reserve" / "config.toml").write_text(
                "[reserve]\nreserve_percent = 15\n", encoding="utf-8"
            )
            config = load_config(workspace, {"CODEX_HOME": str(codex_home)})
            self.assertEqual(config.safe_stop_percent, 85)


if __name__ == "__main__":
    unittest.main()

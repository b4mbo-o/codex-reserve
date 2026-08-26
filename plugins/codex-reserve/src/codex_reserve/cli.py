from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from .codex_adapter import UsageMonitor
from .config import ConfigError, find_workspace_root, load_config
from .engine import ReserveEngine, _data_root
from .formatting import format_status
from .models import ReserveState
from .state import ReserveStateMachine


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="codex-reserve")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("hook", help="Handle one Codex lifecycle hook payload on stdin")
    status = subparsers.add_parser("status", help="Read and display current structured usage")
    status.add_argument("--cwd", default=".")
    status.add_argument("--json", action="store_true")
    status.add_argument("--cached", action="store_true", help="Allow a fresh cached result")
    validate = subparsers.add_parser("validate-config", help="Validate the effective configuration")
    validate.add_argument("--cwd", default=".")
    args = parser.parse_args(argv)

    if args.command == "hook":
        return _hook()
    if args.command == "status":
        return _status(Path(args.cwd), as_json=args.json, force=not args.cached)
    if args.command == "validate-config":
        return _validate(Path(args.cwd))
    return 2


def _hook() -> int:
    raw = sys.stdin.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        return 0
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return 0
    if not isinstance(payload, dict):
        return 0
    try:
        output = ReserveEngine().handle(payload)
        if output:
            print(json.dumps(output, separators=(",", ":")))
    except Exception:
        # Hook failures must never prevent normal Codex operation.
        return 0
    return 0


def _status(cwd: Path, *, as_json: bool, force: bool) -> int:
    try:
        config = load_config(cwd)
    except ConfigError as error:
        print(f"Codex Reserve configuration error: {error}", file=sys.stderr)
        return 2
    result = UsageMonitor().read(config, _data_root(), force=force)
    transition = ReserveStateMachine().evaluate(ReserveState.NORMAL, result.snapshot, config)
    if as_json:
        print(
            json.dumps(
                {
                    "state": transition.current.value,
                    "warningPercent": config.warning_percent,
                    "safeStopPercent": config.safe_stop_percent,
                    "reservePercent": config.reserve_percent,
                    "usage": result.snapshot.to_dict() if result.snapshot else None,
                    "diagnostic": result.diagnostic,
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(format_status(result.snapshot, config, transition.current, result.diagnostic))
    return 0 if result.snapshot else 1


def _validate(cwd: Path) -> int:
    try:
        config = load_config(cwd)
    except ConfigError as error:
        print(f"Codex Reserve configuration error: {error}", file=sys.stderr)
        return 2
    print(
        f"Codex Reserve configuration valid: warning={config.warning_percent}%, "
        f"safe-stop={config.safe_stop_percent}%, reserve={config.reserve_percent}%"
    )
    return 0

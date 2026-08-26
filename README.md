# Codex Reserve

English | [日本語](README.ja.md)

Reserve the last part of your Codex quota for a safe landing.

Codex Reserve prevents Codex from unexpectedly exhausting its usage limit in the middle of a task.

When usage reaches your configured threshold, Codex stops starting new work, saves a continuation checkpoint, and leaves the repository in a state that another session can resume.

Codex Reserve is a lifecycle-hook plugin for Codex CLI. You still launch Codex normally with `codex`; no wrapper, daemon, or alternate shell command is required.

## Status

Codex Reserve reads structured account limits and can report every enabled window exposed by Codex:

```text
Codex Reserve

5-hour
██████████████░░░░░░ 72%
reset          2h 14m

weekly
█████████████████░░░ 86%
reset          2d 14h

warning        80%
safe stop      90%
reserve        10%

status         WARNING
```

Ask Codex `Show Codex Reserve status` to get this view. Codex CLI 0.149.1 does not expose custom plugin slash-command registration, so this is a prompt handled by `UserPromptSubmit`, not an invented `/reserve` command.

## How it works

Codex Reserve uses the supported plugin and hook surfaces present in Codex CLI 0.149.1:

- `.codex-plugin/plugin.json` is the plugin manifest.
- `hooks/hooks.json` is discovered automatically as the plugin's default hook configuration.
- `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `SubagentStart`, `SubagentStop`, `Stop`, and `SessionEnd` provide event-driven checks.
- `PreToolUse` can deny local tool calls after safe shutdown begins.
- Hook output injects developer context for warnings, shutdown, and resume instructions.

The hook payload does not contain account quota. Codex Reserve therefore opens a short-lived Codex app-server connection when its cache is stale and calls the structured `account/rateLimits/read` JSON-RPC method. It never parses terminal output and never reads or copies Codex credentials. The normalized result is cached for 60 seconds by default.

The current protocol exposes:

- primary and secondary windows, including used percentage, duration, and reset timestamp;
- multiple limit buckets through `rateLimitsByLimitId`;
- individual spend-control remaining percentage and reset time;
- structured `rateLimitReachedType` and `spendControlReached` emergency signals.

For threshold decisions, Codex Reserve uses the maximum percentage across every enabled window.

```text
NORMAL -> WARNING -> SAFE_SHUTDOWN -> CHECKPOINTING -> STOPPED
                 structured exhausted-limit signal ---^
```

State changes are idempotent within a session. A reset is observed normally in a new Codex session.

## Installation

Requirements:

- Codex CLI 0.149.1 or a compatible release with plugin hooks and `account/rateLimits/read`;
- ChatGPT authentication in Codex for account-plan limits;
- Python 3.10 or newer available as `python3` on Unix or `py -3` on Windows.

The current CLI does not provide `codex plugin install <path>`. The supported local flow is to add a marketplace and then install a plugin from it:

```bash
git clone <repository-url> codex-reserve
cd codex-reserve

codex plugin marketplace add .
codex plugin add codex-reserve@codex-reserve-local
```

Start a new session:

```bash
codex
```

Plugin hooks are intentionally trust-gated. In Codex CLI, open `/hooks`, review the bundled commands, and trust them. Until trusted, Codex skips them and prints a startup warning. Use `/plugins` to inspect the installed plugin.

For this checkout, the same install flow is:

```bash
codex plugin marketplace add /home/ubuntu/codex-reserve
codex plugin add codex-reserve@codex-reserve-local
```

## Configuration

There is no supported per-plugin table in Codex's `config.toml` manifest API today. Codex Reserve uses its own TOML file and loads these layers in order:

1. `~/.codex/reserve/config.toml`
2. `<workspace>/.codex/reserve/config.toml`
3. the file named by `CODEX_RESERVE_CONFIG`, when set

Later layers override earlier ones. Copy [`config.example.toml`](plugins/codex-reserve/config.example.toml) as a starting point:

```toml
[reserve]
enabled = true
warning_percent = 80
safe_stop_percent = 90
# Or use reserve_percent = 10 instead of safe_stop_percent.
debug = false

[reserve.limits]
short_term = true
weekly = true
other = true
spend_control = true
disabled_limit_ids = []

[reserve.checkpoint]
enabled = true
resume = true

[reserve.behavior]
block_new_subagents = true
block_expensive_tools = true

[reserve.monitoring]
cache_seconds = 60
fetch_timeout_seconds = 10
```

`short_term` controls primary windows and `weekly` controls secondary windows. `other = false` ignores non-`codex` limit buckets. Add an exact structured limit ID to `disabled_limit_ids` to disable that bucket.

`safe_stop_percent` and `reserve_percent` are equivalent:

```text
safe_stop_percent = 100 - reserve_percent
```

If both are present, they must agree. Configuration is rejected with a clear error when thresholds are out of range, `warning_percent >= safe_stop_percent`, representations disagree, types are wrong, or unknown keys are present.

Validate the effective configuration from a source checkout:

```bash
python3 -B plugins/codex-reserve/scripts/reserve.py validate-config --cwd .
```

## Warning mode

At or above `warning_percent`, but below `safe_stop_percent`, Codex receives advisory developer context to finish atomic work, keep the tree consistent, move important tests earlier, avoid unnecessary exploration, and prepare a resumable handoff. Normal tools remain available.

The warning is injected once per session, even when concurrent hooks observe the same boundary.

## Safe shutdown

When any enabled window reaches `safe_stop_percent`, or Codex reports a structured exhausted-limit condition, Codex Reserve:

1. moves the session into safe shutdown;
2. writes an automatic fallback checkpoint atomically;
3. injects concise safe-landing instructions once;
4. blocks obviously new local work;
5. allows narrow repository inspection and checkpoint editing;
6. lets the current turn end cleanly and marks the session stopped.

The policy is intentionally small and auditable. During shutdown it permits known read-only local function tools, small `git status`/`git diff`/`git rev-parse`/`git ls-files` commands, and `apply_patch` only when every target is `.codex/reserve/checkpoint.md`. It denies new subagents, arbitrary shell commands, package installation, unrelated edits, MCP calls, and unknown local tools unless blocking is disabled in configuration.

Codex Reserve never resets Git, commits, pushes, deletes user files, or discards uncommitted changes.

## Checkpoints and resume

The active checkpoint is:

```text
.codex/reserve/checkpoint.md
```

The plugin writes it through a same-directory temporary file and atomic rename. Per-session state locks prevent duplicate work from concurrent hooks, and a workspace-level lock serializes checkpoint writes from different Codex sessions. If an older active checkpoint exists, it is moved to `.codex/reserve/history/` before the new one becomes active; useful prior handoffs are not blindly overwritten. A new session reuses the active checkpoint during startup instead of immediately rotating it.

The automatic fallback records:

- the reason and observed structured usage;
- the latest recoverable user objective;
- current `git status` entries;
- test or validation commands observed by completed shell-tool hooks;
- honest fallback remaining-work and resume guidance.

Lifecycle metadata cannot reliably infer semantic completion. Safe-shutdown context asks Codex to improve the checkpoint concisely when quota permits.

At the next `SessionStart`, `resume = true` injects the checkpoint path and tells Codex to inspect the repository and continue rather than restart. It never automatically replays commands or destructive actions. Remove or archive the checkpoint after the work is genuinely complete.

## Diagnostics and troubleshooting

Normal operation is quiet. Enable debug records for one launch with:

```bash
CODEX_RESERVE_DEBUG=1 codex
```

Debug JSONL is written under Codex's plugin data directory. Records contain event, state, effective percentage, cache use, and diagnostic text; credentials and raw hook payloads are not logged.

If status says `usage unavailable`:

- confirm `codex` is on `PATH`;
- confirm Codex is signed in with ChatGPT rather than an API-key-only provider;
- run the source status command below to see the non-secret diagnostic;
- check that `account/rateLimits/read` still exists in your installed Codex release.

```bash
python3 -B plugins/codex-reserve/scripts/reserve.py status --cwd .
```

If hooks do not run, open `/hooks` and trust the current plugin hook definitions. Hook trust is recorded against a hash, so an updated plugin must be reviewed again.

If configuration is invalid, monitoring fails open for that hook and Codex displays a configuration error. Fix or remove the reported setting; normal Codex work remains available.

## Limitations in v0.1

- The app-server command and protocol are the most reliable structured Codex surface available in 0.149.1, but the CLI still labels `app-server` experimental. A future protocol change may require an adapter update.
- Hooks do not receive the current session's rate snapshot directly, so a stale cache causes a separate short-lived app-server read. Debouncing avoids one request per tool call.
- Hosted tools such as Web Search bypass `PreToolUse`/`PostToolUse`. Hook policy is a guardrail, not a complete enforcement boundary.
- Codex exposes structured exhausted-limit data, but no dedicated model-error lifecycle hook. Reserve detects the condition when `account/rateLimits/read` reports it and can checkpoint at later stop/session boundaries; it cannot guarantee interception after the final model request has already failed.
- Codex CLI has no custom plugin slash-command registration, so status uses a recognized natural-language prompt.
- Python is not bundled inside the plugin. Environments without Python 3.10+ skip the command hooks as failures while Codex itself continues.
- Plugins are not supported by the Codex IDE extension in the current plugin documentation; this implementation targets Codex CLI.

## Development

The implementation has no third-party runtime or test dependencies.

Run the tests:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=plugins/codex-reserve/src \
  python3 -m unittest discover -s plugins/codex-reserve/tests -v
```

Validate the plugin package:

```bash
python3 /home/ubuntu/.codex/skills/.system/plugin-creator/scripts/validate_plugin.py \
  plugins/codex-reserve
```

Read real structured status without launching a Codex model turn:

```bash
python3 -B plugins/codex-reserve/scripts/reserve.py status --cwd .
```

The tests cover threshold boundaries, maximum usage across windows, disabled windows and buckets, structured emergencies, missing APIs, invalid config, warning/safe policy, checkpoint preservation and idempotency, resume injection, and concurrent hooks.

## Architecture

```text
codex-reserve/
├── .agents/plugins/marketplace.json
└── plugins/codex-reserve/
    ├── .codex-plugin/plugin.json
    ├── config.example.toml
    ├── hooks/hooks.json
    ├── scripts/reserve.py
    ├── src/codex_reserve/
    │   ├── codex_adapter.py   # app-server JSON-RPC and debounce cache
    │   ├── config.py          # layered validation
    │   ├── state.py           # explicit state machine
    │   ├── policy.py          # safe-shutdown tool policy
    │   ├── checkpoint.py      # atomic checkpoint and history
    │   └── engine.py          # Codex hook adapter
    └── tests/
```

The core state, policy, usage normalization, configuration, and checkpoint logic are independent of hook JSON so future Codex API changes remain localized to the adapter.

## Verified Codex references

- [Hooks](https://learn.chatgpt.com/docs/hooks)
- [Build plugins](https://learn.chatgpt.com/docs/build-plugins)
- [Codex App Server](https://learn.chatgpt.com/docs/app-server)
- [Use plugins](https://learn.chatgpt.com/docs/plugins)

This v0.1 implementation was verified against installed `codex-cli 0.149.1` and the matching `openai/codex` source tag `rust-v0.149.1`.

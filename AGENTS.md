# Project Agent Instructions

This repository is a live arbitrage research and execution project. Accuracy,
local evidence, and operational safety matter more than speed.

## Required Context Load

Before answering project questions, changing code, restarting live processes, or
summarizing results in this repo, read these files first:

1. `AGENTS.md`
2. `docs/PROJECT_STATE.md`
3. `docs/RUNBOOK_LIVE.md`

If the task touches a specific strategy, also read the matching strategy note:

- Callback multi-pool monitor with single-pool execution:
  `docs/strategies/callback-single-exec.md`
- Callback multi-pool router:
  `docs/strategies/callback-router.md`
- Callback multi-pool router with Curve quote-token conversion:
  `docs/strategies/callback-curve-router.md`
- Native and aggregator arbitrage:
  `docs/strategies/native-aggregator.md`
- Multi-leg Morpho + Native arbitrage (independent shadow/fork line):
  `docs/strategies/multileg-morpho-native.md`
- Morpho + Native + direct Uni V3 WETH/USDC flash-liquidity line:
  `docs/strategies/morpho-native-univ3-weth-usdc.md`

Do not rely on memory when these files, local logs, CSVs, diagnostics, git
state, or chain data can answer the question.

## Required Change Logging

Any change that can affect later judgment, live trading behavior, code safety,
or experiment conclusions must be recorded before finishing the response.

Always log changes involving:

- Live parameters: pre-block seconds, bribe share, priority fee, gas
  assumptions, thresholds, size grid, size variants, quote age, tx gas limit.
- Execution logic: firm quote timing, calldata construction, submit path,
  nonce/replacement behavior, eth_call/simulation behavior, relay routing.
- Solidity contracts, executor code, monitor code, relay/client code, or config.
- tmux/watchdog start, stop, restart, or session name changes.
- Included, missed, stale, NativeCallFailed, mid-execution revert, or
  InsufficientProfit conclusions.
- Wallet funding or balance-related operational constraints.
- Checkpoint, tag, or branch changes.
- Mentor/Claude/external conclusions that change the direction of work.

Use:

- `docs/PROJECT_STATE.md` for current high-level state.
- `docs/EXPERIMENT_LOG.md` for timestamped experiment changes and results.
- `docs/strategies/*.md` for durable strategy-specific knowledge.

If no meaningful state changed, say so briefly and do not write noise.

If an assistant finishes a live-trading-related task without checking whether
docs need updating, that task is incomplete.

## Automatic Documentation Updates

The assistant must update project docs proactively. Do not wait for the user to
ask for documentation updates.

When the assistant changes code, live parameters, tmux/watchdog state, strategy
logic, or reaches a durable experiment conclusion, it must:

1. Add a short timestamped entry to `docs/EXPERIMENT_LOG.md`.
2. Update `docs/PROJECT_STATE.md` if the high-level state or active live setup
   changed.
3. Update the relevant `docs/strategies/*.md` file if the change is
   strategy-specific and durable.

If the user says they changed files manually, the assistant should inspect local
status and recent file mtimes. If the changes are material, record them as
"user-edited, pending review/test" instead of assuming correctness.

## Safety Rules

- Never revert user changes unless explicitly requested.
- Never run destructive git commands such as `git reset --hard` or
  `git checkout --` unless explicitly requested.
- Do not edit, refactor, lint, reformat, move, or clean up anything under
  `claude_okx_like_router/`. That folder is Claude-owned and has its own
  `CLAUDE_OWNED_DO_NOT_EDIT.md` boundary file. Codex may read the boundary file
  and summarize its ownership status, but must not modify files inside that
  folder unless the user explicitly overrides this rule in a future request.
- Before editing live trading code, inspect `git status`, current tmux sessions,
  current process parameters, and recent logs.
- Before restarting a live process, identify the current watchdog command and
  make sure the old watchdog will not restart stale parameters.
- Preserve running unrelated strategies unless the user explicitly asks to stop
  them.
- Do not expose secrets, private keys, RPC URLs, auth headers, or wallet
  credentials in responses or docs.

## Current Strategic Boundary

The project currently has four relevant lines:

1. Callback multi-pool monitoring with single-pool execution.
2. Callback multi-pool router.
3. Native and aggregator arbitrage.
4. Dedicated Morpho + Native + direct Uni V3 WETH/USDC flash-liquidity line.

Old Aave-style flashloan development and the historical Morpho Native OKX line
are paused and should not receive new feature work unless the user explicitly
reopens them.

## Evidence Preference

When analyzing live behavior, prefer this order:

1. Local live logs and CSVs.
2. Saved diagnostics and raw bundle files.
3. Chain/RPC data or Etherscan links.
4. Source code.
5. Inference.

Clearly label inference when it is not directly proven by logs or chain data.

## Multi-Agent Ownership Boundaries

Claude-owned isolated work:

- `claude_okx_like_router/`

Codex must not modify Claude-owned folders by default. If a task appears to
touch a Claude-owned folder, stop and ask for explicit confirmation before any
write. Prefer reading only the ownership marker file, not the implementation,
unless the user asks for a review or summary.

## Live Parameter Source Of Truth

Static docs may contain last-observed live parameters, but current live
parameters must be verified from running processes and latest logs before making
claims or changes.

Use:

```bash
tmux list-sessions
ps aux | rg "callback_router_monitor.py|callback_curve_router_monitor.py|aggregator_monitor.py|caffeinate" | rg -v rg
tail -n 80 logs/callback_router_live_latest.log
```

Do not treat `docs/PROJECT_STATE.md` parameter lists as authoritative unless the
task is explicitly historical.

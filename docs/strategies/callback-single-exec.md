# Strategy: Callback Multi-Pool Monitor With Single-Pool Execution

## Purpose

This strategy monitors multi-pool opportunities but executes through the older
single-pool callback path.

It is useful as a known baseline because it was simpler and already ran before
the router strategy. Do not modify it casually when experimenting with router
logic.

## Core Files

Known related files include:

- `callback_monitor.py`
- `executor/callback_trade_executor.py` if present
- `optimizer/callback_opportunity_detector.py` if present
- `optimizer/callback_profit_calculator.py` if present
- Older callback contract files under `contracts/src/`

Re-check actual filenames before editing; this repo has accumulated historical
files and logs.

## Current Status

This is not the current primary development direction. The callback multi-pool
router is the main focus for same quote-token WETH/USDC and WETH/USDT split
execution.

Use this strategy mainly for:

- Baseline comparisons.
- Historical included/missed behavior.
- Sanity checks against the more complex router implementation.

## Safety Rules

- Do not retrofit router-specific logic into this path unless explicitly asked.
- Keep it as a stable baseline where possible.
- If changing it, checkpoint first and record the change in
  `docs/EXPERIMENT_LOG.md`.

## Open Questions

- Which exact checkpoint/version should be treated as the stable baseline?
- Which historical CSVs are authoritative for baseline performance?
- Which single-pool contract address should be considered current, if any?


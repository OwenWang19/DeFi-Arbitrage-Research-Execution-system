# Strategy: Callback Multi-Pool Router With Curve

## Purpose

This strategy extends callback router execution with Curve quote-token
conversion. It is distinct from the same quote-token Uniswap-only callback
router.

Use this document for durable facts about the Curve router path, not for every
short-lived parameter experiment.

## Core Files

Known related files:

- Monitor: `callback_curve_router_monitor.py`
- Executor: `executor/callback_curve_router_executor.py`
- Detector: `optimizer/callback_curve_router_detector.py`
- Profit calculator: `optimizer/callback_curve_router_profit_calculator.py`
- Curve feed: `feeds/curve_3pool.py`
- Contract: `contracts/src/NativeCurveRouterCallbackArb.sol`
- Deploy script: `contracts/script/DeployNativeCurveRouterCallback.s.sol`

Re-check file status before editing. Several Curve router files may be
untracked in git, so `git diff` might not show changes unless the files are
first added or compared against a checkpoint.

## Current Observed Contract

Observed contract:

- `0x799Acc7253537D59B873Bcf3e284236764cD8B1f`

Re-check live process parameters and logs before relying on this address.

## Current Status

As of 2026-06-08, the user reported manual code changes to the Curve router
path. Locally observed recent mtimes:

- `callback_curve_router_monitor.py`
- `optimizer/callback_curve_router_detector.py`

These changes are pending review/test unless later entries in
`docs/EXPERIMENT_LOG.md` say otherwise.

## Operational Notes

- Keep Curve router logs separate from same quote-token router logs.
- Do not assume same quote-token router conclusions apply to Curve conversion
  legs without local evidence.
- Included sample `0xeaba07b6169f94e63f354fb19c1de6b6099bd80b23b56b2ed14ea14875467207`
  was submitted through the Curve router contract but executed as a one-leg
  same-quote route (`USDC 0.01%`, no Curve conversion). Decoded Native
  `tradeRFQT` calldata and receipt transfers both showed
  `5595.966349 USDC -> 3.3002725007610176 WETH`, i.e. no observed Native fill
  slippage; the tiny difference versus CSV expected gross came from Uniswap
  output (`-0.000169 USDC`).
- Native's public firm-quote guide supports this interpretation: a firm quote
  returns committed executable router calldata. For successful Curve-router
  fills, treat Native amount drift as unlikely unless a future trace shows
  external/fallback Native routing; log raw `amountOutMinimum`, `source`,
  `multiHop`, `fallbackSwapDataArray`, `deadlineTimestamp`, and offsets when
  investigating misses.
- Same quote-token router failed-submit traces showed Native calldata can carry
  `amountOutMinimum` around `100 bps` below the buyer WETH amount. The Curve
  router also relies on exact WETH repayment during Uniswap callbacks, so the
  Curve path should not assume Native's internal slippage tolerance is
  compatible with callback repayment. Preserve and decode Native
  `buyerTokenAmount` versus `amountOutMinimum` for any Curve-router misses.
- When analyzing misses, distinguish:
  - Native firm quote failure.
  - Uniswap leg failure.
  - Curve conversion failure.
  - Final `InsufficientProfit`.
- If code changes affect execution logic, update this file and
  `docs/EXPERIMENT_LOG.md`.

## Open Questions

- What exact route shapes are supported by the current Curve router contract?
- Which failure class dominates after adding Curve conversion?
- Does Curve conversion improve opportunity frequency enough to offset added
  execution risk and gas?
- What diagnostics expose Curve leg failure separately from Native or Uniswap
  failure?

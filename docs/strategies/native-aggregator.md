# Strategy: Native And Aggregator Arbitrage

## Purpose

This line explores Native plus aggregator-based arbitrage, including providers
such as 1inch, 0x, and OKX where configured.

It is separate from the callback multi-pool router. Keep conclusions and live
state distinct unless a shared component, wallet, or relay path is involved.

## Core Files

Known related files include:

- `aggregator_monitor.py`
- `executor/aggregator_trade_executor.py`
- Aggregator provider/config code under `feeds/`, `executor/`, and `optimizer/`

Re-check actual filenames before editing.

## Current Observed Live Shape

As of 2026-06-07, an aggregator live process was observed:

- Script: `aggregator_monitor.py`
- Mode: live submit
- Label:
  `provider_top_exact_1inch_0x_okx_v2_live_restart_20260607_111909`
- Providers observed through environment:
  `1inch,0x,okx`
- Interval mode observed with `--interval 30`.

Always re-check `ps aux` and latest logs before relying on these values.

## Flashloan Boundary

Flashloan development is paused and should not receive new feature work unless
the user explicitly reopens it.

Flashloan-related historical files may remain in the repo. Do not delete or
rewrite them without explicit instruction.

## Operational Notes

- Keep aggregator logs and CSVs separate from callback router logs.
- If a live process shares the same wallet or relay infrastructure, record any
  balance or relay issue in the project-level experiment log.
- Do not assume a finding from callback router applies to aggregator execution
  unless logs or chain data show the same failure mode.

## External Reference Transactions

On 2026-06-08, two successful external Native/aggregator-style Ethereum txs
from block `25256120` were analyzed:

- `0x36f8a3090efdd0b9b9e5d1d8293c365e95f021926058127ac2f2788ba1e41591`
- `0x4c86576fd753ec546f8a185c1e417754e5fe42eafae199331653315da694a751`

Useful observed shape:

- Both used Morpho Blue flash liquidity and a custom bot proxy/implementation
  path.
- Both routed through aggregator/DEX components, including LI.FI/OKX-style
  approval or router paths, Uniswap V4/V3, and Native RFQ components.
- Both paid zero priority fee in block `25256120`; effective gas price matched
  the `0.309883223` gwei base fee.
- Follow-up trace review of
  `0x4c86576fd753ec546f8a185c1e417754e5fe42eafae199331653315da694a751`
  found a direct `0.081815492829 ETH` payment to Titan Builder, so the useful
  lesson is zero priority fee with direct builder payment, not zero builder
  incentive.
- Receipt/log evidence suggests the smaller-gas tx captured materially more
  stablecoin profit with much less gas, making it a better reference for
  execution-shape comparison than the larger multi-leg tx.
- Native-specific trace review shows both txs used the same successful
  Native PMM leg:
  - `0x4c86576fd753ec546f8a185c1e417754e5fe42eafae199331653315da694a751`:
    `118.41897422 WETH -> NativePmmAdapterV3 -> Native CreditVault ->
    179,005.588946 USDT`.
  - `0x36f8a3090efdd0b9b9e5d1d8293c365e95f021926058127ac2f2788ba1e41591`:
    `122.80005708 WETH -> NativePmmAdapterV3 -> Native CreditVault ->
    185,642.103285 USDT`.
- This aligns with Native's official credit-based PMM model: market makers can
  execute swaps using Native Credit Pool inventory, so the CreditVault should be
  treated as the actual inventory source/sink, not incidental routing noise.
- A third external tx
  `0xb5ae8be5c941a65fa84d04c1b6769c3b78125bd1333b08580225057395e67167`
  is a compact reverse-direction reference:
  `USDC -> Native CreditVault -> WETH -> Uniswap V3 USDC/WETH -> USDC`.
  It used `287,869.289034 USDC` to buy `142.77602080 WETH` through Native,
  then sold `142.69044608 WETH` on Uniswap V3 for `287,854.607743 USDC`.
  This is closer to the native-vs-Uni arbitrage line than the larger
  multi-stablecoin PSM examples.

## Open Questions

- Which provider combination is currently preferred?
- Which exact aggregator contract/executor path is considered production-like?
- What diagnostics are available for missed aggregator submissions?
- Should our aggregator path support broader multi-leg stable routing, or stay
  scoped to simple USDC -> WETH -> Native until inclusion and revert behavior
  are better understood?

## Planned Independent Multi-Leg Morpho/Native Line

As of 2026-06-08, the user wants to explore a new isolated strategy inspired by
external successful multi-leg transactions. This should not mutate the current
live callback router, curve router, or aggregator strategy.

Desired properties:

- Morpho flash liquidity.
- Optional pre-funded working capital and end-of-transaction sweeps back to a
  profit receiver.
- Multi-token profit accounting instead of requiring profit in exactly one
  token.
- Native PMM/CreditVault as an important final depth/pricing outlet.
- Candidate venues include LI.FI Diamond, DexAggregator/DexAggregatorCore,
  Uniswap V3, Uniswap V4 PoolManager, LitePSM/Sky PSM, DAI, WETH, USDC, and
  USDT.

Initial implementation should prioritize shadow detection, fork tests, and
dry-run calldata simulation before any live submission path.

Detector scope should start with finite templates rather than a universal route
search:

- Template A: `USDT/USDC -> LI.FI/DexAggregator -> USDC/DAI via PSM ->
  DAI/WETH -> Native WETH/USDT`.
- Template B: `USDC -> Native/CreditVault -> WETH -> Uniswap V3/V4 -> USDC`.

Rationale: these two shapes are directly supported by analyzed external
successful txs and bound the hard problems first: quote freshness, calldata
construction, fork simulation, multi-token accounting, Native inventory use, and
builder-payment profitability.

The scope can be richer than two hard-coded routes: implementation may treat
these as template families and allow online research to fill in venue interfaces,
contract addresses, quoting APIs, fee tiers, route variants, and split
possibilities. The guardrail is that Native remains a required major pricing or
depth leg and the first detector should still avoid unconstrained graph search
across arbitrary tokens and venues.

### Status update (2026-06-08): line implemented as shadow/fork framework

This planned line now exists as an **independent** set of files and has its own
strategy note: `docs/strategies/multileg-morpho-native.md`. It does not modify
this aggregator line or any live process.

- Contract: `contracts/src/MultiLegMorphoNativeArb.sol` (generic Morpho flash
  `RouteStep[]` executor; Native is a required leg; multi-token profit basket;
  bounded direct builder payment; allowlists; no delegatecall).
- Detector: `optimizer/multileg_morpho_native_detector.py` (Template Family A/B,
  offline synthetic + live adapter scaffolding, CSV/JSONL diagnostics).
- Executor: `executor/multileg_morpho_native_executor.py` (dry-run/fork
  simulator; live submit double-gated and unwired).
- Tests: `contracts/test/MultiLegMorphoNativeArb.t.sol` (mock safety suite).

Durable insight reinforced by building it: the Native PMM/CreditVault leg is
priced for shadow from the read-only `feeds/native_rfq.py` orderbook, but its
*executable* calldata must come from `/firm-quote` at submit time (TTL ~15s),
so the multi-leg quote-freshness budget is dominated by the Native leg — the
same staleness lever already flagged for the callback router.

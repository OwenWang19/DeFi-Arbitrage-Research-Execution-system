# Strategy: Morpho Native UniV3 WETH/USDC

Status: **mainnet deployed; live watchdog running.**

Owner line: independent. Do not touch callback router, callback curve router,
multi-leg Morpho Native, or aggregator live strategies when working on this
line unless the user explicitly asks.

## Purpose

This line replaces the incorrect Morpho Native OKX WETH/USDC implementation
with the intended direct Uniswap V3 pool execution path.

Local Native orderbook plus the two configured Uniswap V3 WETH/USDC pools are
used for sizing. The executable route is built from a Native firm quote and
direct Uniswap V3 pool `swap` legs, not OKX/DexAggregator calldata.

## Paths

**WETH-borrow path**

```
borrow WETH from Morpho
  -> execute locked Native firm quote: WETH -> USDC
  -> swap USDC -> WETH across one or both configured Uni V3 WETH/USDC pools
  -> repay WETH; keep WETH profit after gas/bribe gate
```

**USDC-borrow path**

```
borrow USDC from Morpho
  -> execute locked Native firm quote: USDC -> WETH
  -> swap WETH -> USDC across one or both configured Uni V3 WETH/USDC pools
  -> repay USDC; keep USDC profit after gas/bribe gate
```

## Core Files

- `contracts/src/MorphoNativeUniV3WethUsdcArb.sol`
- `contracts/script/DeployMorphoNativeUniV3WethUsdc.s.sol`
- `morpho_native_univ3_weth_usdc_monitor.py`
- `optimizer/morpho_native_univ3_weth_usdc_calculator.py`
- `executor/morpho_native_univ3_weth_usdc_executor.py`
- Settings prefix: `MORPHO_NATIVE_UNIV3_*`

The incorrect OKX executor source
`contracts/src/MorphoNativeOkxWethUsdcArb.sol` was deleted on 2026-06-11 after
this Uni V3 line compiled and dry-smoked.

## Execution Guards

- Contract owner-only entrypoint.
- Explicit Native router allowlist.
- Explicit Uni V3 pool allowlist for the two WETH/USDC pools.
- Direction is fixed to WETH/USDC only.
- `deadline` gates stale Native firm quotes.
- `minNativeAmountOut` checks the locked Native firm-quote output.
- `minUniAmountOut` checks the aggregate Uni V3 output.
- `minProfit` is set to cover screen-estimated gas, direct coinbase bribe, and
  desired live profit in the repayment/profit token.
- Direct builder payment is `coinbaseBribeWei` after the Morpho callback
  returns.

## Sizing

Each multiplier recomputes its own two-pool Uni V3 route. Do not reuse the
`1x` pool allocation for `0.9x`, `0.8x`, or `0.6x`; concentrated liquidity makes
the best split size-dependent.

The monitor separates:

- `--screen-gas-units` for off-chain profit screening.
- `--tx-gas-limit` for the actual transaction gas limit.

## Verification

Completed on 2026-06-11:

- `forge build` full project compile passed after deleting the incorrect OKX
  contract source.
- Python compile passed for the new monitor, calculator, executor, and settings.
- One no-submit/no-simulation smoke ran Native firm quote plus Uni V3 two-pool
  routing. The checked sample produced four exact multiplier evaluations
  (`1,0.9,0.8,0.6`), each recomputing its own Uni route.
- Mainnet deployment succeeded at
  `0xffcCBa7649FbAe29C1E1AD3d4d0F3e6C2F75904d`.
- Deployment transaction:
  `0xbfc3cf64cad51b549dc14af12f517a7a58e59f76d7274e84b0301e7dd4d5d2f6`.
- The deploy script allowlisted the two configured Uni V3 WETH/USDC pools:
  `0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640` and
  `0xE0554a476A092703abdB3Ef35c80e0D76d32939F`.
- Native V3 router allowlist transaction succeeded:
  `0xc55b86bb97043f64304b6cd58f753cf28d2acd953c864f857f8092bcadfab1ed`.
- A deployed-contract smoke reached `eth_call`; the checked negative sample
  reverted with `InsufficientUniOutput` because zero Uni slippage was too tight
  by `0.000007 USDC`. Live was therefore started with `--uni-slippage-bps 1`,
  while `minProfit` remains the hard loss guard.

## Current Live Run

Session: `morpho_native_univ3_weth_usdc_live`.

Started on 2026-06-11 18:50 +08 under `caffeinate`.

Current parameters:

- `--submit`
- `--simulate both`
- `--pre-block-seconds 6`
- `--priority-fee-gwei 1`
- `MORPHO_NATIVE_UNIV3_BRIBE_SHARE=0.60`
- `MAX_FIRM_QUOTE_AGE_MS=30000`
- `--screen-gas-units 450000`
- `--tx-gas-limit 650000`
- `--multipliers 1,0.9,0.8,0.6`
- `--same-nonce-size-variants`
- `--skip-bundle-sim`
- `--uni-slippage-bps 1`
- `--min-sim-profit 0`
- `--min-live-profit 0`
- `--full-refresh-seconds 120`

Current data locations:

- Submit/opportunity CSV:
  `reports/morpho_native_univ3_weth_usdc_live_pre6_bribe60_skipsim_variants_1_09_08_06_fullrefresh120_20260612_140509.csv`
- Verbose live log:
  `logs/morpho_native_univ3_weth_usdc_live_pre6_bribe60_skipsim_variants_1_09_08_06_fullrefresh120_20260612_140509.log`
- Monitor latest symlink:
  `logs/morpho_native_univ3_weth_usdc_monitor_latest.log`

Data-retention note:

- The CSV contains the durable analysis surface: exact candidates that reached
  eth_call/submission accounting, including `not_submitted`, `missed`, and
  `included` rows.
- Submit rows are the highest-value long-term records. They can be identified
  by non-empty `tx_hash` or `submit_status` of `included` / `missed`.
- The verbose log records every base/exact/no-exact cycle and grows much
  faster. Keep recent log windows for debugging, but use the CSV plus chain
  receipts for routine profit and inclusion answers.
- Avoid broad full-directory scans over `diagnostics/` for normal Morpho UniV3
  questions; use diagnostics only for targeted replay or cross-strategy
  investigations.

Pool state refresh behavior:

- Startup calls `uni.initialize()` / full state fetch.
- Each hot cycle calls `uni.refresh_light_state()` for slot0/current tick/active
  liquidity.
- A background task calls
  `uni.refresh_full_state(reason="morpho-univ3-periodic")` every 120 seconds to
  refresh initialized ticks and liquidityNet.

Initial observed cycles generated one base candidate and four exact variants
per cycle. The first checked variants were all net negative, so no eth_call,
Flashbots simulation, private submit, inclusion, or miss fired.

At 2026-06-11 19:31 +08, this live watchdog was restarted with
`--skip-bundle-sim`. The current execution gate is now:

```
firm quote -> mainnet eth_call -> same-nonce private submit
```

Flashbots bundle simulation is skipped for this line after `eth_call` succeeds.
The submit fanout still uses the configured Flashbots-like relay set plus
bloXroute. This matches the callback router's current lower-latency posture.

At 2026-06-12 11:36 +08, the live watchdog was restarted with explicit
`--full-refresh-seconds 120`; the new CSV/log label includes `fullrefresh120`.

At 2026-06-12 14:05 +08, the live watchdog was restarted from
`--pre-block-seconds 4` to `--pre-block-seconds 6` after missed-bundle
diagnostics showed most submits were landing after the target block timestamp.
Other live parameters were preserved, including `--skip-bundle-sim`,
same-nonce variants, bribe share `0.60`, priority fee `1 gwei`, and
`--full-refresh-seconds 120`.

At 2026-06-14 00:05:47 +08, this line produced its first
receipt-confirmed profitable inclusion:
`0x1b444dbde4b15d535f068f03de7cb75790edd49d9b2bfe194c5dab03a96de1cf`.
The included path was `borrow_usdc_buy_native_sell_uni`, multiplier `1.0`,
with two Uni V3 WETH/USDC sell legs. The contract event reported
`7.679850 USDC` token profit and `0.002386789263256107 ETH` direct coinbase
bribe; receipt gas used was `422015`, so realized net was roughly
`2.85-2.87 USDC` after bribe and gas at contemporaneous WETH/USDC prices.

At 2026-06-15 17:25 +08, this line produced another receipt-confirmed
profitable inclusion:
`0x8a50d2ebd692f7542b81663b0fe3657345880b7c5097308ba7696618f02f88e7`.
The included path was again `borrow_usdc_buy_native_sell_uni`, multiplier
`1.0`, with flash size `20534.092697 USDC`, Native output about `12 WETH`, and
two Uni V3 sell legs. The contract event reported `1.641714 USDC` token profit
and `0.000273256285271424 ETH` direct coinbase bribe; receipt gas used was
`404905`, and CSV estimated net after gas and bribe was about `0.31193 USDC`.

Overnight 2026-06-15/16, this line produced two more receipt-confirmed
profitable inclusions:

- `0x68a15e03b2acf8179857049945d79f1b5f290fd3fb4e5102072964a58295f030`
  at block `25323904`, multiplier `0.8`, flash size
  `29409.12154632421 USDC`, event profit `10.169470 USDC`, actual gas
  `1.489459 USDC`, bribe `4.725961 USDC`, actual net about
  `3.954050 USDC`.
- `0x7295d643e0e8de59aa4923914a3728d9421b5c1118c6f9d200e66031b480cc13`
  at block `25324273`, multiplier `1.0`, flash size
  `45715.35577887629 USDC`, event profit `27.019842 USDC`, actual gas
  `1.061151 USDC`, bribe `15.325398 USDC`, actual net about
  `10.633293 USDC`.

As of the 2026-06-17 lifetime realized-profit scan, this contract has `8`
receipt/event-confirmed included arbitrages since deployment. Using contract
events for gross token profit, actual receipt gas, transaction `value` as the
actual direct coinbase bribe, and per-block Uniswap V3 WETH/USDC pricing for
ETH costs, total realized stable net is about `25.922106 USDC`. Detailed rows
are in `reports/contract_lifetime_profit_actual_net_v3_20260617.csv`.

The 2026-06-18 refreshed cross-strategy report adds one overnight included tx:
`0x942d1ea133af5a53f62734a6b2c76df68679a7658579629868e9de5000095055`.
In that report's realized-profit convention, this line now has `9` included
transactions, gross `93.67 USD`, net `35.67 USD`, and total WETH size
`128.81`.

## Not Yet Done

- Add separate WETH and USDC desired-net thresholds; the current monitor uses
  one numeric `--min-live-profit` for both profit tokens.
- Add Morpho missed debug traces similar to callback router, so missed submits
  can be classified by target-1 / target / target+1 state instead of only by
  CSV status and receipt absence.

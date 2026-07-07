# Strategy: Morpho Native OKX WETH/USDC

Status: **mainnet contract deployed historically; live watchdog stopped; local
Solidity source deleted from the active repo.**

Owner line: independent. Do not touch callback router, callback curve router,
multi-leg Morpho Native, or aggregator live strategies when working on this
line unless the user explicitly asks.

## Purpose

This line replaces the old Aave-style flashloan experiment with a focused
Morpho Blue flash-liquidity strategy around Native RFQ and OKX aggregator
calldata for WETH/USDC only.

Local Uniswap V3 WETH/USDC pools are used as a sizing signal, not as the final
on-chain execution venue. The executable route is always built from a Native
firm quote and an OKX exact-swap calldata response.

## Paths

**WETH-borrow path**

```
borrow WETH from Morpho
  -> execute locked Native firm quote: WETH -> USDC
  -> execute OKX exact-in swap: USDC -> WETH
  -> repay WETH; keep WETH profit after gas/bribe gate
```

**USDC-borrow path**

```
borrow USDC from Morpho
  -> execute locked Native firm quote: USDC -> WETH
  -> execute OKX exact-in swap: WETH -> USDC
  -> repay USDC; keep USDC profit after gas/bribe gate
```

## Core Files

- `contracts/src/MorphoNativeOkxWethUsdcArb.sol`
- `morpho_native_okx_weth_usdc_monitor.py`
- `optimizer/morpho_native_okx_weth_usdc_calculator.py`
- `executor/morpho_native_okx_weth_usdc_executor.py`
- Settings prefix: `MORPHO_NATIVE_OKX_*`

`contracts/src/MorphoNativeOkxWethUsdcArb.sol` was deleted on 2026-06-11 after
the corrected Native + direct Uni V3 WETH/USDC line compiled and dry-smoked.
The deployed historical OKX contract remains on-chain, but this is no longer
an active local contract path.

The old `NativeUniFlashLoanArb` Aave Solidity line was removed after this
dedicated contract compiled. Legacy `ArbitrageBot.sol` remains because it is a
separate historical proof/assignment contract with its own tests.

## Execution Guards

- Contract owner-only entrypoint.
- Explicit Native router allowlist.
- Explicit OKX router and OKX approval-spender allowlists.
- Direction is fixed to WETH/USDC only.
- `deadline` gates stale Native firm quotes.
- `minOkxAmountOut` checks the final OKX output against the executable quote.
- `minProfit` is set to cover estimated gas, direct coinbase bribe, and desired
  live profit in the actual repayment/profit token.
- Direct builder payment is `coinbaseBribeWei` after the Morpho callback
  returns.
- With `--same-nonce-size-variants`, profitable multiplier variants are signed
  with the same pending nonce and submitted concurrently as separate one-tx
  bundles through the existing Flashbots relay set plus bloXroute.

## Current Deployment

Mainnet contract:

```
0x62c35D40F5Dd1150FE2Af3A8bc5EE277698f8d5b
```

Deployment tx:

```
0xdbfab63cfd8151254173ba79debb12e7fb648e62d09f0d8d1e12b60025b45d63
```

Owner/deployer:

```
0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45
```

Allowlisted after deployment:

- Native V3 router:
  `0xa540ec8C73322200d68E1B86c471A5C850854f22`
- OKX router:
  `0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183`
- OKX approval spender:
  `0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f`

For the running live session, OKX `excludePoolAddresses` is set in the process
environment to exclude Native V3, Native V4, Native CreditVault, and Native
Bridge:

- `0xa540ec8C73322200d68E1B86c471A5C850854f22`
- `0x8a2ddc0461Fcf96F81a05529Bed540d4f1eb2a00`
- `0xe3D41d19564922C9952f692C5Dd0563030f5f2EF`
- `0xceBFC5dFBD5CE21694fe2ACefa63aD6f828831d2`

## Last Live Run

Session: `morpho_native_okx_weth_usdc_live`.

Last parameters before the session was stopped on 2026-06-11 17:11 +08:

- `--submit`
- `--simulate both`
- `--pre-block-seconds 4`
- `--priority-fee-gwei 1`
- `MORPHO_NATIVE_OKX_BRIBE_SHARE=0.85`
- `MORPHO_NATIVE_OKX_GAS_LIMIT=300000`
- `MAX_FIRM_QUOTE_AGE_MS=30000`
- `OKX_DISABLE_RFQ=false`
- `--multipliers 1,0.9,0.8,0.6`
- `--same-nonce-size-variants`
- `--min-sim-profit 0`
- `--min-live-profit 0`

The first two live starts used more multipliers (`1,1.1,1.25,1.5,1.75,2,2.25`
and then `1,1.1,1.25`) but hit OKX HTTP 429 pressure. The live watchdog was
therefore reduced to a single multiplier per block so it can run beside the
existing multi-leg OKX hot loop without immediately exhausting OKX request
budget. Early observed exact samples were net negative and did not submit.
Before the bribe85 restart, the single-multiplier run observed 31 cycles, 29
exact Native+OKX evaluations, 4 OKX 429s, zero submits, and zero inclusions.
Best observed exact net was about `-0.7672 USDC`, so the bribe change had no
immediate submit effect because all opportunities remained below zero. On
2026-06-11 16:52 +08, the monitor was changed to support same-nonce variant
submission and restarted with multipliers `1,0.9,0.8,0.6`; first observed
four-variant cycles stayed net-negative and showed OKX 429 pressure on later
variants. At 2026-06-11 17:11 +08, this live watchdog was stopped because the
intended next Morpho WETH/USDC line should use Native + Uni V3 pool execution
instead of OKX aggregator execution.

Gas modeling note: prefilter/exact profit currently uses
`MORPHO_NATIVE_OKX_GAS_LIMIT=300000` as the gas-unit estimate, and the same
setting is also used as the transaction gas limit. If a candidate passes
`min-sim-profit`, the monitor enters the eth_call stage; `executor.eth_call()`
then runs `eth_call` and `estimate_gas`, recording the result as
`eth_call_gas_estimate` before building/simulating the private bundle. So far
live candidates have stayed net negative and have not reached that estimate-gas
stage.

## Verification History

On 2026-06-11, before the source was removed, `forge build --contracts
contracts/src/MorphoNativeOkxWethUsdcArb.sol` succeeded. Python compile checks
also passed for the monitor, calculator, and executor. After the corrected
Native + direct Uni V3 line was implemented, the OKX Solidity source and stale
Foundry artifact were deleted to avoid confusing it with the active path.

A one-cycle dry smoke with no simulation/submission initialized the two
configured WETH/USDC Uniswap V3 pools, found a USDC-borrow base candidate, and
completed Native firm quote plus OKX exact evaluation. The sampled candidate
was net negative, so no transaction was built for submission.

## Open Items

- This line is historical. Prefer the Native + direct Uni V3 WETH/USDC Morpho
  line for new work unless the user explicitly reopens OKX execution.
- Consider separate minimum live-profit thresholds for WETH and USDC, because
  the current monitor uses one numeric flag for both profit tokens.
- Implement multiplier rotation or OKX quote budgeting so the intended full
  multiplier grid can run without hitting OKX 429 while other OKX strategies
  are active.

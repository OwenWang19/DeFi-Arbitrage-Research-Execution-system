# Strategy: Callback Multi-Pool Router

## Purpose

This is the main callback router strategy for same quote-token WETH/USDC and
WETH/USDT opportunities.

The strategy buys WETH from Native via per-leg firm quote calldata during
Uniswap V3 swap callbacks, then sells/splits WETH across multiple Uniswap V3
pools for the same quote token.

## Core Files

- Monitor: `callback_router_monitor.py`
- Executor: `executor/callback_router_executor.py`
- Detector: `optimizer/callback_router_detector.py`
- Profit calculator: `optimizer/callback_router_profit_calculator.py`
- Flashbots/relay client: `executor/flashbots_client.py`
- Contract: `contracts/src/NativeRouterCallbackArb.sol`
- Native quote feed: `feeds/native_rfq.py`

## Contract

Current router contract observed:

- `0x5017377b172462c53f135e8A59DF45b19Fc94618`

Contract behavior summary:

- `executeRouterCallbackArb` checks `msg.value`.
- For each leg, it calls Uniswap V3 `pool.swap`.
- In `uniswapV3SwapCallback`, it calls Native router with that leg's
  `nativeData`.
- If the Native router call fails, the contract reverts with
  `NativeCallFailed`.
- After all legs, it checks quote-token profit against `minProfit`.
- Coinbase bribe is paid only after the profit check passes.

## Current Live Shape

As of 2026-06-11 10:09 +08, observed current router live process:

- Submit mode.
- Same-nonce size variants enabled.
- Same-nonce variant submit mode: simultaneous separate one-tx bundles sharing
  the same nonce.
- Size multipliers: `1,0.8,0.6,0.5`.
- Bribe share: `0.60`.
- Priority fee: `1 gwei`.
- Screen cost gas units: `450000`.
- Skip bundle simulation enabled.
- bloXroute trace delay: `660s`.
- bloXroute trace max per run: `20`.

This is a day-long bribe60 experiment after the prior bribe80 / priority fee 1
run produced included transactions. Re-check `ps aux` and latest logs before
relying on these values.

## Key Findings

Included historical transactions:

- `0x1e7c35f47eae368f25a5657b7e5510dcb33715d57ea5436c971ab3493cca187b`
- `0xee475e89d7952fd0997b94679173668c48471a3e1fb09c00bce6f134460197c1`
- `0x5d3c76b6d8e75bf86740a3fb1efcf22d7422adf8c79ef8344df2b7152c84d6e4`
- `0x4b3815a0f84ac7cb077a67dc75978cffbeedb89cd4093c131e11874ac7e1a12e`

For these included transactions, local logs showed roughly 2-3 seconds from the
executable firm quote/calldata proxy (`ROUTER ETH_CALL OK`) to target block
seen.

Recent NativeCallFailed-proxy samples had much longer quote-to-target-block
times, with median `last ETH_CALL OK -> target block seen` around 10.8 seconds.

Working hypothesis:

- Native firm quote freshness is a major limiter.
- Quote/calldata becoming stale before target-block execution causes many
  target-block reverts.
- Failed-submit transfer traces add a more specific mechanism: recent Native
  calldata contains an `amountOutMinimum` about `100 bps` below the buyer WETH
  amount. The router callback owes Uniswap the exact buyer WETH amount. If
  Native returns only an amount between `amountOutMinimum` and the exact WETH
  owed, the Native leg can partially progress in trace but the callback still
  cannot repay Uniswap and will not be included.

## Failure Classes

NativeCallFailed proxy:

- `simBlock = targetBlock`
- `gasUsed < 350k`
- Bribe trace usually absent because execution failed before the bribe path.

Mid-execution revert proxy:

- Roughly `350k-450k` gas in target-block replay, depending on route shape.
- Often indicates one or more legs progressed before a later failure.

InsufficientProfit:

- All route execution may complete, but final profit is below `minProfit`.

## Operational Notes

- Same-nonce size variants submit multiple one-transaction bundles with the same
  nonce.
- Current live router submits same-nonce size variants simultaneously rather
  than as staged fallback. A post-target fallback is not possible for the same
  block because a miss is only observable after that block has passed.
- Do not use a shared replacement UUID for variants unless intentionally
  replacing old bundles.
- Native's public firm-quote guide frames the returned router calldata as a
  committed executable quote. In included samples decoded so far, Native filled
  exactly at the signed amount; small realized-profit drift came from Uniswap
  output, not Native amount slippage.
- Do not generalize included-fill behavior to failed submits. For missed
  submits, decode and compare Native `buyerTokenAmount` and
  `amountOutMinimum`; recent failed samples used `amountOutMinimum` around
  `-100 bps`, which is incompatible with exact WETH repayment unless the
  actual Native fill still equals the buyer amount.
- When debugging future `NativeCallFailed` or target-block reverts, persist raw
  Native response fields such as `amountOutMinimum`, `source`, `multiHop`,
  `fallbackSwapDataArray`, `deadlineTimestamp`, and calldata offsets. These
  fields can separate stale/invalid firm quote behavior from AMM-side price
  movement.
- Native V4 testing was retired on 2026-06-11. The callback router should use
  Native firm-quote default/V3 behavior and should not pass an explicit
  firm-quote `version` parameter. The temporary V3/V4 compare helper and
  monitor-side shadow CLI were removed.
- The retired V3/V4 shadow evidence did not justify switching live: profitable
  included router raw bundles reconciled on 2026-06-11 used Native V3, and
  paired shadow rows showed V4 usually equal on quoted WETH output but sometimes
  lower net because of higher gas estimates. Treat V4 as closed unless a new
  explicit experiment is opened.
- On 2026-06-12, the bribe60/pre5.5/prio1 same-nonce live run produced two
  receipt-confirmed included transactions. In that run, CSV `included` rows can
  overcount same-target variants because receipt polling may mark more than one
  row; direct transaction receipts are the source of truth for actual inclusion.
- On 2026-06-15, the bribe60/pre5.5/prio1 same-nonce live run produced another
  receipt-confirmed included transaction:
  `0xabd30e4bd4839949da406df97d2d5acbe611c5cb59b76238d62b70d6a430e890`.
  The WETH/USDT size was `13.50031545346173 WETH`, contract event profit was
  `2.206597 USDT`, direct coinbase bribe was `0.000463171602407302 ETH`, and
  CSV estimated net after gas and bribe was about `0.53038 USDT`.
- Overnight 2026-06-15/16, the same bribe60/pre5.5/prio1 live run produced
  four more receipt-confirmed WETH/USDC inclusions:
  `0x735f8e96434dbbf8a481e74635c39456a064d5b768fc8bff6103622c9fd9547d`,
  `0x1bde4d51ae628796cef017d4b7d485992acff854b97a97b513f599f956ee82bb`,
  `0xf91d3a65c2ecdb2e94688bc850d230d76367d4bd975f8ab780faf94c2406d407`,
  and `0xc6b710afcd4b0198e6fea57865cfb85b4bbc3cfc85d697c663d72c748f8bfbdf`.
  Receipt/event actual wallet-net estimates were about `3.001077`,
  `1.963118`, `3.327387`, and `0.925567 USDC` respectively.
- On 2026-06-16 08:25 +08, the same bribe60/pre5.5/prio1 live run produced
  another receipt-confirmed WETH/USDC inclusion:
  `0x2cd60f704267b4deb9aeb02d4430b2d8e73999e606e0f9b7980e65f5d77df705`.
  The size was `17.749980527636623 WETH`, contract event profit was
  `3.831126 USDC`, actual gas was `427575` at `1.058498139 gwei`, direct
  coinbase bribe was `0.000967110010865098 ETH` / about `1.734763 USDC`, and
  receipt/event actual wallet-net was about `1.284529 USDC`.
- If changing pre-block timing, log quote-to-block timing after new submits.
- If changing size variants, compare NativeCallFailed rate by size.
- If changing bribe share, distinguish builder competition from target-block
  revert. Raising bribe does not fix stale Native calldata.
- As of the 2026-06-17 lifetime realized-profit scan, this contract has
  `17` receipt/event-confirmed included arbitrages since deployment. Using
  contract events for gross token profit, actual receipt gas, transaction
  `value` as actual coinbase bribe for these ERC20 Native paths, and
  per-block Uniswap V3 WETH/USDC pricing for ETH costs, total realized stable
  net is about `48.015953 USD` (`46.577910 USDC` + `1.438043 USDT`). Detailed
  rows are in `reports/contract_lifetime_profit_actual_net_v3_20260617.csv`.
- The 2026-06-18 refreshed cross-strategy report now includes `21` callback
  router transactions for this contract. Two newly added overnight txs are
  `0x71debdd7c0dcc6d27599fbca898c98182017cbd1a99015f67941e831a5dec616` and
  `0x2d5be4179825ba09e51598c5cb9564db3c5c79067c5a3ee95ab52d64248a8d1e`.
  In the report's realized-profit convention, this strategy totals gross
  `199.68 USD`, net `68.52 USD`, and WETH size `363.26`.

## Open Improvements

- Decode or expose the underlying Native router revert reason instead of only
  `NativeCallFailed`.
- Investigate whether Native calldata can safely set `amountOutMinimum` equal
  to the exact WETH amount owed to Uniswap, using the API-provided offset or a
  Native-supported parameter, so stale/soft-filled quotes revert before the
  callback depends on underfilled WETH.
- Revisit Native firm quote request params such as expiry or slippage.
- Measure whether pre-block timing closer to target improves Native quote
  survival without losing builder visibility.
- Compare best-size-only vs same-nonce size variants on included rate, stale
  rate, and target-block revert classes.

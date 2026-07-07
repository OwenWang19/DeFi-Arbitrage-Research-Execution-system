# Experiment Log

Use this file for timestamped changes that affect later judgment, live trading
behavior, code safety, or experiment conclusions.

Keep entries short. Do not log routine `tail`, `ps`, or exploratory commands
unless they changed the conclusion.

## 2026-07-07 22:08 +08 - Public GitHub Snapshot Preparation

- Prepared the project for publication to
  `OwenWang19/DeFi-Arbitrage-Research-Execution-system` as a clean public
  snapshot rather than pushing the existing local Git history. The local
  history contains old secret-bearing documentation, so publishing must use a
  fresh no-history snapshot.
- Expanded `.gitignore` to exclude environment files, local agent/editor state,
  generated logs/reports/diagnostics/traces, build caches, the Claude-owned
  isolated folder, and the third-party whitepaper PDF.
- Added a public `README.md` summarizing the research/execution architecture,
  strategy families, Ethereum mainnet realized-profit totals, and the no-secrets
  publishing boundary.
- Re-checked the current public-file set for common private-key/API-key/token
  patterns. Current publishable files contain environment variable names,
  placeholders, public contract addresses, and public transaction hashes only;
  `.env`, `.env.local`, raw logs, diagnostics, reports, and calldata dumps are
  excluded from the public snapshot.
- No live processes were started, stopped, or restarted, and no live trading
  parameters were changed.

## 2026-06-18 16:20 +08 - Self-Developed Screen Gas Lowered To 800k

- On user request, restarted only the independent
  `multileg_selfdev_router_live` session with
  `SELF_DEVELOPED_ROUTER_SCREEN_GAS_UNITS=800000`. Other live sessions
  (`callback_router_live_pre55`, `morpho_native_univ3_weth_usdc_live`, and
  `multileg_hot_live_submit`) were left running.
- Current self-developed live log:
  `logs/multileg_selfdev_router_live_pre55_bribe80_twocall_screen800k_gas101_prio1_outslip20_savecalldata_20260618_162013.log`.
  Startup confirmed `pre_target=5.50s`; first observed round after restart was
  target `25343215`, `status=no_firm_quote_below_threshold`, elapsed `809ms`.
- Unchanged protections and parameters: contract
  `0x713710Eca11FBd5a1929AEE579ABcDf7071dcd39`, from/profit receiver
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`, bribe share `0.80`, priority
  fee `1 gwei`, gas multiplier `1.15`, tx gas limit `1200000`, min live profit
  `0.5 USDC`, output slippage `20 bps`, full refresh `120s`, failed-eth-call
  full calldata diagnostics, first `eth_call`, `estimateGas`, strict
  minProfitDelta rebuild, second `eth_call`, and private-submit gates.
- The earlier submitted/missed self-developed sample
  `diagnostics/multileg_selfdev_shadow_loop_20260618_140142_target25342522.json`
  used router output `67389.733856 USDC` for Native input
  `67357.391461 USDC` and WETH output `39.006702123821`. Router allocation was
  mostly direct Uni V3: `36.9 WETH` (`94.60%`) to `USDC/WETH 0.05%`
  `0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640` for `63750.090546 USDC`,
  `1.906702123821 WETH` (`4.89%`) to `USDC/WETH 0.01%`
  `0xE0554a476A092703abdB3Ef35c80e0D76d32939F` for `3294.113359 USDC`, and
  `0.2 WETH` (`0.51%`) to `DAI/WETH 0.05% -> LitePSM`
  `0x60594a405d53811d3BC4766596EFD80fd545A270` for about `345.529951 DAI/USDC`.
- The same target `25342522` sample passed both live `eth_call`s
  (`58.96ms` and `78.11ms`) and `estimate_gas=788785`, but it predates the
  full calldata persistence patch. Therefore the saved diagnostic does not
  support exact historical per-pool actual-vs-quote transfer tracing. From the
  strict BalanceCheck alone, aggregate router output had to be at least
  `67357.391461 + 23.717277 = 67381.108738 USDC`, versus quoted
  `67389.733856 USDC`, so aggregate execution drift was bounded to no worse
  than about `8.625118 USDC` below quote in the successful `eth_call` state.

## 2026-06-18 16:16 +08 - Self-Developed Screen Gas Evidence Check

- Checked targeted self-developed diagnostics for historical `estimate_gas`
  samples. Only one sample has reached `estimateGas` so far:
  `diagnostics/multileg_selfdev_shadow_loop_20260618_140142_target25342522.json`
  with `estimate_gas=788785`, status `submitted`, and three router legs.
- The same sample rebuilt the strict gate with `gas_multiplier=1.15`, producing
  `strict_plan.gas_units_for_min_profit=907103`. Therefore the current
  `SELF_DEVELOPED_ROUTER_SCREEN_GAS_UNITS=900000` is conservative versus raw
  estimateGas but close to the strict padded gas used before signing.
- With current bribe share `0.80`, the screen-gas overestimate affects the
  screen minDelta only through the unbribed `20%` residual because
  `minDelta = bribe_share * gross + (1 - bribe_share) * gas + margin` when
  post-gas profit is positive. Lowering screen gas toward `800k-850k` would make
  the first screen slightly less conservative, but the second eth_call strict
  gate should still use estimateGas plus multiplier before submit.

## 2026-06-18 16:09 +08 - Self-Developed Live Pre-Target 5.5s And Bribe 80%

- On user request, restarted only the independent
  `multileg_selfdev_router_live` session with
  `SELF_DEVELOPED_ROUTER_PRE_TARGET_SECONDS=5.5` and
  `SELF_DEVELOPED_ROUTER_BRIBE_SHARE=0.80`. Other live sessions
  (`callback_router_live_pre55`, `morpho_native_univ3_weth_usdc_live`, and
  `multileg_hot_live_submit`) were left running.
- Current self-developed live log:
  `logs/multileg_selfdev_router_live_pre55_bribe80_twocall_gas101_prio1_outslip20_savecalldata_20260618_160855.log`.
  Startup confirmed `pre_target=5.50s`; first observed round after restart was
  target `25343159`, `status=no_firm_quote_below_threshold`, elapsed `894ms`.
- Unchanged protections and parameters: contract
  `0x713710Eca11FBd5a1929AEE579ABcDf7071dcd39`, from/profit receiver
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`, priority fee `1 gwei`,
  screen gas `900000`, gas multiplier `1.15`, tx gas limit `1200000`, min live
  profit `0.5 USDC`, output slippage `20 bps`, full refresh `120s`, full
  calldata diagnostics for failed `eth_call`s, first `eth_call`, `estimateGas`,
  strict minProfitDelta rebuild, second `eth_call`, and private-submit gates.
  Planned bribe is now `80%` of post-screen-gas profit and remains part of
  `minProfitDelta = gas + planned bribe + margin`.

## 2026-06-18 16:03 +08 - Self-Developed EthCall Failure Calldata Persistence

- On user request, patched the self-developed router executor and live/one-shot
  submit paths so every `eth_call_1_failed` or `eth_call_2_failed` diagnostic
  now saves `calldata_diagnostics.execute_arb_call_tx.data` plus the complete
  `calldata_diagnostics.native_firm_quote.calldata`. The saved call object also
  includes `from`, `to`, `value`, and calldata byte length, so future
  target-block `debug_traceCall` can be constructed from the diagnostic file.
- Files changed:
  `executor/multileg_self_developed_router_executor.py`,
  `scripts/multileg_self_developed_router_shadow_loop.py`, and
  `scripts/multileg_self_developed_router_submit_once.py`.
  Validation passed:
  `/Users/wangjiashu/quant_env/bin/python -m py_compile ...` and
  `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_self_developed_router_executor`.
- Restarted only the independent `multileg_selfdev_router_live` session to load
  the patch. Other live sessions were not stopped or restarted. New log:
  `logs/multileg_selfdev_router_live_pre7_bribe70_twocall_gas101_prio1_outslip20_savecalldata_20260618_160245.log`.
  Parameters remain unchanged: bribe share `0.70`, pre-target `7s`,
  priority fee `1 gwei`, screen gas `900000`, gas multiplier `1.15`, tx gas
  limit `1200000`, min live profit `0.5 USDC`, and output slippage `20 bps`.
- Timing note from local diagnostics: normal `eth_call_1_failed` self-developed
  rounds have usually completed in `~0.8-1.5s`, with the `eth_call` RPC itself
  around `50-70ms`. The target `25342522` complete two-eth_call/private-submit
  path passed both `eth_call`s and submitted a private bundle, but was not
  included; its summary elapsed `13057ms` includes waiting for target-block
  inclusion and shows the full live path is time-sensitive under the current
  `pre_target=7s` schedule.

## 2026-06-18 15:56 +08 - Self-Developed DAI/WETH 0.01% Failure Decoded

- Decoded
  `diagnostics/multileg_selfdev_shadow_loop_20260618_133831_target25342408.json`.
  The first `eth_call` failed with selector `0x25335929`, matching
  `InsufficientLegOutput(address,uint256,uint256)`, for pool
  `0xC2e9F25Be6257c210d7Adf0D4Cd6E3E881ba25f8`
  (`DAI/WETH 0.01% -> LitePSM` virtual route).
- The failure is the Uni V3 `WETH -> DAI` leg output check, not LitePSM
  `DAI -> USDC`: actual DAI output was `2753.603811627077`, min DAI output
  was `2756.084514692347`, short `2.4807030652702458 DAI`
  (`~9.00 bps` vs min, `~28.98 bps` vs the modeled `2761.6077301526525 DAI`).
  The LitePSM call sits after all Uni legs and would emit
  `InsufficientPsmOutput` or `ExcessivePsmDaiSpent` if the PSM leg itself were
  the failing component.
- Exact historical `debug_traceCall` for this sample cannot be reconstructed
  from the current diagnostic because it stores only calldata length/selector
  summaries, not the full self-developed `executeArb` call object or full
  Native firm-quote calldata. Future self-developed traceability should save
  full calldata for positive `eth_call` failures before attempting target-block
  replay/trace.

## 2026-06-18 10:12 +08 - Self-Developed Router Output Slippage Raised To 20bps

- On user request, changed the independent self-developed router live line from
  `SELF_DEVELOPED_ROUTER_OUTPUT_SLIPPAGE_BPS=0` to `20` and continued live
  execution. This loosens per-UniV3-leg `minAmountOut` and aggregate
  `minTotalRouterUsdcOut`; it does not loosen the final BalanceCheck
  `minProfitDelta = gas + planned bribe + margin`.
- Added `SELF_DEVELOPED_ROUTER_OUTPUT_SLIPPAGE_BPS=20` to `.env.local` and
  restarted only `multileg_selfdev_router_live`. Other sessions
  (`callback_router_live_pre55`, `morpho_native_univ3_weth_usdc_live`, and
  `multileg_hot_live_submit`) were left running.
- New self-developed live log:
  `logs/multileg_selfdev_router_live_pre7_bribe70_twocall_gas101_prio1_outslip20_20260618_101126.log`.
  The watchdog command still uses contract
  `0x713710Eca11FBd5a1929AEE579ABcDf7071dcd39`, from/profit receiver
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`, `AGG_PRIVATE_KEY`, bribe share
  `0.70`, pre-target `7s`, screen gas `900000`, gas multiplier `1.15`, tx gas
  limit `1200000`, min live profit `0.5 USDC`, and private-submit gates.
- Checked executor/profit wallet before restart: ETH balance was
  `0.114964205772177101 ETH`, enough for the previously observed high-bribe
  call-value failures; USDC balance was `0`, which does not block Morpho flash
  execution. First post-restart diagnostics confirmed
  `screen_plan.output_slippage_bps=20`.

## 2026-06-18 07:41 +08 - Self-Developed Router Post-Deploy Profit Check

- Checked the independent `multileg_selfdev_router_live` session after the
  02:28 +08 deployment. The process is still running with contract
  `0x713710Eca11FBd5a1929AEE579ABcDf7071dcd39` and executor/profit receiver
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`.
- Latest self-developed live log contains no submit/included/missed markers.
  Targeted diagnostics since live start showed `801` files:
  `581` `not_profitable_after_screen_gas_bribe_margin`,
  `126` `eth_call_1_failed`, and `94` pre-deploy
  `positive_no_contract_no_eth_call`; `0` submit-like records and `0`
  final-pass records.
- Largest post-deploy firm-quote gross sample found was target `25339321`:
  gross `91.952350 USDC`, screen min delta `65.494869 USDC`, planned gas
  `2.094079 USDC`, planned bribe `62.900790 USDC`, margin `0.5 USDC`, but it
  failed the first `eth_call` and did not proceed to `estimateGas` or submit.
- On-chain self-developed contract USDC balance was `0`; executor/profit wallet
  USDC balance was about `197.250406`. Conclusion: no self-developed router
  transaction has been submitted or included since deployment, and no realized
  self-developed router profit has occurred in the checked window.

## 2026-06-18 09:50 +08 - Self-Developed Positive Gross Failure Breakdown

- Generated targeted post-deploy positive-gross reports without changing live
  processes:
  `diagnostics/multileg_selfdev_positive_gross_after_deploy_20260618_0950.csv`
  and
  `diagnostics/multileg_selfdev_positive_gross_after_deploy_20260618_0950_summary.json`.
- In the checked window, `538` self-developed samples had firm-quote gross
  profit above zero. None submitted. Status split:
  `404` `not_profitable_after_screen_gas_bribe_margin` and `134`
  `eth_call_1_failed`.
- `eth_call_1_failed` split: `96` `InsufficientLegOutput`, `26`
  `TokenCallFailed`, and `12` insufficient-ETH-for-call-value RPC errors. The
  insufficient-ETH errors hit some of the largest gross samples because the
  70% planned bribe made tx value exceed the executor wallet ETH balance at
  the time.
- `InsufficientLegOutput` was concentrated in `DAI/WETH 0.01%` via LitePSM
  (`63` samples), `USDC/WETH 0.05%` (`30` samples), and `USDC/WETH 0.01%`
  (`3` samples). USDC direct-pool shortfalls were tiny raw minOut differences
  (sub-milli-USDC), while DAI/WETH 0.01% shortfalls were materially larger
  (`~14 DAI` median, `~21 DAI` max), suggesting the current per-leg
  `minAmountOut` is too strict for live state drift and/or the DAI leg model
  needs a state/freshness/slippage buffer before submit.

## 2026-06-18 02:28 +08 - Self-Developed Router Deployed And Live-Gated

- After the forced extra shadow wait, stopped only the
  `multileg_selfdev_router_shadow` tmux session. Existing
  `callback_router_live_pre55`, `morpho_native_univ3_weth_usdc_live`, and
  `multileg_hot_live_submit` sessions were left running.
- Verified the deploy/broadcast wallet from `AGG_PRIVATE_KEY` is
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`, then broadcast
  `contracts/script/DeployMultiLegSelfDevelopedRouterArb.s.sol` on mainnet.
  New `MultiLegSelfDevelopedRouterArb` contract:
  `0x713710Eca11FBd5a1929AEE579ABcDf7071dcd39`; deploy tx:
  `0x935e4cc3e32cbd106cff8aa85812fdd26628606ebd851f314ba467c7bec8717d`.
- Post-deploy checks passed: `owner()` is
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`, the same address is an
  authorized executor, the observed Native router
  `0xa540ec8C73322200d68E1B86c471A5C850854f22` is allowlisted, the contract is
  unpaused, and the six v1 Uni V3 pools are allowlisted.
- Added public `.env.local` self-developed router config for contract,
  executor EOA, profit receiver, and private-key env name. No secret values
  were added.
- Started independent live session `multileg_selfdev_router_live` with
  `live_submit=True`, `pre_target_seconds=7`, `full_refresh_seconds=120`,
  `bribe_share=0.70`, priority fee `1 gwei`, screen gas `900000`,
  gas multiplier `1.15`, tx gas limit `1200000`, min live profit `0.5 USDC`,
  and explicit private-submit gates. It uses the strict path:
  screen `minProfitDelta = gas + planned bribe + margin`, first `eth_call`,
  `estimateGas`, rebuild strict `minProfitDelta`, second `eth_call`, then
  private submit only.
- First live attempt exposed a local handling bug: a contract custom-error
  revert from the first `eth_call` raised a Python traceback. Patched
  `executor/multileg_self_developed_router_executor.py`,
  `scripts/multileg_self_developed_router_shadow_loop.py`, and
  `scripts/multileg_self_developed_router_submit_once.py` so
  `eth_call`/`estimateGas` failures become diagnostic statuses
  (`eth_call_1_failed`, `estimate_gas_failed`, `eth_call_2_failed`) and never
  proceed to submit. `py_compile` passed for the patched files.
- Restarted only `multileg_selfdev_router_live` to load the patch. The patched
  live log reached `status=eth_call_1_failed` for target `25339059` and wrote
  `diagnostics/multileg_selfdev_shadow_loop_20260618_022742_target25339059.json`
  without crashing. That sample had gross `5.445723 USDC` and
  `minProfitDelta=4.917315 USDC`, composed of gas `2.017695`, planned bribe
  `2.399620`, and margin `0.5`; it was correctly rejected before
  `estimateGas`/submit because the first `eth_call` failed.

## 2026-06-16 23:06 +08 - Multi-Leg OKX Route Flow Decomposition

- Decomposed four detector-positive, final-`eth_call`-passed, missed multi-leg
  `NU` samples from 2026-06-16 after async missed tracing was added:
  `12:48 200k`, `20:37 250k`, `21:37 200k`, and `22:16 100k`.
- Generated diagnostic report:
  `diagnostics/multileg_okx_route_flow_top4_20260616.md`, using the candidate
  JSONL route metadata plus target-1 `debug_traceCall` ERC20 transfers. No live
  process, parameter, contract, or submit path changed.
- Result: OKX's WETH->USDC leg is not one concentrated direct pool. Across the
  four samples it repeatedly fans WETH through Uni V3/V4, LitePSM, WETH/USDT,
  WETH/DAI, WETH/WBTC, WETH/wstETH/Fluid-like legs, stable conversion routes,
  and then back to USDC. Key repeated venues/contracts include UniV4
  PoolManager, LitePSM USDC, Uni V3 USDC/WETH 5/30/1 bps-family pools, Uni V3
  WETH/USDT 5/30/1 bps-family pools, DAI/WETH pools, Curve Tricrypto, Fluid
  wrapper tokens, WBTC routes, and smaller stable conversion pools.
- Directional conclusion: bypassing OKX may still be worth exploring, but the
  first custom router should be a bounded reproduction of the dominant
  subgraph, not a single direct WETH/USDC pool swap. Start with Native
  USDC->WETH plus a hand-built split over direct Uni V3 WETH/USDC and
  WETH->USDT/DAI/WBTC paths with explicit LitePSM/UniV4/Curve/stable
  convergence, then compare against OKX quote/trace output.

## 2026-06-16 22:56 +08 - Multi-Leg OKX Handoff And Strict Profit-Gate Plan

- Recorded the current multi-leg Native + OKX aggregator handoff for future
  work. The active live session remains `multileg_hot_live_submit`, running
  Native-first `NU` only over fixed USDC grid
  `50000,100000,150000,200000,250000,300000,400000,450000,500000`, OKX
  project lanes `p1,p2,p3`, `MULTILEG_AGG_SLIPPAGE_BPS=50`, detector floor
  slippage `0`, gas model `ETH=1900`, `gas_units=2000000`,
  `base_fee=1.5 gwei`, detector/submit priority `1 gwei`, bribe share `0.5`,
  and margin `0.5 USDC`.
- Lightweight verification matched the handoff examples: the
  `20260616_223149` `NU_grid_50000/100000/150000` submit summaries are
  `status=refused` with final `eth_call.ok=False`, while
  `diagnostics/multileg_hot_block_submit_20260616_124825_NU_grid_200000_summary.json`
  is `status=missed`, `eth_call.ok=True`, target `25327790`, tx
  `0x37cbb42c8c9e2a018424714aac9ae5ec78d1c5b997fd449a435ad399b63b304b`.
- Current conclusion: since async missed tracing was added, reviewed positives
  show private-submit attempts that either fail final mainnet `eth_call` or pass
  it and then miss inclusion; no included multi-leg tx has been observed in the
  reviewed summaries. Target-block trace failures are post-state diagnostics,
  not proof the tx would have failed if ordered at the top of the target block.
- Next implementation plan: do not change the Solidity contract; tighten the
  executor/submit construction so USDC `minProfitDelta` includes
  `margin + planned_bribe_usdc + estimated_gas_usdc`. Proposed flow is build
  old params, run `eth_call`/gas estimate, compute gas and builder-payment in
  USDC, patch/rebuild BalanceCheck with the stricter min delta, then require a
  final `eth_call` before signing and private submit.
- No code, live process, live parameter, or contract state changed in this
  handoff/documentation step.

## 2026-06-16 22:49 +08 - Stopped Multi-Leg Fork Anvil Session

- On user request, stopped tmux session `multileg_fork_anvil`, which was still
  running a local mainnet fork `anvil` on `127.0.0.1:8545`.
- Deleted its explicit log file `logs/multileg_fork_anvil.log`.
- Verified no `anvil` process remains and `multileg_hot_live_submit` is still
  running unchanged. No live trading parameters, submit gates, or contract code
  changed.

## 2026-06-16 13:55 +08 - Rebalanced 0.05 ETH Back To Executor/Profit Wallet

- Paused `callback_router_live_pre55` and
  `morpho_native_univ3_weth_usdc_live` to avoid owner nonce contention, then
  transferred `0.05 ETH` from trading signer / owner
  `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45` to executor/profit wallet
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`.
- Funding tx:
  `0x0be5706023821a414b928bfbc9a3918c2533c218f11ba5b6adb83c29313bc652`
  succeeded with `21000` gas.
- Post-transfer ETH balances: owner `0.059750036934653776 ETH`;
  executor/profit `0.081932748319531613 ETH`.
- Restarted `callback_router_live_pre55` and
  `morpho_native_univ3_weth_usdc_live` at 13:55 +08 with unchanged live
  parameters. `multileg_hot_live_submit` and `multileg_fork_anvil` were left
  running throughout.

## 2026-06-16 13:26 +08 - Refilled Trading Signer ETH For Bribes

- Initial balance check for callback router and Morpho UniV3 contract token
  holdings was later found to be wrong because `cast call` scientific-notation
  output was parsed incorrectly. Corrected contract balance and withdrawal/swap
  handling is logged in the 2026-06-16 13:51 entry below.
- Refilled the trading signer / owner wallet
  `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45` by transferring `0.04 ETH`
  from the executor/profit wallet
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`.
- Funding transaction:
  `0x9ae9fb477453c057c11b20baf7c0fbb5416dc09e92119f975842513435867504`
  succeeded with `21000` gas.
- Post-transfer balances checked on-chain at the time: trading signer
  `0.045313956301660102 ETH`; executor/profit wallet
  `0.031932748319531613 ETH`. No live process or live parameter was changed by
  this transfer.

## 2026-06-16 13:51 +08 - Withdrew Router/Morpho Contract Token Balances And Converted To ETH

- Corrected the contract-balance check: callback router held about
  `50.445011 USDC` and `5.202110 USDT`; Morpho UniV3 held about
  `58.204919 USDC` plus `368 wei WETH`. The earlier dust-only conclusion was a
  local output-parsing error, not chain reality.
- Paused only `callback_router_live_pre55` and
  `morpho_native_univ3_weth_usdc_live` to avoid nonce contention with owner
  withdrawal/swap transactions. `multileg_hot_live_submit` and
  `multileg_fork_anvil` were left running.
- Owner-only withdrawals/rescues succeeded:
  router withdraw txs
  `0xf73f01d9d981d0c51843ecf37fc756a31cd787ee5b4bb4b2124a363acc4d9f33`,
  `0x8b3e6d19ce5a3345509c7fed159d5f51a862ace3bdcb1794cf494b583d1daab6`;
  Morpho rescue txs
  `0xa2141e35940b965c154fd8301501239f607db032be5607b44c5d12fb09fc6179`,
  `0xcab25dca8d99bf48ee46fb428095a12fc079a059b89a737f1bfb86339f42813a`.
  Two subsequent router withdraw attempts were no-op successes after the
  balances were already gone.
- Swapped the withdrawn `108.649930 USDC` and `5.202110 USDT` to WETH through
  Uniswap V3 0.05% pools, then unwrapped WETH to ETH. Swap/unwrap txs:
  approve USDC
  `0xc51d9873677cb117534e0d7a582c6033813dc9ebb81ef47806b5b57be29f14aa`,
  USDC swap
  `0x01ec3c1245636479dce2bdfe36b852cc0758c5a2b278f5920913eb5dfec68893`,
  approve USDT
  `0xc31df9e5edb79f7bba77a37877902ca7846517b4b6ecc242165372e319b31d98`,
  USDT swap
  `0xd5cbd13c39678c711f4933f3a094c42cd7b7852553381ae67b55a80c1d86b5a4`,
  WETH unwrap
  `0xa208b3685d54cfb69c57dfd33a8715103b5ddc56ec9837b74517e146b274ac0c`.
- Post-operation balances: owner/trading signer
  `0.109754624944240776 ETH` and zero USDC/USDT/WETH; executor/profit wallet
  `0.031932748319531613 ETH`; callback router and Morpho UniV3 contracts zero
  ETH/USDC/USDT/WETH.
- Restarted `callback_router_live_pre55` and
  `morpho_native_univ3_weth_usdc_live` at 13:51 +08 with the same live
  parameters as before the pause.

## 2026-06-16 10:09 +08 - ETH Bribe Funding Check

- Checked live signer/profit/contract ETH balances after recent callback router
  and Morpho Native UniV3 inclusions. No live process, parameter, wallet
  transfer, or code was changed.
- Current chain snapshot around block `25327955`: trading signer / owner wallet
  `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45` has about
  `0.0053139563 ETH`; executor/profit wallet
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8` has about
  `0.0719369398 ETH`. Callback router, Morpho UniV3, and multi-leg contracts
  each have `0 ETH`.
- Operational conclusion: signer ETH is low for future bribe-paying submits.
  At current base fee (`~0.188 gwei`) and priority fee `1 gwei`, router
  upfront gas reserve is about `0.00062 ETH` before bribe, while Morpho
  upfront gas reserve is about `0.00089 ETH` before bribe. A recent callback
  included used `0.0045506506 ETH` bribe, leaving only a thin signer balance
  margin; similarly sized Morpho bribes may fail funding unless signer ETH is
  replenished or bribe size falls.

## 2026-06-16 10:00 +08 - Callback Router New Receipt-Confirmed Included

- Reconciled the newly observed callback router included tx
  `0x2cd60f704267b4deb9aeb02d4430b2d8e73999e606e0f9b7980e65f5d77df705`
  from the bribe60 / priority fee 1 / pre5.5 same-nonce size-variant live run.
  No live process or parameter was changed.
- CSV evidence:
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260615_205215.csv`;
  raw bundle:
  `diagnostics/router_bundles/router_bundle_25326479_0x2cd60f704267b4deb9aeb02d4430b2d8e73999e606e0f9b7980e65f5d77df705_same_nonce_size_variants_WETH_USDC.json`.
- Receipt/event actual wallet-net report:
  `reports/callback_router_recent_included_actual_net_20260616.csv`.
  The tx succeeded in block `25326479` with `3.831126 USDC` contract event
  profit, `427575` gas used at `1.058498139 gwei`, explicit bribe
  `0.000967110010865098 ETH` / about `1.734763 USDC`, and actual wallet-net
  about `1.284529 USDC`.

## 2026-06-15 19:20 +08 - Multi-Leg EulerSwap Account-Liquidity Final Diagnostic

Update:

- Performed a read-only / local-fork-only EulerSwap diagnostic for the historical
  multi-leg `NU` positives that failed with `E_AccountLiquidity()`. No live
  process, live parameter, deployed contract, private submit path, or key/RPC
  configuration was changed.
- Local evidence set: `404` saved positive submit summaries with inner
  `0x34373fbc` all mapped to `NU` / OKX `WETH -> USDC` and `EulerSwap V1`.
  All `404/404` used the same OKX EulerSwap adapter
  `0x0a2f161922d0d156e0caa6a25eff59a6276c3e3d`.
- A bounded callTracer pass on `18` representative target-block forks
  successfully traced `15` samples; all `15/15` resolved that adapter to the
  same EulerSwap pool
  `0xc88b618c2c670c2e2a42e06b466b6f0e82a6e8a8`. The other `3` representative
  forks timed out and are not counterexamples.
- Direct official EulerSwap periphery `swapExactIn` tests on the traced pool
  tried `0.001 WETH`, `original_size / 10`, and `original_size` per
  representative sample. Results: `45` size tests total, `44` failed with
  `E_AccountLiquidity()`. The single direct periphery success was economically
  unusable: at target block `25296236`, `3.799686240763831 WETH` quoted about
  `782.232669 USDC` realized versus `6368.286661 USDC` flash repayment and
  OKX's saved quote of about `6644.931839 USDC`; realized gross before gas and
  bribe was about `-5586.054 USDC`.
- Small summary only, no large traces dumped:
  `diagnostics/eulerswap_account_liquidity_offline_summary_20260615.json`
  (`~41 KB`). Temporary forks were terminated; no task-created anvil remains.

Conclusion:

- **Keep EulerSwap denied.** The historical Euler edge is concentrated through
  one OKX Euler adapter / one traced EulerSwap pool, and no representative
  sample produced a direct periphery execution that was both successful and
  profitable. Reopening Euler should require a future fresh sample that passes
  direct EulerSwap periphery fork execution and remains profitable after
  realized output, gas, bribe, and margin.
- Optional future noise reduction: add the traced pool
  `0xc88b618c2c670c2e2a42e06b466b6f0e82a6e8a8` to OKX
  `excludePoolAddresses` as a diagnostic skip. This would save wasted eth_call
  time on a known bad pool; it is not expected to create new edge.

## 2026-06-15 11:36 +08 - Multi-Leg LI.FI Go/No-Go Research: NO-GO

Update:

- Performed a read-only LI.FI go/no-go pass for adding LI.FI as an independent
  route leg to the current OKX+Native multi-leg strategy. No live process,
  live parameter, private submit path, or deployed contract was changed.
- Traced winner txs
  `0xaa01fa4842abafc68614a1366edb46fd40c2b8c7705e2c8577a0c5499594270e`
  and
  `0x6900e811bfa4212a330e1c85254a763823ff5296fbc89f324c58ed9cc2ecf25d`
  with `debug_traceTransaction` plus receipt transfer decoding. Diagnostics:
  `diagnostics/lifi_go_nogo_winner_trace_20260615.json` and
  `diagnostics/lifi_go_nogo_winner_trace_okx_current_20260615.json`.
- Edge attribution: in tx A, the LI.FI stable leg lost about `69.187 USDC`
  equivalent (`-3.46 bps`) while the post-LI.FI PSM/OKX/Native leg generated
  about `611.536 USDT` gross over its DAI/USDC input; net stable returned to
  the funder was about `542.348`. In tx B, LI.FI lost about `92.671`
  (`-1.93 bps`) while the post-LI.FI route generated about `351.371` stable
  gross; net stable returned was about `258.699`.
- Same-target-block OKX-vs-LI.FI historical quotes are not available through
  the current OKX API/client. Best-effort current-state comparisons were mixed
  and small: OKX was about `+0.6867 bps` better than LI.FI on tx A's
  `USDT -> USDC` leg; LI.FI was about `+0.8795 bps` better on tx B's
  `USDT -> DAI` leg. This is not enough evidence that LI.FI supplies a robust
  fill OKX cannot access.
- Ran a read-only forward shadow probe on `16` recent saved NU candidates:
  `diagnostics/lifi_shadow_probe_recent_nu_20260615.json`. LI.FI default and
  LI.FI with `denyExchanges=okx` both produced `0` LI.FI-exclusive positive
  candidates. Best LI.FI net remained negative at about `-20.915 USDC`, so no
  strict fork replay candidate existed.
- Conclusion: **NO-GO** for adding LI.FI to the hot path now. The winner edge
  appears to come from large-size PSM/OKX/Native/token-path composition, not a
  LI.FI-only routing advantage. Prioritize explicit LitePSM/large-size route
  research or direct venue replay over integrating LI.FI.

Follow-up observation:

- The two LI.FI/PSM/Native winner execution contracts behave like one-shot
  wrappers rather than long-lived bots. The tx A bot
  `0xf322601e58A786E58c440A5CD68Bd264e2E3ec13` and tx B bot
  `0xF47DD9e96497f484eC64bCb71eBc37647742b3a7` each currently have nonce `1`,
  bytecode length `45`, and zero ETH balance. Their associated funding/profit
  EOAs remain normal EOAs with high nonces (`2556` and `8262` in the checked
  snapshot). Treat these winner txs as burst/opportunity-state evidence, not
  proof that a stable reusable LI.FI/PSM/Native hot path exists.
- A third reference winner,
  `0x4c86576fd753ec546f8a185c1e417754e5fe42eafae199331653315da694a751`,
  has the same structural pattern: Morpho lends `190087.857853 USDT`, the bot
  first routes that USDT through LI.FI and receives `190013.116616 USDC`
  (`-74.741237`, about `-3.93 bps` on the LI.FI leg), then pushes
  `189921.781330 USDC` through LitePSM/Sky/OKX/Native and receives
  `190411.372017 USDT` before repaying Morpho. This reinforces the conclusion
  that LI.FI is a token-normalization/router wrapper in these winners, while
  the apparent edge is downstream in the PSM/DAI/WETH/Native composition.
- Native firm-quote exact-in comparison for buying WETH with the same stable
  notional showed `USDC -> WETH` better than `USDT -> WETH` across sampled
  sizes `100` through `200000` stable. The advantage was roughly `2.32` to
  `3.41 bps` by effective stable-per-WETH price, with the 200k sample quoting
  `116.116707290115 WETH` for `200000 USDC` versus `116.077125477440 WETH`
  for `200000 USDT`. Diagnostic:
  `diagnostics/native_firm_quote_usdt_usdc_buy_weth_20260615.json`.

## 2026-06-14 17:54 +08 - Multi-Leg Fixed USDC Grid Live Restart

Update:

- Changed `scripts/multileg_block_timed_hot_loop.py` so Native-first hot mode
  can bypass the local UniV3 prior and use
  `MULTILEG_NATIVE_FIRST_FIXED_USDC_GRID` directly for `NU` scans. This keeps
  the deployed Solidity contract unchanged; only chain-side candidate sizing
  and hot-loop sequencing changed.
- Also changed the Native-first hot loop to continue scanning later grid sizes
  after a positive candidate triggers `multileg_private_submit_once.py`,
  instead of stopping the rest of that target block's grid immediately.
- Restarted `multileg_hot_live_submit` from paused state under `caffeinate`.
  New live label:
  `multileg_hot_live_submit_native_first_nu_fixedgrid_30k_50k_100k_150k_200k_250k_300k_slip50_prio1_stop05`.
- Live parameters: `NU` only, fixed USDC grid
  `30000,50000,100000,150000,200000,250000,300000`,
  `MULTILEG_PRE_TARGET_SECONDS=12`,
  `MULTILEG_STOP_BEFORE_TARGET_SECONDS=0.5`, candidate interval `1s`,
  OKX only with RFQ enabled, Euler denylist still active through the OKX client,
  `MULTILEG_AGG_SLIPPAGE_BPS=50`, `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`,
  priority fee `1 gwei`, bribe share `0.5`, margin `0.5 USDC`,
  quote max age `24000ms`, and skip bundle sim enabled.
- Startup verification: the log printed
  `native_first_fixed_usdc_grid=30000,50000,100000,150000,200000,250000,300000`.
  The first fully observed target scanned `30k -> 250k` and stopped the
  `300k` candidate at the `0.5s` cutoff; all completed sampled candidates were
  `status=none`.

## 2026-06-12 09:11 +08 - Router Included Ledger Workbook Updated

Update:

- Appended the two receipt-confirmed bribe60/pre5.5/prio1 callback router
  included transactions from 2026-06-12 01:15/01:20 +08 to
  `reports/router_included_ledger.xlsx` and refreshed
  `reports/router_included_ledger_preview.png`.
- The workbook now contains `11` locally confirmed included transactions.
  The new rows record size variant, gross quote, on-chain token profit, actual
  gas fee quote, bribe quote, and wallet-level net for:
  - `0x5d3c76b6d8e75bf86740a3fb1efcf22d7422adf8c79ef8344df2b7152c84d6e4`
  - `0x4b3815a0f84ac7cb077a67dc75978cffbeedb89cd4093c131e11874ac7e1a12e`
- No live process or trading parameter was changed.

## 2026-06-12 16:46 +08 - Multi-Leg OKX Slippage Relaxed to 50 bps

Update:

- Restarted only `multileg_hot_live_submit` after the non-Euler NU outlier
  showed that `MULTILEG_AGG_SLIPPAGE_BPS=0` made OKX calldata require exact
  quoted output and could fail with `Error("Min return not reached")` before
  the contract's BalanceCheck could apply the wider economic profit gate.
- New live label:
  `multileg_hot_live_submit_native_first_nu_eulerdeny_fallback02_margin05_slip50_fullrefresh120`.
- Changed `MULTILEG_AGG_SLIPPAGE_BPS` from `0` to `50`; kept
  `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`, NU-only Native-first mode,
  OKX Euler denylist, RFQ enabled, zero priority fee, `MULTILEG_BRIBE_SHARE=0.5`,
  `MULTILEG_ANCHORED_MARGIN_USDC=0.5`, `quote_max_age_ms=24000`,
  multipliers `1,1.25,1.5,1.75`, fallback `0.2 WETH`, and full refresh
  `120s`.
- First restart attempt lacked `PYTHONPATH=.` and looped with
  `ModuleNotFoundError: No module named 'config'` before any trading attempt.
  The session was immediately restarted with `PYTHONPATH=.`; the confirmed log
  prints `native_first_agg_slippage_bps=50`,
  `native_first_directions=NU`, and enters normal block scanning.

## 2026-06-12 16:59 +08 - Multi-Leg NU Hot Window Expanded

Update:

- Restarted only `multileg_hot_live_submit` to widen the NU-only Native-first
  hot scan while preserving the OKX Euler denylist and `50 bps` OKX slippage.
- Changed `MULTILEG_PRIORITY_FEE_GWEI` from `0` to `1`, changed
  `MULTILEG_NATIVE_FIRST_MULTIPLIERS` from `1,1.25,1.5,1.75` to
  `1,1.25,1.5,1.75,2,2.25`, and changed
  `MULTILEG_STOP_BEFORE_TARGET_SECONDS` from `1.0` to `0.5`.
- New live label:
  `multileg_hot_live_submit_native_first_nu_eulerdeny_fallback02_margin05_slip50_prio1_m6_stop05_fullrefresh120`.
- Confirmed startup log prints `stop_before_s=0.50`,
  `native_first_multipliers=[1.0, 1.25, 1.5, 1.75, 2.0, 2.25]`, and
  `native_first_directions=NU`. First observed target generated six NU
  candidates and completed through `NU_2.25x` without a timeout; all returned
  `status=none` in that sampled round.

## 2026-06-13 07:54 +08 - Multi-Leg Overnight NU Review

Observation:

- Reviewed the NU-only `multileg_hot_live_submit` run after the 2026-06-12
  16:59 +08 restart (`slip50`, `prio1`, multipliers
  `1,1.25,1.5,1.75,2,2.25`, stop-before `0.5s`).
- For the overnight window 2026-06-12 18:00 through 2026-06-13 06:00 +08,
  local diagnostics contained `18,994` NU candidate rows across `18,995`
  JSONL files and `0` submit summaries. There were `0` detector candidates
  with `net > 0` and `0` candidates above the `0.5 USDC` margin. Net max was
  exactly `0.0`; median was about `-25.2493 USDC`.
- For the wider window from the 16:59 restart through 2026-06-13 07:53 +08,
  local diagnostics contained `24,120` rows, `0` submit summaries,
  `0` positive candidates, and `0` candidates above margin. Net max remained
  `0.0`, median about `-25.2576 USDC`.
- Current live log remains active. Occasional late-size timeouts appear on
  `NU_2x` / `NU_2.25x`, but earlier multipliers continue scanning normally.

## 2026-06-14 16:30 +08 - Multi-Leg NU Review Since Prior Checkpoint

Observation:

- Reviewed local multi-leg diagnostics from the previous checkpoint
  (`2026-06-13 07:54 +08`) through `2026-06-14 16:29 +08`.
- The active NU-only log remains
  `logs/multileg_hot_live_submit_native_first_nu_eulerdeny_fallback02_margin05_slip50_prio1_m6_stop05_fullrefresh120_20260612_165858.log`;
  tmux sessions `multileg_hot_live_submit`, `multileg_live_shadow`, and
  `multileg_fork_anvil` are still present.
- Diagnostics contained `39,540` NU candidate rows across `39,541` JSONL files
  and `0` submit summaries. There were `0` detector candidates with `net > 0`
  and `0` candidates above the `0.5 USDC` margin. Net max was exactly `0.0`;
  median was about `-25.277 USDC`, mean about `-24.938 USDC`.
- All rows used shape `NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC`. The main
  reject class remains USDC repayment underfill; observed OKX route sources are
  non-Euler venues dominated by Uniswap V3, Uniswap V4 / Angstrom, Ekubo,
  Fluid, DODO V2, PancakeSwap V3, and Curve V2.
- Current live tail still shows occasional late-size timeouts on larger
  multipliers, while earlier multipliers continue scanning and returning
  `status=none`.

## 2026-06-14 16:48 +08 - Multi-Leg Native-First Prior Size Distribution

Observation:

- Parsed `native_first_scan_done` lines from local multi-leg hot logs to
  understand the local prior's suggested base size distribution.
- Across the current NU-only live log
  `multileg_hot_live_submit_native_first_nu_eulerdeny_fallback02_margin05_slip50_prio1_m6_stop05_fullrefresh120_20260612_165858.log`,
  `NU_1x` had `12,135` samples. Raw size stats were min `330.608 USDC`,
  median `335.077 USDC`, p90 `336.704 USDC`, p95 `337.096 USDC`, and max
  `42148.081 USDC`; the mean was distorted upward by rare outliers.
- Filtering out `NU_1x` samples above `1000 USDC` left `12,060` samples with
  median `335.061 USDC`, p90 `336.671 USDC`, p95 `337.043 USDC`, and mean
  `336.725 USDC`. The dense bucket `325-350 USDC` contained `11,984` samples.
- Current prior profit is usually negative: for the filtered `<1000 USDC`
  samples, median prior profit was about `-0.1673 USDC`, p90 `-0.0810 USDC`,
  and max `0.0884 USDC`. There were `122` samples with prior profit above
  zero, but none above `0.5 USDC` after filtering out large-size outliers.
- Large prior-size outliers exist but are rare; examples include `42148 USDC`
  with prior profit `37.79 USDC`, `24244 USDC` with `4.50 USDC`, and
  `22020 USDC` with `3.84 USDC`. These did not translate into positive final
  NU candidates in the checked live diagnostics.

## 2026-06-14 23:15 +08 - Multi-Leg Hot Live Submit Paused

Update:

- Stopped the `multileg_hot_live_submit` tmux session on user request.
- Confirmed `multileg_hot_live_submit` is no longer present in `tmux
  list-sessions` and no `multileg_block_timed_hot_loop.py` process remains.
- Left `multileg_live_shadow` and `multileg_fork_anvil` running; unrelated
  callback router and Morpho Native UniV3 live processes were not touched.
- Last active hot-live configuration before pause was NU-only Native-first with
  OKX Euler denylist, OKX RFQ enabled, `MULTILEG_AGG_SLIPPAGE_BPS=50`,
  `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`, `MULTILEG_PRIORITY_FEE_GWEI=1`,
  multipliers `1,1.25,1.5,1.75,2,2.25`, stop-before `0.5s`, bribe share
  `0.5`, margin `0.5 USDC`, and full refresh `120s`.

## 2026-06-12 08:02 +08 - Router bribe60 Included Profit Reconciliation

Analysis:

- Reconciled the two receipt-confirmed `callback_router_live_pre55`
  bribe60/pre5.5/prio1 included transactions from local CSV/logs plus mainnet
  receipts:
  - `0x5d3c76b6d8e75bf86740a3fb1efcf22d7422adf8c79ef8344df2b7152c84d6e4`,
    block `25295649`, included at `2026-06-12 01:15:47 +08`, WETH/USDC
    `10.600747 WETH` variant. `RouterCallbackArbExecuted` token profit was
    `6.450335 USDC`; explicit bribe was `0.001923981903734577 ETH`
    (`3.153388 USDC` using the monitor's contemporaneous conversion); actual
    gas was `475859` at `1.367771766 gwei`, about `1.066764 USDC`. Approx
    wallet-level net after actual gas and bribe: `2.230183 USDC`.
  - `0x4b3815a0f84ac7cb077a67dc75978cffbeedb89cd4093c131e11874ac7e1a12e`,
    block `25295672`, included at `2026-06-12 01:20:23 +08`, WETH/USDT
    `13.001112 WETH` variant. `RouterCallbackArbExecuted` token profit was
    `2.995513 USDT`; explicit bribe was `0.000528616786176495 ETH`
    (`0.866365 USDT` using the monitor's contemporaneous conversion); actual
    gas was `623729` at `1.309895914 gwei`, about `1.339038 USDT`. Approx
    wallet-level net after actual gas and bribe: `0.790110 USDT`.
- Combined approximate wallet-level net is about `3.0203` stablecoin units
  (`2.230183 USDC + 0.790110 USDT`). This is higher than the CSV expected net
  sum of about `2.6798` because actual receipt gas was lower than the
  submit-time gas estimate.

## 2026-06-12 07:24 +08 - Router bribe60 Missed Target 25297360

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run remains healthy
  under Python PID `47418`, `caffeinate` PID `47420`, and watchdog PID `48707`.
  Parameters are unchanged: `CALLBACK_BRIBE_SHARE=0.60`, priority fee `1 gwei`,
  simultaneous same-nonce size variants `1,0.8,0.6,0.5`, and
  `--skip-bundle-sim`.
- Stats reached `cycles=2391`, `opps=142`, `firm=142`, `ethOk=189`,
  `ethErr=48`, `submit=63`, log `included=2`, `missed=16`, `stale=0`.
- New missed target `25297360` submitted four WETH/USDC same-nonce variants at
  `msUntilTarget=3044`: sizes `20.000000`, `16.000096`, `12.000072`, and
  `10.000060` WETH, net quotes `3.4565`, `3.3151`, `2.8123`, and `2.4552`.
  Raw bundle:
  `diagnostics/router_bundles/router_bundle_25297360_0xb028a768da9493c79128ff53713d344ce77277a8ee4eac9f4b79cb504c27a639_same_nonce_size_variants_WETH_USDC.json`.
- Relay fanout accepted the bundles through bloXroute, Titan, Beaver, and
  Flashbots, but receipt polling found no inclusion. bloXroute trace was
  skipped due to `max_per_run`; Flashbots bundle stats/conflicting-bundle
  endpoints returned 403 access errors.
- Replay diagnostics again point to target-state execution failure rather than
  relay delivery: target-1 traces reached the coinbase bribe path with matched
  value, while target-block traces had `traceValueWei=0`, `callCount=0`, and
  `matched=False` for all four variants. Target-block gas was about `458k`,
  consistent with a mid-execution revert class. No new insufficient-funds,
  DNS, `NativeCallFailed`, or firm-expiry strings appeared in the checked
  window.

## 2026-06-12 04:55 +08 - Router bribe60 Missed Targets 25296604 and 25296616

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run remains
  healthy under PID `47418` plus `caffeinate`; the watchdog is still configured
  with `CALLBACK_BRIBE_SHARE=0.60`, priority fee `1 gwei`, simultaneous
  same-nonce size variants, and `--skip-bundle-sim`.
- Checked stats reached `cycles=1656`, `opps=131`, `firm=131`, `ethOk=173`,
  `ethErr=45`, `submit=59`, log `included=2`, `missed=15`, `stale=0`.
- New missed targets since the prior router checkpoint:
  - `25296604` WETH/USDC, four same-nonce variants at `msUntilTarget=2925`,
    sizes `25.000002`, `20.000002`, `15.000001`, and `12.500001` WETH, net
    quotes `7.3351`, `6.8188`, `5.6822`, and `4.9477`. Raw bundle:
    `diagnostics/router_bundles/router_bundle_25296604_0x37a25187b62b25ef6b63914c95b201ba50a3cfe4b4ae828b3cb76d0230648b08_same_nonce_size_variants_WETH_USDC.json`.
  - `25296616` WETH/USDT, four same-nonce variants at `msUntilTarget=3127`,
    sizes `23.248467`, `18.598774`, `13.949080`, and `11.624234` WETH, net
    quotes `1.5640`, `1.3930`, `1.0969`, and `0.9018`. Raw bundle:
    `diagnostics/router_bundles/router_bundle_25296616_0xb6e5e5a0ce3fc8c58da67c66a255b8e61564a8f981d7c046d7d1c55ed184e11d_same_nonce_size_variants_WETH_USDT.json`.
- bloXroute, Titan, Beaver, and Flashbots accepted submissions for both
  targets, but receipt polling found no inclusion and the monitor did not retry
  stale transactions after target.
- Diagnostics again point to target-state execution failure rather than relay
  delivery failure: target-1 replays reached the coinbase bribe path for both
  targets, while target and target+1 traces had `traceValueWei=0`,
  `callCount=0`, `matched=False`. Target-block replay gas was about `428k` for
  `25296604` and about `609k` for `25296616`.
- bloXroute trace was skipped because the run hit `max_per_run`; Flashbots
  bundle stats and conflicting-bundle endpoints still returned HTTP 403. The
  current log has no DNS, `NativeCallFailed`, or firm-quote expiry strings; the
  prior insufficient-funds eth_call block at `25296492` remains the only
  insufficient-funds event in this checked window.

## 2026-06-12 04:23 +08 - Router bribe60 EthCall Blocked by Insufficient Funds

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run remains
  healthy under PID `47418` plus `caffeinate`.
- Checked stats reached `cycles=1497`, `opps=115`, `firm=115`, `ethOk=142`,
  `ethErr=44`, `submit=51`, log `included=2`, `missed=13`, `stale=0`.
- No new router submissions or inclusions occurred after targets `25296353` and
  `25296393`.
- At block `25296492`, the detector found a large WETH/USDC screen-positive
  window with variants `25`, `20`, `15`, and `12.5` WETH and screen net quotes
  about `209.8900`, `193.3053`, `163.4781`, and `143.8896` USDC.
- All four candidate `eth_call` checks failed before submit with RPC
  `insufficient funds for gas * price + value`; the wallet had about
  `41926414070799054` wei available while the calls wanted approximately
  `0.0512` to `0.0746` ETH. No bundle was submitted for that opportunity.
- This is a live balance constraint in the final execution gate, not a DNS,
  relay, `NativeCallFailed`, or firm-quote expiry issue.

## 2026-06-12 03:52 +08 - Router bribe60 Missed Targets 25296353 and 25296393

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run remains
  healthy under PID `47418` plus `caffeinate`.
- Checked stats reached `cycles=1345`, `opps=107`, `firm=107`, `ethOk=142`,
  `ethErr=36`, `submit=51`, log `included=2`, `missed=13`, `stale=0`.
- New missed targets since the prior router checkpoint:
  - `25296353` WETH/USDC, four same-nonce variants at `msUntilTarget=3207`,
    sizes `19.250058`, `15.400549`, `11.550411`, `9.625343` WETH, net quotes
    `2.9312`, `3.1262`, `2.6543`, `2.3092`. Raw bundle:
    `diagnostics/router_bundles/router_bundle_25296353_0x2f446fc8f6c90e2704c60fd4f830aada97317ff676cfb78d4e41e55cb7e022fa_same_nonce_size_variants_WETH_USDC.json`.
  - `25296393` WETH/USDC, four same-nonce variants at `msUntilTarget=3569`,
    sizes `17.750000`, `14.200000`, `10.650000`, `8.875000` WETH, net quotes
    `2.3960`, `2.2836`, `1.9718`, `1.7199`. Raw bundle:
    `diagnostics/router_bundles/router_bundle_25296393_0xe4f5cdb727ea614b8920e21b959f273f0fbba990e68b4f9a36147c1c486c18ed_same_nonce_size_variants_WETH_USDC.json`.
- bloXroute, Titan, Beaver, and Flashbots accepted submissions for both
  targets, but receipt polling found no inclusion and the monitor did not retry
  stale transactions after target.
- Diagnostics match the same target-state execution failure class: target-1
  replays reached the coinbase bribe path, while target and target+1 traces had
  `traceValueWei=0`, `callCount=0`, `matched=False`.
- bloXroute trace was skipped because the run hit `max_per_run`; Flashbots
  bundle stats and conflicting-bundle endpoints still returned HTTP 403. No
  `NativeCallFailed`, insufficient-funds, DNS, aiohttp timeout, or firm-quote
  expiry strings appeared in the current log window.

## 2026-06-12 03:23 +08 - Router bribe60 Missed Target 25296236

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run remains
  healthy under PID `47418` plus `caffeinate`.
- Checked stats reached `cycles=1198`, `opps=93`, `firm=93`, `ethOk=118`,
  `ethErr=34`, `submit=43`, log `included=2`, `missed=11`, `stale=0`.
- New missed target `25296236` WETH/USDC submitted four same-nonce variants at
  `msUntilTarget=3505`, sizes `8.751149`, `7.000894`, `5.250692`,
  `4.375559` WETH with net quotes `1.0815`, `0.8798`, `0.6594`, `0.5069`.
  Raw bundle file:
  `diagnostics/router_bundles/router_bundle_25296236_0xbbe60e477f3217fed2155a96af134e0250f5b5f0894444789debf4da39c4cd2e_same_nonce_size_variants_WETH_USDC.json`.
- bloXroute, Titan, Beaver, and Flashbots accepted the bundle submissions, but
  receipt polling found no inclusion and the monitor did not retry stale
  transactions after target.
- Miss diagnostics again matched the target-state failure class: target-1 replay
  reached the coinbase bribe path (`traceValueWei == expectedWei`,
  `callCount=1`, `matched=True`), while target and target+1 traces had
  `traceValueWei=0`, `callCount=0`, `matched=False`.
- bloXroute trace was skipped because the run hit `max_per_run`; Flashbots
  bundle stats and conflicting-bundle endpoints still returned HTTP 403. No
  `NativeCallFailed`, insufficient-funds, DNS, RPC route, aiohttp timeout, or
  firm-quote expiry strings appeared in the current log window.

## 2026-06-12 02:23 +08 - Router bribe60 Missed Targets 25295889 and 25295902

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run remains
  healthy under PID `47418` plus `caffeinate`.
- Checked stats reached `cycles=899`, `opps=82`, `firm=82`, `ethOk=110`,
  `ethErr=27`, `submit=39`, log `included=2`, `missed=10`, `stale=0`.
- New missed targets since the last check:
  - `25295889` WETH/USDT, two same-nonce variants at `msUntilTarget=3464`,
    sizes `2.000119` and `1.600109` WETH, net quotes `0.6892` and `0.6449`.
  - `25295902` WETH/USDT, four same-nonce variants at `msUntilTarget=2782`,
    sizes `24.995079`, `19.996063`, `14.997047`, `12.497539` WETH, net
    quotes `1.7738`, `1.6555`, `1.3208`, `1.0952`.
- Relays accepted submissions through bloXroute, Titan, Beaver, and Flashbots,
  but receipt polling found no inclusion. The monitor correctly did not retry
  stale transactions after the target block.
- Miss diagnostics matched the same target-state failure class as prior
  misses: target-1 replay reached the coinbase bribe path, while target and
  target+1 traces had `traceValueWei=0`, `callCount=0`, `matched=False`.
- bloXroute trace was skipped because the run hit `max_per_run`; Flashbots
  bundle stats and conflicting-bundle endpoints still returned HTTP 403. No
  `NativeCallFailed`, insufficient-funds, DNS, RPC route, or firm-quote expiry
  strings appeared in the current log window.

## 2026-06-12 01:53 +08 - Router bribe60 Later Missed Targets After Two Includes

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run remains
  healthy under PID `47418` plus `caffeinate`.
- Checked stats reached `cycles=751`, `opps=66`, `firm=66`, `ethOk=98`,
  `ethErr=17`, `submit=33`, log `included=2`, `missed=8`, `stale=0`.
  CSV still overcounts included rows as `3`; direct receipts remain the source
  of truth for actual inclusions.
- Since the two confirmed included targets, two later submit targets missed:
  `25295739` WETH/USDT with three variants at `msUntilTarget=3129`, and
  `25295753` WETH/USDC with four variants at `msUntilTarget=2608`.
- Target-block diagnostics for these misses again showed target-state bribe
  trace absent (`traceValueWei=0`, `callCount=0`, `matched=False`) while
  target-1 replay reached the bribe path, so the current evidence points to
  target-block execution failure rather than DNS, funding, or relay process
  downtime.
- bloXroute trace is no longer adding details for later misses because the
  account hit its daily trace request limit or the per-run trace cap; Flashbots
  bundle stats and conflicting-bundle endpoints still returned HTTP 403.
- No `NativeCallFailed`, insufficient-funds, DNS, RPC route, or firm-quote
  expiry strings appeared in the current log window.

## 2026-06-12 01:23 +08 - Router bribe60 Produced Two Included Transactions

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_232124.csv`
  remains healthy under PID `47418` plus `caffeinate`.
- Checked stats reached `cycles=602`, `opps=54`, `firm=54`, `ethOk=76`,
  `ethErr=16`, `submit=26`, log `included=2`, `missed=6`, `stale=0`.
  CSV has three included rows because one same-nonce target marked two rows
  included; direct chain receipts below are the source of truth.
- Target `25295649` WETH/USDC included tx:
  `0x5d3c76b6d8e75bf86740a3fb1efcf22d7422adf8c79ef8344df2b7152c84d6e4`.
  It was the `10.600747 WETH` variant, net quote `2.1023 USDC`,
  `msUntilTarget=3288`, gas used `475859`, status `1`.
  Raw bundle:
  `diagnostics/router_bundles/router_bundle_25295649_0x0ae2cfa4ff332a5dc72564f7972557f86c4de0fc0b5c55ab77e130a0a4e33964_same_nonce_size_variants_WETH_USDC.json`.
- Target `25295672` WETH/USDT included tx:
  `0x4b3815a0f84ac7cb077a67dc75978cffbeedb89cd4093c131e11874ac7e1a12e`.
  It was the `13.001112 WETH` variant, net quote `0.5776 USDT`,
  `msUntilTarget=3238`, gas used `623729`, status `1`.
  The other same-nonce variant
  `0xee38fa06ecb8034ed9530c2dce87afad07e6b7e7a48e7316ae59436c0761c6e2`
  had no receipt when checked, despite the CSV row being marked included.
  Raw bundle:
  `diagnostics/router_bundles/router_bundle_25295672_0x4b3815a0f84ac7cb077a67dc75978cffbeedb89cd4093c131e11874ac7e1a12e_same_nonce_size_variants_WETH_USDT.json`.
- No `NativeCallFailed`, insufficient-funds, DNS, RPC route, or firm-quote
  expiry errors appeared in the current log window. DNS for
  `ethereum.blockpi.network` resolved normally.

## 2026-06-12 00:54 +08 - Router bribe60 Missed Target 25295391

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_232124.csv`
  remains healthy under PID `47418` plus `caffeinate`.
- Checked stats advanced to `cycles=454`, `opps=27`, `firm=27`,
  `ethOk=44`, `ethErr=5`, `submit=14`, `included=0`, `missed=4`, `stale=0`.
- New missed target `25295391` submitted four WETH/USDC same-nonce variants at
  `msUntilTarget=3366`: exact sizes `12.750000`, `10.201492`, `7.651119`,
  `6.375933` WETH with net quotes `0.9454`, `1.8676`, `1.4534`, `1.2035`.
  Raw bundle file:
  `diagnostics/router_bundles/router_bundle_25295391_0x1a72d247d38f1533f345be8adde368d1e2819f1ca6b5e0a94ec91b6e72022b0f_same_nonce_size_variants_WETH_USDC.json`.
- Miss diagnostics again matched the bribe60 target-state failure shape:
  target-1 replay had `traceValueWei == expectedWei`, `callCount=1`,
  `matched=True`; target and target+1 replay had `traceValueWei=0`,
  `callCount=0`, `matched=False`.
- bloXroute trace calls for this target returned the account-tier daily request
  limit message, so no deeper bloXroute trace result was available for this
  target. Flashbots bundle stats and conflicting-bundle checks still returned
  HTTP 403.
- No `NativeCallFailed`, insufficient-funds, DNS, RPC route, or firm-quote
  expiry errors appeared in the current log window. DNS for
  `ethereum.blockpi.network` resolved normally.

## 2026-06-12 00:24 +08 - Router bribe60 Missed Target 25295380

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_232124.csv`
  remains healthy under PID `47418` plus `caffeinate`.
- Checked stats advanced to `cycles=302`, `opps=23`, `firm=23`,
  `ethOk=36`, `ethErr=5`, `submit=10`, `included=0`, `missed=3`, `stale=0`.
- New missed target `25295380` submitted four WETH/USDC same-nonce variants at
  `msUntilTarget=1638`: exact sizes `27.745042`, `22.196034`, `16.647025`,
  `13.872521` WETH with net quotes `4.8607`, `5.1138`, `4.6072`, `4.1538`.
  Raw bundle file:
  `diagnostics/router_bundles/router_bundle_25295380_0xa9956c5725df52d264cf99989d7ec87eafe7b1afc4617745526ab334eac9d704_same_nonce_size_variants_WETH_USDC.json`.
- Relays accepted submissions across bloXroute, Titan, Beaver, and Flashbots,
  but no receipt was found and the bundle was marked missed. Bundle stats and
  conflicting-bundle endpoints still returned HTTP 403.
- Miss diagnostics kept the same target-state failure shape as earlier bribe60
  misses: target-1 replay had `traceValueWei == expectedWei`, `callCount=1`,
  `matched=True`; target and target+1 replay had `traceValueWei=0`,
  `callCount=0`, `matched=False`. Target-block gas was about `475k`, indicating
  execution progressed farther than the low-gas pre-bribe NativeCallFailed
  proxy but still did not reach the bribe trace.
- No `NativeCallFailed`, insufficient-funds, DNS, RPC route, or firm-quote
  expiry errors appeared in the checked current log window. DNS for
  `ethereum.blockpi.network` resolved normally.

## 2026-06-11 23:54 +08 - Router bribe60 New Run Missed Two Submit Targets

Observation:

- Current `callback_router_live_pre55` bribe60/pre5.5/prio1 run
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_232124.csv`
  is healthy under PID `47418` plus `caffeinate`.
- Checked log stats were `cycles=156`, `opps=12`, `firm=12`, `ethOk=20`,
  `ethErr=2`, `submit=6`, `included=0`, `missed=2`, `stale=0`.
- Target `25295200` submitted four WETH/USDC same-nonce variants at
  `msUntilTarget=2303`: sizes `20.000000`, `16.001466`, `12.001023`,
  `10.000853` WETH with net quotes `4.1814`, `4.8029`, `3.8910`, `3.3647`.
  Raw bundle file:
  `diagnostics/router_bundles/router_bundle_25295200_0xff4178c4c42498d17b2fe25c76d0c249715367eb62517733be24fc7a82551c4c_same_nonce_size_variants_WETH_USDC.json`.
- Target `25295214` submitted two WETH/USDC variants at
  `msUntilTarget=3773`: sizes `6.800828`, `5.100621` WETH with net quotes
  `0.7574`, `0.5458`. Raw bundle file:
  `diagnostics/router_bundles/router_bundle_25295214_0xb8e69380b6d19dd0d31880d3b2eee70b5bcfa53503c7ce15eb0201a19eae2439_same_nonce_size_variants_WETH_USDC.json`.
- For both missed targets, target-1 diagnostics showed the bribe path could
  execute (`traceValueWei == expectedWei`, `callCount=1`, `matched=True`), but
  target and target+1 trace coinbase checks showed `traceValueWei=0`,
  `callCount=0`, `matched=False`. This keeps the current bribe60 failure class
  aligned with target-state execution failure rather than simple relay
  non-delivery.
- Flashbots bundle stats and conflicting-bundle endpoints continued to return
  HTTP 403; no `NativeCallFailed`, insufficient-funds, DNS, or RPC route
  failure appeared in the current log window. DNS for `ethereum.blockpi.network`
  resolved normally.

## 2026-06-11 23:24 +08 - Router bribe60 Watchdog Recovered RPC Route Failure

Observation:

- `callback_router_live_pre55` was automatically restarted again by its
  watchdog with the same bribe60/pre5.5/prio1 parameters and the same
  simultaneous same-nonce variant setup. No manual parameter change was made.
- The prior recovered run
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_224039.csv`
  ended with `418` rows, `20` submitted rows, `0` included rows, and `0` stale
  rows. Its final log stats were `cycles=184`, `opps=39`, `firm=39`,
  `ethOk=72`, `ethErr=3`, `submit=20`, `included=0`, `missed=5`, `stale=0`.
- That run exited while refreshing Uniswap V3 light pool state because the
  configured RPC host `ethereum.blockpi.network` returned
  `requests.exceptions.ConnectionError: No route to host`.
- The immediate retry at `20260611_232023` also failed during initialization
  fetching the Native orderbook with an `aiohttp`/`asyncio` `TimeoutError`.
- The current run
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_232124.csv`
  is healthy under PID `47418` plus `caffeinate`; checked stats were
  `cycles=4`, `submit=0`, `included=0`, `missed=0`, `stale=0`.
- DNS resolution for `ethereum.blockpi.network` succeeded after recovery
  (`104.18.22.5`, `104.18.23.5`). The V3/V4 shadow monitor remains down and was
  not restarted.

## 2026-06-11 22:53 +08 - Router bribe60 Watchdog Recovered Native Orderbook Timeout

Observation:

- `callback_router_live_pre55` was automatically restarted by its watchdog
  around 22:40 +08 with the same router parameters: `CALLBACK_BRIBE_SHARE=0.60`,
  `--pre-block-seconds 5.5`, `--priority-fee-gwei 1`,
  `--screen-cost-gas-units 450000`, thresholds `0/0.5/0.5/2.0`,
  same-nonce size variants `1,0.8,0.6,0.5`, `--skip-bundle-sim`, and
  bloXroute trace delay/max `660s/20`.
- The previous large bribe60 run
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_184516.csv`
  ended with `55` submitted rows, `0` included rows, `0` stale rows, and log
  stats showing `missed=16`.
- The intermediate restart log
  `logs/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_223944.log`
  failed during initialization while fetching the Native orderbook and ended
  with an `aiohttp`/`asyncio` `TimeoutError`.
- The current recovered run is
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_224039.csv`
  under PID `40988` plus `caffeinate`; current checked stats were
  `cycles=62`, `submit=0`, `included=0`, `missed=0`, `stale=0`.
- No DNS failure, insufficient-funds error, or `NativeCallFailed` was observed
  in the recovered run at the time of this check. The V3/V4 shadow monitor is
  still down and was not restarted.

## 2026-06-11 20:24 +08 - Router bribe60 Mixed Miss Diagnostics

Observation:

- Active callback router `bribe60/pre5.5/prio1` run
  `20260611_184516` remained up under `callback_router_live_pre55` /
  caffeinate; no restart was performed.
- Active CSV
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_184516.csv`
  reached `33` submitted rows, `0` included, `0` stale.
- Earlier transfer traces for targets `25294079` and `25294111` remained
  consistent with target-state Native/callback failure: target-1 replay matched
  expected WETH/quote, but target replay had actual WETH transfer `0`. Trace
  outputs were saved under
  `diagnostics/router_native_transfer_traces/native_transfer_trace_25294079_20260611_122113.json`
  and
  `diagnostics/router_native_transfer_traces/native_transfer_trace_25294111_20260611_122113.json`.

Diagnostics:

- New targets `25294189` and `25294191` showed a different missed class in log
  diagnostics: Flashbots target-block simulations reported bribe path execution
  with `traceValueWei == expectedWei` / `matched=True` for some variants, but
  no bundle was included. This points to builder/competition/ordering failure
  for those samples rather than a pure Native target-state revert.
- Target `25294190` and post-target traces for `25294191` still showed
  `traceValueWei=0`, `callCount=0`, `matched=False` in later blocks, so both
  failure modes are present in the bribe60 experiment.
- No insufficient-funds or DNS failure was observed in this check. Flashbots
  bundle-stats/conflicting-bundle endpoints still returned HTTP 403 in places.

## 2026-06-11 19:21 +08 - Router bribe60 Missed Submit with Target-State Native Failure

Observation:

- Active callback router `bribe60/pre5.5/prio1` run
  `20260611_184516` submitted three same-nonce WETH/USDC variants for target
  block `25293778` at about 19:00 +08.
- Variants:
  - `10.500223 WETH`, net `0.7413 USDC`,
    tx `0x946c4dd605a578dbbfbd033ec6331ef8c507ccbe8fb6fe0f8163308421c902ad`
  - `8.400178 WETH`, net `0.6734 USDC`,
    tx `0xfd320ec41326fb6670662f8069f3a892cdfaa8373b805a86b2e2b6f48c38dabc`
  - `6.300134 WETH`, net `0.5292 USDC`,
    tx `0x88aae6ecdc0d834d75e51706ad88918362cc0f58e71f10fefe393c3be814e486`
- Submit timing from log: `msUntilTarget=3027`. CSV stats later showed
  `submit=3`, `included=0`, `missed=1`.

Diagnostics:

- Flashbots bundle stats / conflicting-bundle endpoints returned HTTP 403
  access errors, not useful evidence of builder competition.
- bloXroute trace for one bundle reported initial simulation OK but final
  simulation error; other bloXroute trace requests hit the daily Introductory
  tier limit.
- Coinbase trace:
  - At `target-1` (`25293777`), the checked variants reached the bribe call
    and matched expected coinbase transfer.
  - At target block `25293778`, `traceValueWei=0`, `callCount=0`,
    `matched=False`, meaning execution did not reach the bribe path.
- `scripts/router_native_transfer_trace.py` showed all three variants matched
  expected WETH and quote at `target-1`, but at target block actual WETH was
  `0` for all three and quote actual was below expected. This classifies the
  miss as target-state Native execution/fill failure rather than pure builder
  competition.

## 2026-06-11 18:50 +08 - Router Watchdog Recovered Native Timeout

Observation:

- During the same `bribe60/pre5.5/prio1` router live run, the
  `20260611_181519` process exited at about 18:31 +08 with an aiohttp
  `TimeoutError` while fetching Native orderbook data.
- The existing `callback_router_live_pre55` watchdog restarted automatically
  without parameter changes. Current active CSV observed:
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_184516.csv`.
- Current run is observing blocks and writing rows again. No submit, included,
  missed, stale, NativeCallFailed, or insufficient-funds event was present at
  the time of the check.

## 2026-06-11 18:19 +08 - Router DNS Outage Recovered

Observation:

- The callback router `bribe60/pre5.5/prio1` live process exited after DNS
  resolution failed for the configured Ethereum RPC host
  (`ethereum.blockpi.network`), producing `NameResolutionError` /
  `requests.exceptions.ConnectionError` in
  `logs/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_154329.log`.
- The existing `callback_router_live_pre55` watchdog restarted automatically
  without parameter changes. Current active CSV observed:
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_181519.csv`.

Recovery check:

- Flashbots DNS resolved, Flashbots relay returned the expected HTTP 405 to a
  plain HEAD request, and Native endpoint was reachable.
- The new router process is observing blocks and writing rows again.
- No submit, included, missed, stale, NativeCallFailed, or insufficient-funds
  event was present in the new CSV at the time of the check.

## 2026-06-11 15:35 +08 - Multi-Leg Wallet Balance Check

Observation:

- Checked mainnet balances at block `25292752`.
- Multi-leg executor/profit wallet
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8` held about
  `0.025141302328 ETH` and zero WETH/USDC/USDT/DAI.
- Deployed `MultiLegMorphoNativeArb`
  `0x52497244d29803F72853FF5Bc5d9017514aA3f7E` held zero
  ETH/WETH/USDC/USDT/DAI.
- Documented owner wallet
  `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45` held about
  `0.041648696509 ETH`, `75.465043 USDC`, and `11.176023 USDT`.

Conclusion:

- Morpho flash-funded multi-leg execution does not require prefunding principal
  tokens into the contract, but live submit reliability is currently ETH-budget
  constrained because gas max-cost and direct builder payments are funded from
  the executor wallet / transaction value.

## 2026-06-07 - Documentation Baseline

Change:

- Added project management docs:
  - `AGENTS.md`
  - `docs/PROJECT_STATE.md`
  - `docs/RUNBOOK_LIVE.md`
  - `docs/strategies/callback-single-exec.md`
  - `docs/strategies/callback-router.md`
  - `docs/strategies/native-aggregator.md`

Reason:

- Improve project continuity across conversations.
- Reduce hallucination by requiring local docs, logs, CSVs, diagnostics, and
  chain data before making claims.
- Make material live/code/experiment changes auditable.

Current observed live state:

- Router callback process observed running as pre5.5 bribe85 same-nonce size
  variants.
- Curve router and aggregator live processes also observed running.

Next:

- Keep this log updated when live parameters, code, tmux sessions, or experiment
  conclusions change.

## 2026-06-07 - Live Parameter Documentation Rule

Change:

- Clarified that live parameters in static docs are last-observed orientation,
  not the source of truth.
- Added a rule that current live parameters must be verified from `ps`/tmux and
  latest logs before operational claims or restarts.

Reason:

- Router parameters such as pre-block timing, bribe share, thresholds, and size
  variants are changed frequently.
- Static parameter lists can become misleading if treated as authoritative.

Result:

- `docs/PROJECT_STATE.md` now labels current live processes as volatile.
- `AGENTS.md` now has a "Live Parameter Source Of Truth" rule.

## 2026-06-08 - Automatic Documentation Update Rule

Change:

- Strengthened `AGENTS.md` so assistants must proactively update docs after
  material code, live parameter, watchdog, strategy logic, or experiment
  conclusion changes.
- Added Curve router strategy context:
  `docs/strategies/callback-curve-router.md`.
- Added the Curve router strategy note to the required context-load list.

Reason:

- The user should not need to remind the assistant to keep project docs current.
- Curve router work is now important enough to have its own strategy document.

Observed local state:

- User reported recent manual edits to the Curve router path.
- Recent mtimes showed `callback_curve_router_monitor.py` and
  `optimizer/callback_curve_router_detector.py` changed on 2026-06-08.

Next:

- Review/test the user-edited Curve router code before treating it as a known
  good live version.

## 2026-06-17 - Claude-Owned Folder Boundary

Change:

- Added `claude_okx_like_router/` to `AGENTS.md` as a Claude-owned folder that
  Codex must not edit, refactor, lint, reformat, move, or clean up by default.
- Recorded that Codex may read the ownership marker but should ask for explicit
  confirmation before any write inside that folder.

Reason:

- The user is letting Claude develop an isolated OKX-like router in parallel.
- Codex and Claude should not overwrite or reshape each other's work.

Observed local state:

- `claude_okx_like_router/CLAUDE_OWNED_DO_NOT_EDIT.md` exists and declares the
  folder autonomous and Claude-owned.


## 2026-06-08 - External Native/Aggregator Reference Transactions

Observation:

- Analyzed two successful external Ethereum txs from 2026-06-06 05:01:59 UTC,
  both in block `25256120`:
  - `0x36f8a3090efdd0b9b9e5d1d8293c365e95f021926058127ac2f2788ba1e41591`
  - `0x4c86576fd753ec546f8a185c1e417754e5fe42eafae199331653315da694a751`
- Both used selector `0x601881f3`, Morpho Blue flash liquidity, a custom bot
  proxy/implementation pair, aggregator routing, Uniswap V4/V3, and Native RFQ
  path components.
- Both paid zero priority fee; effective gas price equaled the block base fee
  (`0.309883223` gwei).
- Follow-up trace analysis of
  `0x4c86576fd753ec546f8a185c1e417754e5fe42eafae199331653315da694a751`
  showed a direct builder payment of `0.081815492829 ETH` to Titan Builder, so
  zero priority fee did not mean zero builder incentive.

Conclusion:

- These are useful references for Native/aggregator arb design because they
  show profitable stablecoin-returning executions can be bundled into a single
  Morpho flashLoan callback while using multiple aggregator/DEX legs.
- Receipt/log evidence shows approximate stablecoin gross profit of about
  `122` for the larger 4.17M-gas tx and about `415` for the 1.52M-gas tx,
  before the tiny ETH gas cost.

Follow-up Native-specific finding:

- Both txs used the same Native subpath:
  `DexRouter -> NativePmmAdapterV3 -> Native CreditVault ->
  NativePmmAdapterV3 -> DexRouter`.
- `0x4c86576fd753ec546f8a185c1e417754e5fe42eafae199331653315da694a751`:
  `118.41897422 WETH -> 179,005.588946 USDT`.
- `0x36f8a3090efdd0b9b9e5d1d8293c365e95f021926058127ac2f2788ba1e41591`:
  `122.80005708 WETH -> 185,642.103285 USDT`.
- Native docs describe this as credit-based PMM liquidity: the Credit Pool
  supplies inventory and PMMs settle atomically through the Swap Engine.

## 2026-06-08 - External Native Buy / Uniswap Sell Reference

Observation:

- Analyzed successful Ethereum tx
  `0xb5ae8be5c941a65fa84d04c1b6769c3b78125bd1333b08580225057395e67167`
  from 2026-05-23 07:50:59 UTC.
- The tx used the same custom bot selector `0x601881f3`, Morpho Blue flash
  liquidity, LI.FI/DexAggregator, Native CreditVault, and Uniswap V3
  USDC/WETH.
- Native leg: `287,869.289034 USDC -> Native CreditVault ->
  142.77602080 WETH`.
- Uniswap leg: `142.69044608 WETH -> Uniswap V3 USDC/WETH 0.05% ->
  287,854.607743 USDC`.
- The tx paid zero priority fee but included a direct `0.010288510195 ETH`
  payment to BuilderNet.

Conclusion:

- This is a compact reference for the reverse direction:
  buy WETH via Native/CreditVault, then sell WETH on Uniswap V3.
- It is closer to the project's native-vs-Uni arbitrage line than the larger
  multi-stablecoin PSM examples.

## 2026-06-08 - Proposed Independent Multi-Leg Morpho/Native Strategy

Direction:

- User wants a new independent strategy line inspired by external successful
  txs, especially
  `0x4c86576fd753ec546f8a185c1e417754e5fe42eafae199331653315da694a751`.
- The desired shape is Morpho flash liquidity plus pre-funded working capital,
  multi-venue execution, multi-token profit accounting, and Native as an
  important final depth/pricing outlet.
- Candidate venues include LI.FI Diamond, DexAggregator/DexAggregatorCore,
  Uniswap V3, Uniswap V4 PoolManager, LitePSM/Sky PSM, DAI, WETH, USDC, USDT,
  and Native CreditVault/PMM routing.

Safety boundary:

- This should be implemented as a new isolated contract/monitor/executor path
  and must not alter existing callback router, curve router, or current
  aggregator live processes.
- First milestone should be shadow/dry-run and local fork tests, not live
  submission.

Detector scope update:

- Initial detector should use finite templates, not a universal route search.
- Template A: `USDT/USDC -> LI.FI/DexAggregator -> USDC/DAI via PSM ->
  DAI/WETH -> Native WETH/USDT`.
- Template B: `USDC -> Native/CreditVault -> WETH -> Uniswap V3/V4 -> USDC`.
- Reason: these two shapes match the external references and keep the first
  implementation bounded enough to validate quote freshness, calldata, fork
  simulation, Native settlement, and multi-token profitability before broad path
  search.

Scope refinement:

- User is comfortable with a more capable Opus-assisted implementation and
  online research.
- Treat Template A/B as template families rather than two rigid hard-coded
  paths: Opus may research venue interfaces, contract addresses, quote APIs, fee
  tiers, route variants, and split possibilities.
- Keep the guardrail that Native is a required major pricing/depth leg and the
  first detector should avoid fully unconstrained graph search.

## 2026-06-08 - Multi-Leg Morpho/Native Line Implemented (shadow/fork only)

Change:

- Added a new INDEPENDENT strategy line. No existing live process, callback
  router, curve router, or aggregator code path was modified. Live processes
  were not started, stopped, or restarted.
- New files:
  - `contracts/src/MultiLegMorphoNativeArb.sol` - venue-agnostic Morpho flash
    callback executor: generic `RouteStep[]`, pre-funded working capital,
    multi-token balance/profit-basket gate, multi-token sweep, direct builder
    payment (coinbase or explicit recipient, hard-capped), allowlists
    (target/token/spender/optional selector), owner+executor auth, no
    delegatecall, exact auto-reset approvals.
  - `contracts/script/DeployMultiLegMorphoNativeArb.s.sol` - deploy + allowlist
    seed with confirmed mainnet addresses.
  - `contracts/test/MultiLegMorphoNativeArb.t.sol` - mock unit tests.
  - `optimizer/multileg_morpho_native_detector.py` - Template-Family A/B shadow
    detector with offline synthetic mode + live adapter scaffolding and CSV/JSONL
    diagnostics. Shadow only; never submits.
  - `executor/multileg_morpho_native_executor.py` - candidate -> `ExecuteParams`
    calldata builder + dry-run/fork simulator. Submit is double-gated
    (`--live-submit` + `MULTILEG_I_UNDERSTAND_LIVE=1`) and relay wiring is left
    intentionally unimplemented.
  - `docs/strategies/multileg-morpho-native.md` - full strategy note.

Addresses confirmed via official docs / Etherscan:

- Morpho Blue `0xBBBB...FFCb` (free flash loan), LI.FI Diamond
  `0x1231DEB6...F4EaE`, LitePSM USDC `0xf6e72Db5...53042`, Uni V4 PoolManager
  `0x0000...08A90`, Uni V3 SwapRouter `0xE592...1564`.

Verification (no live trade, no relay):

- `solc 0.8.20` compiles contract (15.7 KB) + tests + deploy script, 0 errors.
- Mock test logic executed on in-process `py-evm`: 9/9 safety checks pass.
- Executor `executeArb` calldata round-trips against the compiled contract ABI.
- Detector offline scan produces ranked Family A/B candidates with size-grid,
  economics, and reject reasons; live scan degrades gracefully to disabled
  adapter reasons.

Limitations / next:

- No live submission. Uni V3 quoting, LI.FI/DexAggregator/Uni V4 calldata are
  disabled stubs with TODOs. LitePSM fees assumed zero (verify on-chain). Next
  milestone: mainnet-fork test replaying the reference Native leg.

## 2026-06-08 - Review of Multi-Leg Morpho/Native Scaffold

Findings:

- Foundry mock suite runs locally: `forge test --match-contract
  MultiLegMorphoNativeArbTest -vv` passed 16/16 tests.
- Offline detector runs and writes 12 candidates / 12 JSONL rows.
- Current default Python environment cannot run the executor CLI because
  `eth_abi`, `eth_utils`, and `web3` are not installed. `requirements.txt`
  lists `web3`, which should pull these transitively when installed, but the
  repo needs an explicit dependency/bootstrap check before claiming executor
  self-check works out of the box.
- Live Native buy-side quote logic in
  `optimizer/multileg_morpho_native_detector.py` estimates WETH from best price
  and does not invert the full VWAP spend budget, so Template B live shadow can
  overstate WETH output under slippage. Fix before trusting live Native
  buy-side candidates.
- Executor balance checks only require repay + minimum profit and do not include
  a starting working-capital baseline. If pre-funded inventory is used, off-chain
  params must include baseline balances or the route may silently consume working
  capital while still passing the minimum-profit gate.

Next direction:

- User's desired final effect is a complex Native-constrained aggregator route
  graph, not only two simple A/B paths. Aggregators, PSM, Uniswap V3/V4, and
  Native may form multi-hop, split, and merge paths, but Native must be a
  required major pricing/depth leg for every executable candidate.

## 2026-06-08 - Native-Constrained Graph Foundation Implemented

Change:

- Updated `MultiLegMorphoNativeArb` to support execution-start balance snapshots
  and `minProfitDelta` checks, protecting pre-funded USDC/USDT/DAI/WETH working
  capital from being silently consumed.
- Added `ExecuteParams.requiredTarget` so the executor can enforce that the
  Native firm-quote/router target appears in route steps.
- Fixed Native buy-side shadow pricing to consume an exact stable budget across
  orderbook levels instead of estimating WETH output from best price.
- Added Native notional/share diagnostics and rejection gates so routes with no
  Native leg or dust-sized Native legs are rejected.
- Updated executor ABI encoding and default balance checks to protect all core
  token baselines and require the Native target.
- Added explicit `eth-abi` / `eth-utils` dependencies and an executor import-time
  bootstrap hint.

Verification:

- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19 tests
  passed.
- `python3 -m unittest tests.test_multileg_morpho_native_detector`: 5/5 tests
  passed.
- Offline detector writes candidates with Native role/notional/share fields.
- Executor encode-only passes under `/Users/wangjiashu/quant_env/bin/python` for
  Family A and Family B; default `python3` now reports a friendly dependency
  installation hint if `eth_abi` is missing.

Remaining:

- Real LI.FI/DexAggregator/OKX/1inch and Uni V4 calldata remain disabled stubs.
- Uni V3 live QuoterV2 and PSM on-chain fee reads still need implementation
  before fork/live trust.

## 2026-06-08 - Multi-Leg Uni V3 Live Shadow Quoting Wired

Change:

- Added a read-only Uni V3 QuoterV2 adapter to
  `optimizer/multileg_morpho_native_detector.py`. Live shadow mode can now test
  configured fee tiers (`500,3000,10000` by default), choose the best
  `amountOut`, and pass the selected fee to the executor's existing
  `exactInputSingle` calldata builder.
- Added `--rpc` / `MULTILEG_RPC_URL` / `ETH_RPC_HTTP` and `--univ3-fees` /
  `MULTILEG_UNIV3_FEES` detector controls. The RPC is quote-only; no signing or
  submission path was added.
- Updated LitePSM live pricing to read `tin()`/`tout()` when RPC/web3 is
  available; otherwise diagnostics explicitly mark the zero-fee fallback.
- Fixed Template B accounting so the Native quote token remains the input /
  flash token and the Uni V3 exit sells back into that same token instead of
  hard-coding USDC.
- Updated executable diagnostics so detector candidates recognize venues whose
  calldata is safely built by the executor (`LitePSM`, `UniV3`, `Native`).

Verification:

- `python3 -m unittest tests.test_multileg_morpho_native_detector`: 8/8 tests
  passed.
- `python3 -m optimizer.multileg_morpho_native_detector --offline --quiet ...`:
  passed and wrote offline diagnostics.
- `python3 -m optimizer.multileg_morpho_native_detector --live --enable-psm
  --enable-univ3 --quiet --families B --size-grid 1000 ...`: passed without RPC
  and produced adapter-level reject reasons rather than guessed quotes.
- `python3 -m optimizer.multileg_morpho_native_detector --live --enable-psm
  --enable-univ3 --rpc http://127.0.0.1:9 --families A --size-grid 1000 ...`:
  passed with explicit `web3_missing` / `rpc_fee_read_failed` diagnostics.
- `/Users/wangjiashu/quant_env/bin/python -m
  executor.multileg_morpho_native_executor --encode-only --family B ...`: ABI
  round-trip passed.
- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19 tests
  passed.

Remaining:

- No live submit path was wired and no live process was changed.
- Uni V3 quoting still needs a real RPC mainnet-fork route replay with Native
  firm-quote calldata before live trust.
- LI.FI / DexAggregator(Core) / OKX or 1inch aggregator legs and Uni V4 remain
  disabled stubs until quote + calldata builders are fork-verified.

## 2026-06-08 - Multi-Leg Live Shadow + Fork Sanity Verification

Change:

- Added `NativeQuoteAdapter.close()` and closed the Native RFQ client in the
  detector `run()` cleanup path. This removes the unclosed `aiohttp` session
  warning observed during live shadow scans.

Verification:

- Current live tmux/process state was checked first; existing callback router,
  curve router, and aggregator live processes were not changed.
- `python3 -m unittest tests.test_multileg_morpho_native_detector`: 8/8 tests
  passed.
- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19 tests
  passed.
- Live shadow with real Native orderbook + PSM + Uni V3 QuoterV2 over
  `size-grid=1000,5000,25000` wrote
  `diagnostics/multileg_live_shadow_20260608_164651.jsonl` with no session
  warning after the cleanup fix.
- Family B produced executable quoted routes
  `USDT -> Native -> WETH -> UniV3 -> USDT`; current sampled market was
  unprofitable after gas/bribe assumptions (`net` about `-23` to `-42` USDT
  across the tested sizes), which is the correct behavior for shadow ranking.
- Family A remained rejected at the USDT->USDC stable conversion because
  DexAggregator/LI.FI calldata builders are still intentionally disabled stubs.
- A local anvil mainnet fork was started, the MultiLeg contract deployed
  successfully, and key allowlist state was verified on the fork:
  Morpho address, USDC/USDT token allowlist, Uni V3 target/spender, and LitePSM
  target.
- On the fork, LitePSM `tin()`/`tout()` both returned `0`; Uni V3 QuoterV2
  returned a WETH->USDT fee-3000 quote successfully. Temporary fork
  broadcast/cache artifacts were removed afterwards.

Remaining:

- This is still not a full fork replay of a real Native firm-quote route. The
  Native `/firm-quote` calldata schema and router target must be confirmed, then
  allowlisted on a fork before route-level `eth_call` can be trusted.
- Aggregator/LI.FI/OKX/1inch and Uni V4 route builders remain the next blocking
  pieces for Family A and richer multi-leg graphs.

## 2026-06-08 17:16 +08 - Multi-Leg Family A Aggregator Calldata Bridge

Change:

- Wired bounded DexAggregator exact-swap support for the independent
  multi-leg Morpho + Native line. The detector can now call generic
  `swap_exact_in` methods on 1inch, 0x, and OKX clients for non-Native
  bounded legs, reject any aggregator route that appears to include Native, and
  preserve executable target/spender/calldata/value metadata.
- Added generic exact-in quote/swap wrappers to `feeds/oneinch_client.py`,
  `feeds/zerox_client.py`, and `feeds/okx_client.py` while preserving their
  existing narrow methods.
- Added executor `DexAggregator` calldata passthrough builder. It does not
  synthesize calldata; it consumes detector-provided exact-swap calldata and
  supports separate call target and approval spender.
- Added OKX DexRouter `0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183` to the
  multi-leg deploy allowlist alongside OKX approval spender
  `0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f`.
- Upgraded detector JSONL diagnostics to include raw amounts and executable
  metadata, and added executor `--candidate-jsonl` / `--candidate-index` so a
  live-shadow candidate can be ABI-encoded without rebuilding the route.
- Connected executor `--native-mode live` to the existing `NativeRFQClient`
  for submit-time/fork-simulation firm quote retrieval. Default remains
  offline and no live submit path was wired.

Verification:

- Existing live tmux/process state was inspected before edits. Callback router,
  curve router, and aggregator live processes were not stopped, restarted, or
  reconfigured.
- `python3 -m py_compile feeds/oneinch_client.py feeds/zerox_client.py
  feeds/okx_client.py optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_executor.py
  tests/test_multileg_morpho_native_detector.py
  tests/test_multileg_morpho_native_executor.py`: passed.
- `python3 -m unittest tests.test_multileg_morpho_native_detector`: 10/10
  tests passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_executor`: 2/2 tests passed.
- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19 tests
  passed.
- Live shadow with `--live --enable-native --enable-psm --enable-univ3
  --enable-aggregator --families A --size-grid 1000,5000` wrote
  `diagnostics/multileg_live_family_a_agg_20260608_171358.jsonl`.
  Row 1 produced an executable, non-rejected route
  `USDT -> DexAggregator(OKX) -> USDC -> LitePSM -> DAI -> UniV3 -> WETH -> Native -> USDT`.
  The sample was negative (`net_profit_usdc=-23.6824`) and should not be
  traded.
- Executor encode-only from that JSONL row produced 4 route steps and
  round-trip decoded successfully. The OKX step used target
  `0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183`, approval spender
  `0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f`, and 1668 bytes of exact-swap
  calldata.

Remaining:

- No live transaction was sent. The `submit()` path remains intentionally
  unwired and double-gated.
- Native in encode-only mode still uses the explicit placeholder target; full
  trust requires `--native-mode live` on a mainnet fork, adding the firm-quote
  Native router target to the allowlist, and replaying the whole
  aggregator/PSM/Uni/Native route.
- LI.FI and Uni V4 builders remain disabled stubs.

## 2026-06-08 17:32 +08 - Full Family A Fork Replay Passed

Change:

- Added `executor/multileg_morpho_native_fork_replay.py`, a fork-only harness
  for the complex Family A path:
  `USDT -> DexAggregator(OKX) -> USDC -> LitePSM -> DAI -> UniV3 -> WETH -> Native -> USDT`.
- The harness deploys or uses a fork `MultiLegMorphoNativeArb` contract,
  generates a fresh Family A candidate with that contract as taker, fetches a
  live Native firm quote, allowlists exact step targets/spenders on the fork,
  funds a USDT loss buffer from an impersonated fork account, and runs
  `eth_call + estimate_gas`.
- Fixed executor Native firm-quote async handling for Python 3.14 by creating
  an event loop when none exists.
- Fixed an executable-chaining issue found during replay: aggregator exact-in
  swaps may fill below the optimistic provider quote, so the detector now uses
  slippage-adjusted min-out as `LegQuote.amount_out_raw` for DexAggregator legs
  and preserves the optimistic quote in `extra["quoted_amount_out_raw"]`.
- Set fork replay harness Uni V3 slippage default to `0` because the following
  Native firm quote consumes the quoted WETH amount exactly.

Verification:

- Existing live tmux/process state was inspected first. Callback router, curve
  router, and aggregator live processes were not stopped, restarted, or
  reconfigured.
- Manual fork replay first exposed the aggregator optimistic-output issue:
  Step 1 LitePSM reverted with `ERC20: transfer amount exceeds balance` when it
  tried to consume more USDC than OKX actually delivered.
- After the min-out fix, full harness replay passed on a local Anvil mainnet
  fork:
  - summary: `diagnostics/multileg_fork_replay_summary_20260608_173224.json`
  - candidate: `diagnostics/multileg_fork_replay_candidate_20260608_173227.jsonl`
  - route: `USDT -> OKX -> USDC -> LitePSM -> DAI -> UniV3 -> WETH -> Native -> USDT`
  - fork contract: `0x67Ef37B97571704e23C891e29117759918880a76`
  - Native firm-quote target: `0xa540ec8C73322200d68E1B86c471A5C850854f22`
  - Morpho flash amount: `1000 USDT`
  - fork-only USDT buffer: `100 USDT`
  - `eth_call ok=true`
  - `estimate_gas=1,355,408`
  - `executeArb` calldata size: `5700` bytes
- `python3 -m py_compile optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_executor.py
  executor/multileg_morpho_native_fork_replay.py
  tests/test_multileg_morpho_native_detector.py
  tests/test_multileg_morpho_native_executor.py`: passed.
- `python3 -m unittest tests.test_multileg_morpho_native_detector`: 10/10
  tests passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_executor`: 2/2 tests passed.
- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19 tests
  passed.

Remaining:

- This replay proves calldata compatibility, approvals, Native firm-quote
  execution, and Morpho flash repayment mechanics on a fork. It does **not**
  prove profitability because the market sample was negative and the harness
  used relaxed balance checks plus a fork-only loss buffer.
- Strict balance/profit mode should be tested only when the detector finds a
  positive candidate or when explicitly validating pre-funded baseline behavior.
- LI.FI and Uni V4 remain disabled stubs.

## 2026-06-09 09:55 +08 - Family A Strict Stable-to-DAI Planner

Change:

- Upgraded `optimizer/multileg_morpho_native_detector.py` Family A from one
  fixed prefix into a bounded strict stable-to-DAI planner.
- New Family A prefixes now compete as peer candidates:
  - `USDC -> LitePSM -> DAI`
  - `USDT -> DexAggregator -> USDC -> LitePSM -> DAI`
  - `USDT -> DexAggregator -> DAI`
  - `USDC -> DexAggregator -> DAI`
- `MultiLegDetector.scan()` now emits all Family A candidates for each size,
  while `_template_a()` remains as a compatibility helper returning the best
  candidate.
- Added `--family-a-input-tokens` / `MULTILEG_FAMILY_A_INPUT_TOKENS` so
  operators can explicitly scan `USDT,USDC`; blank keeps the current Native
  quote token only.
- Strengthened the Native-inside-aggregator strict guard with a local fallback
  scanner for known Native labels/addresses when optional 1inch client
  dependencies are not importable.
- Relaxed `executor/multileg_morpho_native_fork_replay.py` selection from the
  single `DexAggregator -> LitePSM -> UniV3 -> Native` reference sequence to any
  strict Family A shape with a bounded DexAggregator/LitePSM prefix, `DAI ->
  UniV3 -> WETH`, and a final explicit `Native -> input stable` outlet.

Verification:

- Existing live tmux/process state was inspected first. Callback router, curve
  router, and aggregator live processes were not stopped, restarted, or
  reconfigured.
- `python3 -m py_compile optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_fork_replay.py
  tests/test_multileg_morpho_native_detector.py`: passed.
- `python3 -m unittest tests.test_multileg_morpho_native_detector`: 12/12
  tests passed.
- `/Users/wangjiashu/quant_env/bin/python -m py_compile
  optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_executor.py
  executor/multileg_morpho_native_fork_replay.py
  tests/test_multileg_morpho_native_detector.py
  tests/test_multileg_morpho_native_executor.py`: passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_detector`: 12/12 tests passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_executor`: 3/3 tests passed.
- Offline Family A strict scan with `--family-a-input-tokens USDT,USDC`,
  relaxed gas/native gates, and `--size-grid 1000` produced 4/4 executable
  variants.
- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19 tests
  passed.

Remaining:

- No live transaction was sent. The multi-leg live submit path remains unwired.
- LI.FI and Uni V4 remain disabled stubs.
- The next real proof is a strict fork replay on a fresh positive Family A
  candidate, without relaxed balance checks or fork-only loss buffer.

## 2026-06-09 09:57 +08 - Included Router Native Fill Slippage Check

Analysis:

- Reviewed the two historical included callback router transactions:
  - `0x1e7c35f47eae368f25a5657b7e5510dcb33715d57ea5436c971ab3493cca187b`
  - `0xee475e89d7952fd0997b94679173668c48471a3e1fb09c00bce6f134460197c1`
- Data sources:
  - `logs/callback_router_live_router_live_screen450k_prio3_20260603_220434.log`
  - `reports/callback_router_live_screen450k_prio3_20260603_220434.csv`
  - Mainnet receipts and decoded `executeRouterCallbackArb` / Native
    `tradeRFQT` calldata.

Findings:

- Native firm quote execution had no observed amount slippage in either
  included transaction. The decoded Native `tradeRFQT` amount fields matched
  the on-chain ERC20 transfers exactly:
  - First tx Native legs:
    - `39554.660407 USDC -> 21.619645980949155 WETH`
    - `6183.805393 USDC -> 3.3799446485750635 WETH`
  - Second tx Native leg:
    - `13052.892500 USDC -> 7.249999999958025 WETH`
- The small difference between CSV expected gross and actual emitted token
  profit came from Uniswap-side final output/state movement, not Native:
  - First tx expected gross `23.121068 USDC`; on-chain token profit
    `23.045029 USDC`; difference `-0.076039 USDC`.
  - Second tx expected gross `9.287692 USDC`; on-chain token profit
    `9.287327 USDC`; difference `-0.000365 USDC`.

Operational conclusion:

- For these included samples, Native firm quote calldata behaved as a true firm
  amount fill once included. The remaining execution drift to monitor is the
  Uniswap output versus local pool-state pricing and the usual gas/bribe cost,
  not Native fill slippage.

## 2026-06-09 10:16 +08 - Included Curve Router Native Fill Slippage Check

Analysis:

- Reviewed newly included Curve router transaction:
  - `0xeaba07b6169f94e63f354fb19c1de6b6099bd80b23b56b2ed14ea14875467207`
- Data sources:
  - `logs/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260608_211804.log`
  - `reports/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260608_211804.csv`
  - Mainnet receipt and decoded `executeCurveRouterCallbackArb` / Native
    `tradeRFQT` calldata.

Findings:

- The included route was final `USDC`, one leg, `USDC 0.01%:3.3000W(100.0%)`.
  `opposite_quote_out = 0` and emitted `oppositeConverted = 0`, so this fill
  did not actually use Curve conversion despite running through the Curve
  router contract.
- Native firm quote execution had no observed amount slippage:
  - Decoded Native order: `5595.966349 USDC -> 3.3002725007610176 WETH`.
  - On-chain ERC20 transfers matched exactly:
    `5595.966349 USDC -> 3.3002725007610176 WETH`.
- Uniswap output was slightly below the CSV estimate:
  - CSV expected same-quote output: `5602.204027 USDC`.
  - On-chain pool output: `5602.203858 USDC`.
  - Difference: `-0.000169 USDC`.
- Final emitted token profit was `6.237509 USDC` versus CSV expected gross
  `6.237678 USDC`.
- Wallet-level estimate using receipt gas:
  - Gas used: `374,510`.
  - Bribe: about `2.992902 USDC`.
  - Actual gas cost estimate: about `2.524082 USDC`.
  - Actual post-gas/post-bribe net: about `0.720525 USDC`.

Operational conclusion:

- This Curve-router included sample confirms the same pattern as the earlier
  router fills: Native firm quote calldata filled at the signed amount. The
  small execution drift came from Uniswap output, not Native slippage. It also
  shows that Curve-router live can include opportunities that degenerate to a
  same-quote single-pool route.

## 2026-06-09 10:55 +08 - Multi-Leg Family A DAI-to-WETH Peer Planner

Change:

- Extended the independent multi-leg Morpho + Native shadow/fork line only; no
  live tmux/watchdog process was stopped, restarted, or reconfigured.
- `optimizer/multileg_morpho_native_detector.py` now pairs every strict
  stable-to-DAI prefix with a bounded `DaiToWethPlan` peer set:
  `DAI -> UniV3 -> WETH` and `DAI -> DexAggregator -> WETH`.
- The detector still rejects any aggregator route that appears to contain
  Native, so Native remains the explicit final outlet:
  `WETH -> Native -> USDT/USDC`.
- `executor/multileg_morpho_native_fork_replay.py` now accepts strict Family A
  fork-replay candidates where the DAI-to-WETH buy leg is either Uni V3 or
  DexAggregator.

Verification:

- `python3 -m py_compile optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_fork_replay.py
  tests/test_multileg_morpho_native_detector.py
  tests/test_multileg_morpho_native_executor.py`
- `python3 -m unittest tests.test_multileg_morpho_native_detector`: 13/13
  passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_detector
  tests.test_multileg_morpho_native_executor`: 16/16 passed.
- Offline Family A smoke scan with `--family-a-input-tokens USDT,USDC` and
  relaxed gas/native gates produced 8 candidates: four stable-to-DAI prefixes
  crossed with Uni V3 or DexAggregator DAI-to-WETH buy legs, all ending in
  Native.
- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19 passed.

Remaining:

- LI.FI and Uni V4 remain disabled stubs until their quote + calldata builders
  are fork-verified.
- The next practical milestone is a positive strict fork replay without
  relaxed balance/profit checks or fork-only loss buffer.
## 2026-06-09 11:05 +08 - Project-Wide Included Transaction Ledger

Change:

- Added `docs/INCLUDED_TX_LOG.md` as the single project-wide ledger for any
  on-chain included transaction, regardless of strategy.
- Recorded the confirmed Curve-router-contract included transaction
  `0xeaba07b6169f94e63f354fb19c1de6b6099bd80b23b56b2ed14ea14875467207`
  with route, size, gas, bribe, submit timing, and evidence paths.
- Added placeholders for the two earlier known included callback-router
  transactions already listed in `docs/PROJECT_STATE.md`.

Operational note:

- Going forward, whenever any method produces an included on-chain transaction,
  append a structured entry to `docs/INCLUDED_TX_LOG.md` in addition to any
  strategy-specific or experiment-log notes.

## 2026-06-09 11:37 +08 - Multi-Leg RoutePolicy And Shape Diagnostics

Change:

- Extended only the independent multi-leg Morpho + Native shadow/fork line; no
  live tmux/watchdog process was stopped, restarted, or reconfigured.
- `optimizer/multileg_morpho_native_detector.py` now annotates candidates with
  `shape_id`, stable-to-DAI shape, DAI-to-WETH shape, Native outlet shape,
  aggregator-leg count, estimated quote-call count, and venue booleans.
- Added `--route-policy shadow|hot`, `--hot-shapes`,
  `--max-aggregator-legs`, and `--max-quote-calls`. Hot policy prunes Family A
  shapes before quote construction so selected hot paths can reduce aggregator,
  Uni V3, and Native quote latency.
- Added `--out-summary-json` shape aggregation with best candidate index,
  per-shape viability/reject counts, quote-age averages, and a fork replay
  command hint.
- `executor/multileg_morpho_native_executor.py` now preserves detector shape
  metadata when loading candidate JSONL.

Verification:

- `python3 -m py_compile optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_executor.py
  tests/test_multileg_morpho_native_detector.py
  tests/test_multileg_morpho_native_executor.py`
- `python3 -m unittest tests.test_multileg_morpho_native_detector`: 15/15
  passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_detector
  tests.test_multileg_morpho_native_executor`: 18/18 passed.
- Offline smoke:
  - `--route-policy shadow` produced 8 Family A shapes.
  - selected `--route-policy hot --hot-shapes
    A.USDT.AGG_USDC_PSM_DAI.UNIV3_WETH.NATIVE_USDT` produced 1 shape.
  - default `--route-policy hot` produced 5 lower-latency shapes.
- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19
  passed.

Remaining:

- This is detector/executor metadata and pruning only. It does not submit
  transactions and does not automatically pick live shapes.
- Next step is to accumulate live shadow shape summaries, choose the best
  low-latency shape(s), then run strict fork replay on a positive candidate.

## 2026-06-09 11:42 +08 - Native Firm-Quote Docs Slippage Interpretation

Finding:

- Reviewed Native's Swap Aggregators guide. The guide describes `/firm-quote`
  as returning a committed price plus executable `txRequest.target`,
  `txRequest.calldata`, and `txRequest.value` for direct Native Router
  execution.
- This matches the decoded included callback-router and Curve-router samples:
  successful Native `tradeRFQT` legs filled at the signed amount. The observed
  small execution drift in those samples came from the Uniswap output side, not
  from Native changing the firm-quote fill amount.
- The docs expose diagnostic fields that should be captured for future missed
  or revert analysis: `amountIn`, `amountOut`, `amountOutMinimum`,
  `fallbackSwapDataArray`, `source`, `multiHop`, `deadlineTimestamp`,
  `amountInOffset`, and `amountOutMinimumOffset`.

Implication:

- For included fills, Native slippage is not currently the suspected loss
  source. For missed/reverted opportunities, focus on firm-quote freshness,
  deadline/order invalidation, PMM inventory, source/fallback routing, and the
  Uniswap/Curve legs separately.

## 2026-06-09 12:18 +08 - Failed Router Submit Native MinOut Slippage Finding

Finding:

- Re-checked failed same quote-token router submits instead of only included
  transactions.
- Existing diagnostic summary
  `diagnostics/router_native_transfer_traces/recent_50_missed_submit_slippage_summary.json`
  shows 50/50 sampled missed submits matched the Native firm-quote WETH and
  quote-token transfers at `target-1`, but only 6/50 matched at the actual
  target block. At the target block:
  - 28/50 had lower Native WETH transfer than expected.
  - 16/50 had zero Native WETH transfer observed.
  - Median target-block WETH slippage was about `-1434 bps`.
- Fresh traces for target `25277412` reproduced the same pattern:
  - `target-1`: exact match.
  - `target` / `target+1`: Native WETH output was about 11-12% lower than the
    WETH amount owed to Uniswap.
- Decoding recent submitted raw txs showed Native calldata selector
  `0x0947c2d9` carries both a buyer WETH amount and a lower
  `amountOutMinimum`. Across the checked recent submitted router bundles, the
  Native `amountOutMinimum` was consistently `-100 bps` versus the buyer WETH
  amount.

Implication:

- The failed submit issue is not explained by successful-fill behavior alone.
  The callback strategy requires exact WETH repayment to Uniswap. If Native
  fills only above its internal `amountOutMinimum` but below the exact WETH
  owed to the Uniswap pool, the Native leg may progress inside the trace while
  the overall callback cannot complete and the bundle is missed.
- This makes Native calldata `amountOutMinimum` handling a primary debugging
  and potential fix area. Future diagnostics should preserve the full Native
  raw API response and explicitly log decoded `buyerTokenAmount` versus
  `amountOutMinimum`.

Timing addendum:

- For the same 50 missed-submit sample, measured from saved firm quote
  `fetched_at` to the target block:
  - Last firm quote to target block timestamp: median about `2.10s`, mean about
    `1.71s`.
  - Last firm quote to local `[BLOCK] #target seen` log: median about `8.54s`,
    mean about `8.73s`.
  - Per-target-block de-duplicated local seen median was also about `8.54s`.
- The chain timestamp number is not the operational latency; the local
  block-seen number better reflects how long the quote had to survive before
  the bot observed the target block had arrived. Exact target-block matches
  were much fresher locally, with median last-quote-to-local-seen about
  `7.29s`, versus about `8.71s` for partial underfills and `8.92s` for zero
  WETH-output cases.
- Follow-up correction: the current router monitor implements
  `pre-block-seconds` as `wait = block_seconds - pre_block_seconds` after a new
  block is observed, not as a dynamic prediction of the next slot. With
  `block_seconds=12` and `pre_block_seconds=5.5`, it waits `6.5s` after the
  previous block. For the 18 target blocks represented in the 50-sample set,
  local previous-block-to-target-block intervals had median about `16.6s`, so
  the cycle actually started about `10.1s` before the target block on median
  rather than `5.5s`.
- Additional submit-timing check on the same 50 missed router submit variants:
  `submit -> local target block seen` was much shorter than quote age:
  `n=50`, min `2.084s`, p25 `2.713s`, median `2.929s`, mean `2.957s`,
  p75 `3.320s`, max `3.811s`. Aggregated by target block (`n=17`), the median
  was `2.963s`. Interpretation: relay submission happened with roughly
  2-4 seconds left, but firm quotes had already aged about 8-9 seconds by
  target block. The current evidence points more toward early quote acquisition
  / fixed-wait scheduling / Native soft-fill staleness than pure submit timing.
- On-chain timestamp correction: for the same 17 target blocks, direct RPC
  block-header timestamps gave `target.timestamp - previous.timestamp = 12s`
  for every target. Therefore the previously observed local
  previous-block-to-target-block intervals of about `15-19s` are a local
  observation / polling / processing artifact and should not be used as the
  canonical Ethereum slot interval.

## 2026-06-09 12:32 +08 - Native API Key Rotation Confirmed

Change:

- User reported receiving a newly managed Native API key from Native/Cheng.
- Confirmed locally that `.env` variable `NATIVE_API_KEY` matches the newly
  provided key, using a redacted hash comparison only. The key value is not
  recorded in docs.

Operational note:

- Already-running live processes do not automatically reload `.env`; any
  router, curve-router, aggregator, or shadow process started before the key
  change must be restarted before it can use the new Native API key.

## 2026-06-09 11:47 +08 - Multi-Leg Live Shadow Started

Change:

- Started a new independent tmux session: `multileg_live_shadow`.
- This is detector-only live shadow, not live submit. No callback router,
  curve router, aggregator live process, watchdog, or live submit parameter was
  stopped or changed.
- Loop settings:
  - command: `optimizer.multileg_morpho_native_detector`
  - mode: `--live`
  - families: `A`
  - route policy: `shadow`
  - Family A inputs: `USDT,USDC`
  - size grid: `1000,5000,10000`
  - cadence: about 60 seconds between runs
  - outputs: `diagnostics/multileg_live_shadow_<timestamp>.csv`,
    `.jsonl`, and `_summary.json`
  - log: `logs/multileg_live_shadow.log`
- The detector uses an already configured contract address as aggregator taker
  for quote/calldata generation only; it does not sign or submit transactions.

First-run observation:

- Summary file: `diagnostics/multileg_live_shadow_20260609_114630_summary.json`.
- Candidate count: 24.
- Shape count: 8.
- Viable count under detector gates: 8.
- Best first-run shape:
  `A.USDT.AGG_DAI.AGG_WETH.NATIVE_USDT`.
- Best first-run net remained negative at about `-19.07 USDC`, so the first
  sample is useful for plumbing/shape stats but not a positive fork-replay
  candidate.

Next:

- Let the live shadow accumulate shape summaries, then aggregate by `shape_id`
  to choose a low-latency hot subset for strict fork replay.

## 2026-06-09 12:15 +08 - Multi-Leg Live Shadow Large Size Grid Restart

Change:

- Restarted the independent tmux session `multileg_live_shadow`.
- This remains detector-only live shadow, not live submit. No callback router,
  curve router, aggregator live process, watchdog, or live submit parameter was
  stopped or changed.
- Replaced the small research grid `1000,5000,10000` with
  `10000,25000,50000,100000,200000`.
- Wrapped each detector run in `caffeinate -dimsu` to keep the shadow process
  awake during long quote cycles.
- Output prefix changed to
  `diagnostics/multileg_live_shadow_large_<timestamp>.*`; log remains
  `logs/multileg_live_shadow.log`.

First large-grid observation:

- Summary file:
  `diagnostics/multileg_live_shadow_large_20260609_121344_summary.json`.
- Candidate count: 40.
- Shape count: 8.
- Viable count under detector gates: 6.
- Best first-run shape:
  `A.USDT.AGG_USDC_PSM_DAI.AGG_WETH.NATIVE_USDT`.
- Best first-run net remained negative at about `-49.21 USDC`.
- The two best viable shapes both used an aggregator DAI-to-WETH buy before the
  forced Native WETH outlet. Average quote age for the leading USDT shapes was
  about 16-17 seconds, so hot-mode shape pruning is likely necessary before any
  execution-path testing.

## 2026-06-09 13:58 +08 - Multi-Leg Live Shadow Large Grid Interim Results

Observation:

- The `multileg_live_shadow` detector-only tmux session remains running; no
  process was stopped or restarted for this check.
- As of the latest check, 66 large-grid summary files had accumulated under
  `diagnostics/multileg_live_shadow_large_*_summary.json`.
- Most broad-shadow samples remained negative: per-run best-net median was
  about `-48.25 USDC`, with p25 about `-51.20 USDC` and p75 about
  `-45.78 USDC`.
- One positive shadow sample appeared:
  `diagnostics/multileg_live_shadow_large_20260609_123235_summary.json`.
  Best route:
  `A.USDT.AGG_DAI.AGG_WETH.NATIVE_USDT`, size `10000`, route
  `USDT -> DexAggregator -> DAI -> DexAggregator -> WETH -> Native -> USDT`,
  gross edge about `227.61 USDC`, modeled gas cost `22.50 USDC`, and net about
  `102.55 USDC`.
- The same positive run also showed the Uni V3 DAI-to-WETH peer positive at
  about `73.19 USDC`, but the aggregator DAI-to-WETH peer was better.

Interpretation:

- This is a promising shadow signal, not yet an execution signal. It was one
  positive sample out of 66 broad-shadow runs, and later samples returned
  negative.
- The positive sample had quote age about `4.44s`, materially fresher than the
  usual broad-shadow leading-shape quote age around `16-17s`; this supports
  moving promising shapes into hot mode / fork replay instead of trusting broad
  shadow directly.
- Current leading shapes are still USDT-input paths; USDC-input Family A paths
  remained non-viable in this sample set because the configured Native quote
  side is USDT.

## 2026-06-09 14:08 +08 - Multi-Leg Hot Shadow With Auto Fork Replay

Change:

- Added `scripts/multileg_hot_shadow_replay_loop.sh`.
- Updated `executor/multileg_morpho_native_fork_replay.py` so replay-generated
  detector candidates can use `--route-policy hot`, `--hot-shapes`,
  `--max-quote-calls`, and `--max-aggregator-legs`.
- Started a local fork tmux session: `multileg_fork_anvil`.
- Started a separate detector-only hot tmux session:
  `multileg_hot_shadow_replay`.
- Did not stop or restart the existing broad `multileg_live_shadow` session,
  callback router, curve router, or aggregator live process.

Hot loop parameters:

- Shapes:
  `A.USDT.AGG_DAI.AGG_WETH.NATIVE_USDT` and
  `A.USDT.AGG_USDC_PSM_DAI.AGG_WETH.NATIVE_USDT`.
- Size grid: `10000,25000`.
- Route policy: `hot`.
- Family A inputs: `USDT`.
- Max aggregator legs: `2`.
- Max quote calls: `3`.
- Quote max age: `7000 ms`.
- Min net: `0 USDC`.
- Cadence: `15s` sleep between runs.
- Logs: `logs/multileg_hot_shadow_replay.log`.
- Detector outputs:
  `diagnostics/multileg_hot_shadow_<timestamp>.csv`,
  `.jsonl`, and `_summary.json`.
- Positive hot samples trigger fork-only replay summaries at
  `diagnostics/multileg_hot_replay_<timestamp>_summary.json`.

First observations:

- The first hot runs produced 4 candidates per run, as expected from 2 shapes x
  2 sizes.
- No positive hot sample appeared in the first checked runs. Candidates were
  rejected by the `min_net_usdc=0` profit gate, not by adapter failure.
- Example checked run:
  `diagnostics/multileg_hot_shadow_20260609_140743_summary.json` had 4
  candidates, 0 viable, and max net about `-49.88 USDC`.

Safety:

- This is still shadow/fork only. It does not sign, submit, or mutate mainnet
  state.

## 2026-06-09 14:18 +08 - Multi-Leg Hot Shadow Quote-Age And Cadence Update

Change:

- Updated `scripts/multileg_hot_shadow_replay_loop.sh`.
- Restarted only the `multileg_hot_shadow_replay` tmux session.
- Preserved the broad `multileg_live_shadow` session and the local
  `multileg_fork_anvil` fork.
- Changed hot `quote_max_age_ms` from `7000` to `24000` after the Native API key
  rotation, so stale-gate testing now allows quotes up to roughly two Ethereum
  slots.
- Changed hot post-run sleep from `15s` to `3s`.

Current hot loop interpretation:

- The loop still scans two shapes and two sizes, so each run has 4 candidates:
  `2 shapes x 2 size-grid entries`.
- The sleep is not block time; it is only the wait after a detector run
  completes. With the new `3s` sleep, observed hot starts moved to roughly
  `9-10s` apart, closer to one scan per 12s Ethereum slot.
- First post-change checked runs remained negative and did not trigger fork
  replay. No live submit path is wired.

## 2026-06-09 14:47 +08 - Multi-Leg ETH Basket Support In Executor

Change:

- Updated `executor/multileg_morpho_native_executor.py` so generated
  `ExecuteParams` include native ETH (`address(0)`) in the balance-check token
  basket and sweep-token basket.
- This lets the executor account for and sweep leftover ETH from tx value,
  Native/aggregator value flows, or builder-payment dust.
- No deployed contract or tmux process was changed. The running hot loop will
  pick up this executor behavior when it next triggers fork replay / execution
  from the updated code.

Clarification:

- ETH is not an ERC20 and has no ERC20 allowlist address. The contract already
  treats `address(0)` as native ETH for balance checks and sweeps, and skips the
  ERC20 `allowedToken` check for `address(0)`.

Verification:

- `/Users/wangjiashu/quant_env/bin/python -m py_compile
  executor/multileg_morpho_native_executor.py
  executor/multileg_morpho_native_fork_replay.py
  optimizer/multileg_morpho_native_detector.py`: passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_executor
  tests.test_multileg_morpho_native_detector`: 18/18 passed.
- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19 passed.

## 2026-06-09 15:03 +08 - Multi-Leg Hot Loop Block-Timestamp Scheduling

Change:

- Replaced the fixed-sleep `multileg_hot_shadow_replay` wrapper with
  `scripts/multileg_block_timed_hot_loop.py`.
- Restarted only the `multileg_hot_shadow_replay` tmux session; preserved
  `multileg_live_shadow`, `multileg_fork_anvil`, callback router live, and
  Curve router live sessions.
- The hot loop now reads the latest block timestamp through Web3, targets the
  next block, starts detection at `target_timestamp - 8s`, and cuts off
  detector/replay work at `target_timestamp - 2s`.
- Positive hot samples now pass the same detector JSONL candidate/index into
  fork replay instead of regenerating the route quote. Native firm quote
  calldata is still fetched once when building executable calldata.
- Added timeout guards so late detector or fork replay work is skipped instead
  of being treated as executable.

Current parameters:

- Hot shapes:
  `A.USDT.AGG_DAI.AGG_WETH.NATIVE_USDT` and
  `A.USDT.AGG_USDC_PSM_DAI.AGG_WETH.NATIVE_USDT`.
- Size grid: `10000,25000`.
- `quote_max_age_ms=24000`.
- `min_net_usdc=0`.
- Outputs moved to `diagnostics/multileg_hot_block_<timestamp>.*`.

Verification / observation:

- `bash -n scripts/multileg_hot_shadow_replay_loop.sh`: passed.
- `/Users/wangjiashu/quant_env/bin/python -m py_compile
  scripts/multileg_block_timed_hot_loop.py
  optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_fork_replay.py
  executor/multileg_morpho_native_executor.py`: passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_executor
  tests.test_multileg_morpho_native_detector`: 18/18 passed.
- First block-timed logs showed valid `observed`, `target`, `block_ts`, and
  window timing fields. The current two-shape / two-size / multi-provider hot
  detector often exceeded the 6s hot window and was skipped by the new
  `detector_timeout` guard. This means the next live-readiness task is quote
  latency reduction, not another final quote pass.

## 2026-06-09 15:22 +08 - Multi-Leg Hot Loop Compressed To OKX Single Shape

Change:

- Updated `scripts/multileg_block_timed_hot_loop.py` defaults:
  - aggregator providers: `okx` only
  - hot shape: `A.USDT.AGG_DAI.AGG_WETH.NATIVE_USDT` only
- Restarted only the `multileg_hot_shadow_replay` tmux session.
- Preserved broad `multileg_live_shadow`, `multileg_fork_anvil`, callback
  router live, and Curve router live sessions.
- Added `agg_providers=` to the hot loop startup log for clearer latency
  experiments.

Reason:

- The prior hot loop used two shapes, two sizes, and three aggregator providers
  (`1inch,0x,okx`), which implied many external exact-swap quote requests and
  repeatedly hit the 6s block window timeout.
- User-observed OKX UI routes can include LitePSM internally for stable-to-DAI
  swaps, so the explicit `USDT -> aggregator -> USDC -> LitePSM -> DAI` shape is
  kept for shadow/research but removed from the default hot path.

Observation:

- After restart, hot loop startup printed
  `hot_shapes=A.USDT.AGG_DAI.AGG_WETH.NATIVE_USDT` and `agg_providers=okx`.
- First checked runs completed instead of timing out, with roughly 6.7s left
  before the target block.
- Summary files showed 2 candidates per run (`1 shape x 2 sizes`) and no
  positive sample in the first checked runs.

## 2026-06-09 15:46 +08 - Multi-Leg Hot Shape Changed To Direct Stable->WETH

Change:

- Added a direct Family A shape to
  `optimizer/multileg_morpho_native_detector.py`:
  `A.USDT.AGG_WETH.NATIVE_USDT`.
- The new shape executes the compressed route
  `USDT -> DexAggregator -> WETH -> Native -> USDT`.
- DAI/PSM paths remain available for shadow/research comparison but are no
  longer required in the default hot path.
- Updated `executor/multileg_morpho_native_fork_replay.py` so fork replay
  accepts the two-leg direct route `[DexAggregator, Native]`.
- Updated `scripts/multileg_block_timed_hot_loop.py` default hot shape to
  `A.USDT.AGG_WETH.NATIVE_USDT`.
- Restarted only `multileg_hot_shadow_replay`; preserved broad
  `multileg_live_shadow`, `multileg_fork_anvil`, callback router live, and
  Curve router live sessions.

Reason:

- The strategy does not need to force DAI as an intermediate asset. The hot
  objective is to let OKX solve `stable -> WETH` locally and keep Native as the
  explicit final WETH outlet.
- The new Native API key / firm-quote context reduces the need for an extra
  final quote pass, so reducing route shape and quote latency is the priority.

Verification / observation:

- `/Users/wangjiashu/quant_env/bin/python -m py_compile
  optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_fork_replay.py
  scripts/multileg_block_timed_hot_loop.py`: passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_detector
  tests.test_multileg_morpho_native_executor`: 18/18 passed.
- One-shot live detector smoke for
  `A.USDT.AGG_WETH.NATIVE_USDT` generated 2 executable candidates over
  size grid `10000,25000`; both were unprofitable at the sampled moment.
- Restarted hot loop printed
  `hot_shapes=A.USDT.AGG_WETH.NATIVE_USDT` and `agg_providers=okx`; checked
  block-timed runs completed with roughly 6.9s remaining before target block
  and no positive sample yet.
## 2026-06-09 16:09 +08 - Adopt Native-Anchored Multi-Leg Hot Path Direction

Conclusion:

- External/Claude review correctly identified that the new Native API/key
  context changes the execution risk model. Native firm quotes should be treated
  as the locked anchor leg, while OKX/Uni/aggregator acquisition remains the
  moving leg.
- The current direct hot path still prices/builds `stable -> OKX -> WETH` first
  and fetches Native firm quote calldata later in the executor. That is now
  considered an intermediate implementation.

Target design:

- Stable-borrow direction: lock Native `N WETH -> M USDT` first, then find
  acquisition calldata that buys at least `N WETH` for less than
  `M - gas - bribe - margin`.
- WETH-borrow direction: lock Native `S USDT -> N WETH` first, then find
  calldata that sells enough borrowed WETH into at least `S USDT`, leaving
  WETH profit after Native buyback and flash repayment.
- Use WETH size grid `5,10,15,20,25,30,40,50,60,80,100,150` for the
  stable-borrow / Native-sell direction. Use a separate stable-budget grid for
  the WETH-borrow / Native-buy direction.
- Keep private submission only; final `eth_call` must include the exact
  aggregator calldata, locked Native calldata, planned builder payment, and
  on-chain profit gate.

Trading impact:

- Documentation-only direction update. No code, tmux session, watchdog command,
  live parameter, or submit path changed in this entry.

## 2026-06-09 16:45 +08 - Implement Native-Anchored Family AN Shadow/Fork Path

Change:

- Added optional Family AN in
  `optimizer/multileg_morpho_native_detector.py`.
- Family AN treats `--size-grid` as WETH sizes, locks a Native
  `WETH -> USDT` firm quote in the detector, and writes locked Native
  target/calldata/value into JSONL.
- Family AN gives OKX/DexAggregator a stable acquisition budget equal to locked
  Native output minus gas and `margin / (1 - bribe_share)`, so the configured
  `5 USDT` margin is post-bribe safety profit.
- Added executor support for consuming detector-supplied locked Native calldata
  without re-fetching Native firm quote.
- Added fork replay support for replayable AN candidates.
- Added `MULTILEG_HOT_FAMILIES`, `MULTILEG_ANCHORED_MARGIN_USDC`, and
  `MULTILEG_HOT_SIZE_ROTATE_COUNT` hot-loop controls. Defaults preserve the
  currently running A-shape hot shadow behavior.

Verification:

- `/Users/wangjiashu/quant_env/bin/python -m py_compile
  optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_executor.py
  executor/multileg_morpho_native_fork_replay.py
  scripts/multileg_block_timed_hot_loop.py`: passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_detector
  tests.test_multileg_morpho_native_executor`: 20/20 passed.
- Offline AN smoke over `5,10 WETH` produced 2 viable synthetic candidates with
  `net=5 USDT`, `bribe=5 USDT`, and route
  `USDT -> DexAggregator -> WETH -> Native -> USDT`.
- Live AN 5 WETH smoke locked Native `5 WETH -> 8385.072286 USDT`, gave OKX
  `8352.572286 USDT` acquisition budget, and correctly rejected because OKX
  returned only `4.974048 WETH` against the required `5 WETH`.
- Live AN full grid
  `5,10,15,20,25,30,40,50,60,80,100,150 WETH` produced no viable candidate and
  hit OKX HTTP 429 on later sizes, confirming hot mode should rotate only a few
  sizes per block.

Trading impact:

- No tmux session was restarted.
- No live submit path was wired or used.
- Current `multileg_hot_shadow_replay` continues running the old default
  `A.USDT.AGG_WETH.NATIVE_USDT` shadow/fork-only shape until explicitly
  restarted with AN env overrides.

## 2026-06-09 12:54 +08 - Restart Curve Router Live With Refreshed Environment

Change:

- Restarted only the `callback_curve_router_live` tmux watchdog so the running
  Curve router process reloads `.env`.
- Preserved the existing Curve router live parameters:
  - contract `0x799Acc7253537D59B873Bcf3e284236764cD8B1f`
  - `--submit`
  - `--pre-block-seconds 6`
  - `CALLBACK_BRIBE_SHARE=0.85`
  - `--screen-cost-gas-units 300000`
  - `--tx-gas-limit 1100000`
  - `--priority-fee-gwei 3`
  - `--min-screen-net-quote -10`
  - `--min-submit-net-quote 0.5`
  - `--min-live-profit-quote 0.5`
  - `--skip-bundle-sim`
  - `--same-nonce-size-variants`
  - `--size-variant-multipliers 1,0.8,0.6,0.5`
  - `--bloxroute-trace-delay-seconds 660`
  - `--bloxroute-trace-max-per-run 20`
- New CSV:
  `reports/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260609_125424.csv`
- New log:
  `logs/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260609_125425.log`

Verification:

- Confirmed new `callback_curve_router_monitor.py` process and `caffeinate`
  are running.
- Confirmed startup banner printed expected parameters and pool initialization
  completed.
- Ordinary callback router, aggregator live, and multi-leg shadow sessions were
  left running.

## 2026-06-09 14:12 +08 - Add 30-Minute Low-Detail Live Report Heartbeat

Change:

- Added app heartbeat automation `callback-curve-30m-low-report` to report live
  state every 30 minutes without stopping or modifying any live process.
- The report focuses on `callback_curve_router_live` and briefly checks other
  live processes and `caffeinate`.

Trading impact:

- No strategy parameters, code paths, tmux sessions, watchdog commands, or live
  submission behavior were changed.

## 2026-06-09 17:15 +08 - Wire Gated Multi-Leg One-Block Private Submit Path

Change:

- Added optional transaction private-key injection to `FlashbotsClient` so the
  multi-leg submitter can sign with `AGG_PRIVATE_KEY` while existing callback
  live strategies keep their default `PRIVATE_KEY` behavior.
- Added `MultiLegExecutor.build_transaction()` for EIP-1559 `executeArb`
  transaction construction.
- Added `scripts/multileg_private_submit_once.py`, which consumes one detector
  JSONL row, builds params, requires a final mainnet `eth_call`, signs one tx,
  and optionally submits it as a one-block private bundle. It refuses public
  mempool sends and refuses live submit unless `--live-submit`,
  `MULTILEG_I_UNDERSTAND_LIVE=1`, and
  `MULTILEG_ENABLE_PRIVATE_SUBMIT=1` are all set.
- Added `MULTILEG_HOT_LIVE_SUBMIT` support to
  `scripts/multileg_block_timed_hot_loop.py`. When enabled, a positive hot
  candidate calls the private submit script instead of fork replay; by default
  the hot loop remains shadow/fork-only.

Verification:

- `/Users/wangjiashu/quant_env/bin/python -m py_compile
  executor/flashbots_client.py
  executor/multileg_morpho_native_executor.py
  scripts/multileg_private_submit_once.py
  scripts/multileg_block_timed_hot_loop.py`: passed.
- `/Users/wangjiashu/quant_env/bin/python scripts/multileg_private_submit_once.py
  --help`: passed.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_executor
  tests.test_multileg_morpho_native_detector`: 21/21 passed.

Trading impact:

- No tmux session was restarted.
- No multi-leg live bundle was submitted in this change.
- This intentionally skips the previous process requirement of waiting for an
  AN viable sample and strict fork replay before wiring submit, but it does not
  skip the final mainnet `eth_call` or the contract-level `minProfitDelta`
  profit gate.

## 2026-06-09 17:42 +08 - Deploy Multi-Leg Contract And Run Real Candidate Eth-Call

Change:

- Deployed `MultiLegMorphoNativeArb` on Ethereum mainnet:
  `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`.
- Deployment broadcast transactions:
  - deploy: `0xea3f49f344ba5085aa17fbab49d74f8b4e7e3635fd0479e75108ed135955ffdf`
  - token allowlist: `0x8fdb8894fd5e3be3d9aadd250235d2c115b1e6a2d9fcd482832cfb6549d3cdb1`
  - target allowlist: `0x43fd78a778c89ac036919b45637fa18f0ec514e6441ed8a6787e8479ac247940`
  - spender allowlist: `0xf8fcb614cbc55d81ec0854b550c948272df2769d8d44d353165efba50d4a8351`
- Authorized executor `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8` on-chain.
- Added observed Native firm-quote router target/spender
  `0xa540ec8C73322200d68E1B86c471A5C850854f22` to the target and spender
  allowlists.
- Wrote `.env` public multi-leg config:
  - `MULTILEG_CONTRACT_ADDRESS=0x52497244d29803F72853FF5Bc5d9017514aA3f7E`
  - `MULTILEG_EXECUTOR_EOA=0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`
  - `MULTILEG_PROFIT_RECEIVER=0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`
  - `MULTILEG_PRIVATE_KEY_ENV=AGG_PRIVATE_KEY`
- Fixed `scripts/multileg_private_submit_once.py` event-loop handling so
  Family A can fetch a live Native firm quote during param construction without
  `Cannot synchronously run async task while event loop is running`, and so the
  Native client closes on the same loop used for the quote.

Verification:

- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19 passed.
- On-chain checks after deployment:
  - owner `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45`
  - `authorizedExecutor(0xaaF5...d8a8) == true`
  - Native target/spender allowlist entries are true
  - `paused == false`
- Generated real live-priced `A.USDT.AGG_WETH.NATIVE_USDT` candidates in
  `diagnostics/multileg_deploy_dryrun_A_20260609_173854.jsonl`.
- Ran one dry-run through
  `scripts/multileg_private_submit_once.py --skip-bundle-sim` with summary
  `diagnostics/multileg_deploy_dryrun_A_20260609_173854_submit_summary.json`.
  The sampled 2,500 USDT candidate was net negative (`-22.3711 USDT`) and final
  mainnet `eth_call` correctly reverted with
  `BalanceCheckFailed(address,uint256,uint256)`.

Trading impact:

- No callback router, curve router, aggregator, or multi-leg tmux session was
  restarted.
- No multi-leg live bundle was submitted.
- The deployed multi-leg contract is now operationally reachable, but live
  private submit remains disabled until the explicit live gates are set and a
  positive candidate passes final `eth_call`.

## 2026-06-09 17:52 +08 - Start Multi-Leg Live Private Submit Hot Loop

Change:

- Stopped old `multileg_hot_shadow_replay` tmux session so it cannot keep
  running stale shadow/fork-only parameters.
- Started new `multileg_hot_live_submit` tmux watchdog.
- Live hot-loop process parameters:
  - `MULTILEG_HOT_LIVE_SUBMIT=1`
  - `MULTILEG_I_UNDERSTAND_LIVE=1`
  - `MULTILEG_ENABLE_PRIVATE_SUBMIT=1`
  - `MULTILEG_PRIVATE_KEY_ENV=AGG_PRIVATE_KEY`
  - `MULTILEG_HOT_TAKER=0x52497244d29803F72853FF5Bc5d9017514aA3f7E`
  - `MULTILEG_HOT_FAMILIES=A`
  - `MULTILEG_HOT_SHAPES=A.USDT.AGG_WETH.NATIVE_USDT`
  - `MULTILEG_HOT_SIZE_GRID=2500,5000`
  - `MULTILEG_HOT_QUOTE_MAX_AGE_MS=24000`
  - `MULTILEG_AGG_PROVIDERS=okx`
  - `MULTILEG_HOT_MIN_NET_USDC=0`
  - `MULTILEG_PRIORITY_FEE_GWEI=0`
  - `MULTILEG_TX_GAS_LIMIT=0`
  - `MULTILEG_HOT_SKIP_BUNDLE_SIM=1`

Verification:

- Confirmed live loop startup log prints `live_submit=True`,
  `hot_shapes=A.USDT.AGG_WETH.NATIVE_USDT`, `size=2500,5000`, and OKX provider.
- First observed rounds at targets `25279094`, `25279095`, and `25279096`
  returned `status=none`, `best_net=0`, and did not trigger private submit.

Trading impact:

- Multi-leg live private submit is now armed, but only for positive candidates
  that also pass final mainnet `eth_call` inside
  `scripts/multileg_private_submit_once.py`.
- No multi-leg bundle had been submitted at the time of this entry.
- Existing callback router, curve router, broad multi-leg shadow, and fork
  anvil sessions were left running.

## 2026-06-09 17:55 +08 - Increase Multi-Leg Live Size Grid

Change:

- Restarted `multileg_hot_live_submit` with the requested larger size grid:
  `MULTILEG_HOT_SIZE_GRID=100000,150000`.
- Preserved the rest of the live-submit controls:
  `A.USDT.AGG_WETH.NATIVE_USDT`, OKX-only, deployed contract taker
  `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`, `quote_max_age_ms=24000`,
  `min_net_usdc=0`, zero priority fee, skipped bundle simulation, and live
  gates enabled.

Verification:

- New log printed `size=100000,150000` and `live_submit=True`.
- First observed round with the larger grid returned `status=none`,
  `best_net=0`, and did not trigger private submit.

Trading impact:

- No multi-leg bundle had been submitted at the time of this entry.
- Other live sessions were left running.

## 2026-06-09 17:44 +08 - Curve Router Live Heartbeat: One Positive Submit Missed

Observation:

- `callback_curve_router_live` stayed running under `caffeinate`; no process,
  code, or live parameter change was made.
- In the latest 30-minute window of
  `reports/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260609_125424.csv`,
  Curve router recorded `2` `eth_call` OK rows and `1` same-nonce variant
  submit.
- Submitted candidate:
  - target block `25279017`
  - final quote `USDC`
  - tx `0x0c7d992f0a8f7dde4abeae4ace96c6bec13bb4bbdcde882b54e753233ed59847`
  - `screen_net_quote = 8.3621`
  - `net_profit_quote = 1.8724`
  - `submit_ms_until_target = 2134`
- Bundle was submitted to the configured relays but missed the target block.
  No included transaction was observed, so `docs/INCLUDED_TX_LOG.md` did not
  need a new entry.

Interpretation:

- Most recent Curve candidates are still filtered by `not_self_funding`; the
  positive candidate that reached submit had only about `2.1s` before target
  block, so timing remains a likely bottleneck for this missed sample.

## 2026-06-10 00:07 +08 - Multi-Leg Hot Live Restarted With Dual A + AR Scans

Changes:

- Updated `scripts/multileg_block_timed_hot_loop.py` to support
  `MULTILEG_HOT_SCAN_SPECS`, a semicolon-separated list of hot scan specs in
  the form `label|families|hot_shapes|size_grid`.
- The hot loop now runs each scan spec inside the same block-timed window,
  compares positive candidates by `best_net_profit_usdc`, and triggers final
  `eth_call` / private submit for only the single best positive candidate.
  This avoids submitting both directions with the same nonce path while still
  monitoring both sides.
- Restarted `multileg_hot_live_submit` at `2026-06-10 00:06:53 +08`.
  Existing callback router / curve router / broad multi-leg shadow processes
  were not changed.

New live multi-leg hot specs:

- `A`: `A.USDT.AGG_WETH.NATIVE_USDT`, size grid `100000,150000`.
- `AR`: `AR.WETH.AGG_SELL_WETH.NATIVE_BUY_WETH_USDT`, size grid `5,10`.
- Shared controls: OKX-only aggregator, `quote_max_age_ms=24000`,
  `min_net_usdc=0`, `max_aggregator_legs=1`, `max_quote_calls=2`, zero
  priority fee, skip bundle simulation, live gates enabled.

Verification:

- `python -m py_compile scripts/multileg_block_timed_hot_loop.py
  optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_executor.py
  scripts/multileg_private_submit_once.py`: passed.
- `python -m unittest tests.test_multileg_morpho_native_detector
  tests.test_multileg_morpho_native_executor`: 23/23 passed.
- First observed live rounds wrote separate `*_A.*` and `*_AR.*` diagnostics
  and completed before target. No final `eth_call` / private submit was
  triggered.

Initial live observations:

- A remained net negative, e.g. latest sampled `100000 USDT` was about
  `-237.94 USDT` net and `150000 USDT` was about `-373.52 USDT` net.
- AR produced gross stable surplus in the sampled rows but correctly rejected
  with WETH repayment underfill:
  - `5 WETH`: Native bought back about `4.962042 WETH < 5 WETH`.
  - `10 WETH`: Native bought back about `9.940542 WETH < 10 WETH`.

## 2026-06-10 10:35 +08 - Multi-Leg AR Diagnostic: Positive Net on Underfill Is Not Executable Profit

Observation:

- Recent AR hot candidates (`WETH -> OKX -> USDT -> Native -> WETH`) continued
  to show about `5 USDT` reported `net_profit_usdc` while being rejected with
  `reverse_native_repay_underfill`.
- A sampled 5 WETH candidate:
  - OKX executable output: about `8106.925812 USDT`
  - Native input after reserve: about `8074.425812 USDT`
  - Native output: about `4.966145 WETH`
  - WETH repay requirement: `5 WETH`
  - WETH deficit: about `0.033855 WETH`
  - stable left by construction: `32.5 USDT`
  - approximate extra USDT needed at Native VWAP: about `55.04 USDT`

Interpretation:

- The reported `5 USDT` net is not executable profit. It is the reserved stable
  budget left after subtracting gas and margin before the Native buy-back leg.
  Because the Native leg underfills the WETH repayment amount, the route would
  revert before any profit could be realized.
- Economically, the sampled AR direction is still wrong: OKX's executable
  WETH sell price is below the Native WETH buy-back cost, so WETH closure is
  short by more than the reserved stable surplus.
- For AR, `reverse_native_repay_underfill` should be treated as the primary
  result. A future diagnostic improvement should either compute a repay-aware
  net that values WETH deficit as negative or lock Native exact-output /
  binary-searched buy-back cost before reporting positive net.

## 2026-06-09 23:50 +08 - Multi-Leg Family AR Implemented: Reverse WETH-Borrow Shadow Path

Changes:

- Added Family AR to `optimizer/multileg_morpho_native_detector.py`:
  `WETH -> DexAggregator/OKX -> USDT -> Native -> WETH`.
- AR uses WETH size semantics and sets `flashToken=WETH` /
  `flashAmount=sizeWETH`, then rejects candidates when Native buys back less
  WETH than the Morpho repayment amount.
- Updated `executor/multileg_morpho_native_executor.py` so the on-chain profit
  gate prefers the best positive `profit_basket_usdc` token. This is required
  for AR because the final route token is WETH but the primary profit token is
  normally leftover USDT.
- Added detector/executor unit tests for AR route shape, WETH flash amount, and
  USDT profit gating.

Verification:

- `python -m py_compile optimizer/multileg_morpho_native_detector.py
  executor/multileg_morpho_native_executor.py
  scripts/multileg_block_timed_hot_loop.py
  scripts/multileg_private_submit_once.py`: passed.
- `python -m unittest tests.test_multileg_morpho_native_detector
  tests.test_multileg_morpho_native_executor`: 23/23 passed.
- Offline AR smoke wrote `diagnostics/multileg_ar_offline_smoke.*` and produced
  viable synthetic candidates for 5/10 WETH.
- One live shadow AR smoke wrote `diagnostics/multileg_ar_live_smoke.*`.
  It successfully obtained executable OKX `WETH -> USDT` calldata and locked
  Native `USDT -> WETH` calldata for a 5 WETH candidate, then correctly
  rejected with
  `reverse_native_repay_underfill[4976097085505590000<5000000000000000000]`.
  The sampled route had about `25 USDT` gross stable surplus before gas/bribe
  assumptions but bought back only about `4.976097 WETH`, below the `5 WETH`
  repayment requirement.

Operational note:

- No live process was restarted and AR is not enabled in the running
  `multileg_hot_live_submit` session. Current live-submit hot loop remains
  `A.USDT.AGG_WETH.NATIVE_USDT` with size grid `100000,150000`.

## 2026-06-09 22:41 +08 - Multi-Leg Hot Live Status: No Positive Candidates, RPC Polling Intermittent

Observation:

- `multileg_hot_live_submit` remained running under `caffeinate` with live
  gates enabled, OKX-only `A.USDT.AGG_WETH.NATIVE_USDT`, and size grid
  `100000,150000`.
- No `multileg_hot_block_submit_*_summary.json` files existed, so no final
  mainnet `eth_call` / private-submit attempt had been triggered in this
  window.
- Recent detector rounds continued to produce `2` candidates per block and
  `0` viable candidates. Latest sampled rows were net negative:
  - `100000 USDT`: net about `-259.61 USDT`
  - `150000 USDT`: net about `-406.31 USDT`
- The live log also showed repeated BlockPi DNS resolution failures during
  block polling, followed by recovery and continued rounds. Some target blocks
  were skipped as late after polling delays.

Interpretation:

- The multi-leg live-submit loop is alive and correctly refusing negative
  opportunities, but it is not currently reaching final `eth_call` or private
  submit because no positive candidate has appeared. RPC/DNS reliability is an
  operational bottleneck for block-timed execution and should be hardened before
  relying on this loop for continuous live trading.

## 2026-06-09 20:20 +08 - Curve Router Live Heartbeat: Process Running But Cycles Stalled

Observation:

- `callback_curve_router_live` remained running under `caffeinate`; no process,
  code, or live parameter change was made.
- The active run had restarted at `20260609_184727` and wrote to
  `reports/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260609_184727.csv`.
- Latest 30-minute CSV window contained `24` rows:
  - `eth_call_ok = 0`
  - `submitted = 0`
  - `included = 0`
  - `not_self_funding = 16`
  - `eth_call_1_failed = 8`
- Cycle timing was abnormal: the latest rows showed `cycle_ms` around
  `100s` to `1476s`, and the log showed a very long periodic pool refresh
  before continuing.

Interpretation:

- Curve live was not dead, but it was not healthy enough for normal block-by-
  block execution during this window. The immediate bottleneck in this sample
  was operational latency/stalling plus negative/non-self-funding candidates,
  not relay inclusion.

## 2026-06-09 23:50 +08 - Curve Router Live Heartbeat: Watchdog Restarted, No Submit

Observation:

- `callback_curve_router_live` remained running under `caffeinate`; no manual
  process, code, or live parameter change was made.
- Watchdog had started a new active run:
  `reports/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260609_234213.csv`.
- Latest 30-minute window contained `264` rows:
  - `eth_call_ok = 0`
  - `submitted = 0`
  - `included = 0`
  - `not_self_funding = 263`
  - `eth_call_1_failed = 1`
- Cycle timing was healthy again: p50 about `2.06s`, p90 about `2.40s`.

Interpretation:

- No inclusion or missed-submit conclusion changed in this window. The current
  bottleneck was simply lack of executable/self-funding Curve candidates.

## 2026-06-10 10:25 +08 - Curve Router Live Stopped By User Request

Action:

- Stopped only the `callback_curve_router_live` tmux session with
  `tmux kill-session -t callback_curve_router_live`.
- Verified that `callback_curve_router_monitor.py` and its matching
  `caffeinate` process were no longer present after the stop.
- Preserved the ordinary callback router session `callback_router_live_pre55`
  and the multi-leg sessions.

Last observed Curve run before stop:

- Contract: `0x799Acc7253537D59B873Bcf3e284236764cD8B1f`
- CSV:
  `reports/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260610_092528.csv`
- Parameters included `--submit`, `--pre-block-seconds 6`,
  `--screen-cost-gas-units 300000`, `--tx-gas-limit 1100000`,
  `--priority-fee-gwei 3`, `--min-screen-net-quote -10`,
  `--min-submit-net-quote 0.5`, `--min-live-profit-quote 0.5`,
  `--skip-bundle-sim`, and same-nonce size variants `1,0.8,0.6,0.5`.

Result:

- Curve router live-submit is paused/stopped.
- No code or strategy logic was changed.

## 2026-06-10 10:45 +08 - Priority Fee / Direct Builder Payment Crosscheck

Observation:

- Verified the reference multi-leg transactions through public Ethereum RPC
  fields, without using local secrets:
  - `0x4c86576fd753ec546f8a185c1e417754e5fe42eafae199331653315da694a751`:
    `gasUsed = 1,523,728`, `maxPriorityFeePerGas = 0 gwei`,
    `effectiveGasPrice = baseFee = 0.309883223 gwei`, actual priority paid
    `0 ETH`.
  - `0xb5ae8be5c941a65fa84d04c1b6769c3b78125bd1333b08580225057395e67167`:
    `gasUsed = 743,466`, `maxPriorityFeePerGas = 0 gwei`,
    `effectiveGasPrice = baseFee = 0.165989495 gwei`, actual priority paid
    `0 ETH`.
- Current live process check showed:
  - `callback_router_live_pre55` is running with `--priority-fee-gwei 0` and
    `CALLBACK_BRIBE_SHARE=0.85`.
  - `multileg_hot_live_submit` is running with
    `MULTILEG_PRIORITY_FEE_GWEI=0`; no explicit `MULTILEG_BRIBE_SHARE` is set,
    so detector default remains `0.5`.

Interpretation:

- The reference pattern is confirmed as zero priority fee plus direct builder
  payment, not zero builder incentive.
- For EIP-1559 transactions, actual priority paid is
  `min(maxPriorityFeePerGas, maxFeePerGas - baseFeePerGas) * gasUsed`, not
  always simply `maxPriorityFeePerGas * gasUsed`. In these samples the result is
  still zero because `maxPriorityFeePerGas` is zero.
- Raising bribe share can improve builder incentive only for candidates that
  already reach a valid final transaction. It does not fix stale Native calldata,
  repayment underfill, or negative/none candidates.

## 2026-06-10 11:05 +08 - OKX DEX Aggregator Docs / Client Crosscheck

Observation:

- Reviewed the current OKX Onchain OS Trade / Swap API documentation pages:
  introduction, classic API reference, supported chains, tokens, liquidity
  sources, approve transaction, quote, swap, and transaction status.
- Relevant official flow remains:
  `/supported/chain` -> `/aggregator/all-tokens` -> `/aggregator/quote` ->
  approval / `/approve-transaction` -> `/aggregator/swap`, then broadcast the
  returned transaction data.
- Official EVM `/swap` response includes a `tx` object with `to`, `value`,
  `data`, gas fields, `minReceiveAmount`, and `maxSpendAmount`; the approval
  spender can be different from the swap call target.
- Ran a small read-only OKX `/swap` probe through `feeds/okx_client.py` for
  `100 USDT -> WETH` using the deployed multi-leg contract as
  `userWalletAddress`. The API call succeeded and returned executable calldata:
  - swap target `0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183`
  - approval spender `0x40aa958dd87fc8305b97f2ba922cddca374bcd7f`
  - `value = 0`
  - calldata length `260` bytes
  - estimated gas `221,621`
  - route `Uniswap V3:100`

Interpretation:

- Current OKX client authentication and `/swap` parameter construction are
  compatible with the documented API shape for EVM exact-in swaps.
- The returned separate approval spender is expected OKX behavior. It is marked
  as unsupported only for the older single-aggregator contract path; the
  multi-leg `RouteStep` executor supports separate `approve_spender`, so this
  is not a multi-leg blocker.
- The client currently sets `disableRFQ=true` by default and excludes known
  Native-like pool addresses, but does not set `singleRouteOnly`,
  `singlePoolPerHop`, `assetAwareRouting`, or `priceImpactProtectionPercent`.
  This is acceptable for the compressed hot idea where OKX is allowed to solve
  the acquisition/sell leg, but it should be treated as a route-policy choice,
  not as a single-pool deterministic route.

## 2026-06-10 12:21 +08 - Installed OKX DEX Swap Skill For Agent Assistance

Action:

- Installed the official OKX OnchainOS `okx-dex-swap` skill with:
  `npx skills add https://github.com/okx/onchainos-skills --skill okx-dex-swap`.
- Installation target:
  `.agents/skills/okx-dex-swap`.
- Verified the installed skill contains `SKILL.md`, shared preflight docs, CLI
  reference, and troubleshooting notes.

Interpretation:

- This is an assistant/documentation workflow addition only. No live process,
  trading parameter, contract, executor, or detector logic was changed.
- The skill can help future OKX DEX quote/swap API usage, but live execution
  decisions remain gated by local code, `eth_call`, fork replay, allowlists, and
  project safety rules.

## 2026-06-10 11:17 +08 - Router Same-Nonce Size Variant Fallback Mode

Change:

- Added `callback_router_monitor.py` CLI mode
  `--same-nonce-size-variant-mode simultaneous|fallback`.
- Existing `simultaneous` behavior remains the default.
- New `fallback` mode signs the same size variants with the same nonce but
  submits them in staged order before the target block, instead of sending all
  variants concurrently.
- In fallback mode, variants are ordered by `net_profit_quote` descending
  first, then size, so a better 0.8x variant can be sent before the 1.0x
  variant.
- Added fallback controls:
  - `--same-nonce-fallback-spacing-seconds`, default `0.5`
  - `--same-nonce-fallback-stop-ms`, default `600`
- Fallback skipped variants are written to CSV as
  `same_nonce_size_variant_fallback_skipped`; only actually submitted variants
  increment submit stats.

Live action:

- Restarted `callback_router_live_pre55` with the current pre5.5/bribe85/prio0
  setup plus:
  - `--same-nonce-size-variant-mode fallback`
  - `--same-nonce-fallback-spacing-seconds 0.5`
  - `--same-nonce-fallback-stop-ms 600`
- New label:
  `router_live_pre55_bribe85_sizevariants_fallback_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio0`
- Updated the 30-minute router heartbeat prompt to watch and restart the new
  fallback label/parameters.

Interpretation:

- This is not a post-target failure retry; that is impossible for the same
  target block because the miss is only known after the block has passed.
- The new mode is a pre-target staged fallback: best/larger variants are sent
  first, then smaller same-nonce alternatives are submitted later if there is
  still time before target.

## 2026-06-10 14:53 +08 - Removed Router Fallback Mode / Restored Simultaneous Variants

Change:

- Removed the staged fallback mode added earlier in
  `callback_router_monitor.py`.
- Removed the fallback CLI arguments:
  - `--same-nonce-size-variant-mode`
  - `--same-nonce-fallback-spacing-seconds`
  - `--same-nonce-fallback-stop-ms`
- Restored same-nonce size variant submission to the previous simultaneous
  behavior: all ready size variants are submitted as separate one-transaction
  bundles sharing the same nonce.

Live action:

- Restarted `callback_router_live_pre55` back to:
  - `--pre-block-seconds 5.5`
  - `CALLBACK_BRIBE_SHARE=0.85`
  - `--priority-fee-gwei 0`
  - `--size-variant-multipliers 1,0.8,0.6,0.5`
  - `--same-nonce-size-variants`
  - `--skip-bundle-sim`
- Current label:
  `router_live_pre55_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio0`
- The `0.2 WETH` router grid point remains in place.
- Updated the 30-minute router heartbeat prompt back to the simultaneous
  label/parameters.

## 2026-06-10 15:40 +08 - Recorded Native Mainnet Router / CreditVault Addresses

Observation:

- User confirmed the following Ethereum mainnet Native addresses:
  - NativeRouter V4: `0x8a2ddc0461Fcf96F81a05529Bed540d4f1eb2a00`
  - NativeRouter V3: `0xa540ec8C73322200d68E1B86c471A5C850854f22`
  - Native CreditVault: `0xe3D41d19564922C9952f692C5Dd0563030f5f2EF`
- The local Native-inside-aggregator guard already included these addresses in
  the blocked-address set used by OKX / aggregator route filtering.

Interpretation:

- Keep Native explicit in multi-leg execution: OKX/DexAggregator paths should
  not hide NativeRouter V3/V4 or CreditVault internally, while the final Native
  leg remains a visible `RouteStep` checked by `requiredTarget`.

## 2026-06-10 16:32 +08 - Added Read-Only Native Firm-Quote Version Compare

Change:

- Added optional Native firm-quote `version` support in `feeds/native_rfq.py`.
  The default remains blank, so live behavior still follows Native API defaults
  unless a caller explicitly passes `version` or sets
  `NATIVE_FIRM_QUOTE_VERSION`.
- Added `scripts/native_firm_quote_version_compare.py`, a read-only helper that
  requests Native firm quotes for selected versions and prints public
  diagnostics such as `txRequest.target`, amounts, order `amountOutMinimum`,
  calldata hash/length, source, and deadline.

Shadow result:

- Ran `1000 USDC -> WETH` for versions `3,4` using the callback router contract
  as `from_address`.
- V3 returned router `0xa540ec8C73322200d68E1B86c471A5C850854f22`.
- V4 returned router `0x8a2ddc0461Fcf96F81a05529Bed540d4f1eb2a00`.
- In the sampled response, both versions had
  `orderBuyerTokenAmount == orderAmountOutMinimum`, so the firm quote itself
  was exact/minOut aligned for this small read-only sample.

Operational note:

- No live router restart was performed. The running `callback_router_live_pre55`
  process remains on the current pre5.5/bribe85/prio0 simultaneous setup.

Follow-up at 16:39 +08:

- Extended `scripts/native_firm_quote_version_compare.py` with controlled
  multi-sample read-only mode (`--samples`, `--interval-seconds`, `--summary`).
- Ran 10 paired samples for `1000 USDC -> WETH`, versions `3,4`, interval
  `0.5s`.
- Summary:
  - paired samples: `10`
  - V4 better/equal/worse by `amountOut`: `2 / 7 / 1`
  - V4 minus V3 bps: min `-0.244919`, avg `0.012348`, max `0.245615`
  - V3 `orderAmountOutMinimum == orderBuyerTokenAmount`: `10/10`
  - V4 `orderAmountOutMinimum == orderBuyerTokenAmount`: `10/10`
- Interpretation: this small batch does not show a meaningful V4 quote edge
  over V3 for `1000 USDC -> WETH`; both versions returned exact/minOut-aligned
  orders in every sample.

Follow-up at 16:49 +08:

- Updated the compare helper so V3/V4 requests are concurrent within each
  sample by default, reducing intra-sample market-time bias. `--sequential`
  keeps the older one-after-another behavior when needed.
- Added `--summary-only` and `--output-json` so large samples can be saved
  without flooding terminal output.
- Ran 200 concurrent paired samples for `1000 USDC -> WETH`, versions `3,4`,
  interval `0.5s`.
- Full sample file:
  `diagnostics/native_firm_quote_v3_v4_usdc_weth_1000_concurrent_20260610_164640.json`
- Summary:
  - paired samples: `200`
  - V4 better/equal/worse by `amountOut`: `3 / 197 / 0`
  - V4 minus V3 bps: min `0.000000`, avg `0.012800`, max `1.665729`
  - median V4 minus V3 bps: `0.000000`
  - nonzero differences: `3/200`
  - V3 `orderAmountOutMinimum == orderBuyerTokenAmount`: `200/200`
  - V4 `orderAmountOutMinimum == orderBuyerTokenAmount`: `200/200`
- Interpretation: for this probe size/direction, V4 does not show a meaningful
  quote advantage over V3; the practical difference is the router target and
  calldata hash, not price or minOut behavior.

## 2026-06-10 17:06 +08 - Enabled OKX RFQ For Multi-Leg Hot Live Experiment

Change:

- Changed `feeds/okx_client.py` so `OKX_DISABLE_RFQ` now defaults to
  `false`, enabling OKX RFQ/off-chain maker routes unless explicitly disabled.
- Added `rfq_disabled` diagnostics to multi-leg aggregator legs and
  `provider_results`.
- Restarted `multileg_hot_live_submit` with the same dual A/AR live-submit
  gates and scan specs, but with explicit `OKX_DISABLE_RFQ=false`.
- The new running hot log is
  `logs/multileg_hot_live_submit_dual_rfq_.log`.

Observed early RFQ-enabled data:

- JSONL candidates now show `rfq_disabled=false`.
- OKX route sources widened beyond the prior AMM-only setting; sampled routes
  include sources such as `Wintermute ETH`, `Integral`, `Fluid`, `Ekubo ETH`,
  `Uniswap V4`, and `LitePSM`, while Native-like addresses remain excluded by
  `excludePoolAddresses`.
- A direction remains negative but improved in the small immediate sample:
  recent pre-change A median net was about `-404 USDT`; early RFQ-enabled A
  median net was about `-332 USDT`.
- AR direction still rejects on `reverse_native_repay_underfill`, meaning the
  Native buyback still returns less WETH than the Morpho WETH repayment amount.
- OKX HTTP 429 / code `50011` appeared in early RFQ-enabled scans, so any
  broader RFQ candidate expansion needs rate limiting, request caching, or
  per-block quote budgeting before increasing scan width.

Verification:

- `py_compile` passed for `feeds/okx_client.py` and
  `optimizer/multileg_morpho_native_detector.py`.
- `pytest` could not be run in the current venv because `pytest` is not
  installed.

Follow-up at 17:40 +08:

- `multileg_hot_live_submit` remains running with `OKX_DISABLE_RFQ=false`.
- Since the RFQ-enabled restart, sampled diagnostics contained `362` A rows and
  `362` AR rows.
- Recent 80 A rows:
  - min / median / avg / max net:
    `-545.0778 / -309.5053 / -304.9982 / 0.0 USDT`
  - no raw positive candidate.
  - rejection mix: `70` unprofitable, `10` aggregator leg unavailable.
- Recent 80 AR rows:
  - min / median / avg / max net: `0.0 / 5.0 / 4.75 / 5.0 USDT`
  - `76` raw positive rows, but all were rejected by
    `reverse_native_repay_underfill`; no usable positive candidate.
- Recent JSONL confirms `rfq_disabled=false`, no Native-like route hits, and
  broader OKX sources including Uniswap V3/V4, Ring Protocol, LitePSM, Fluid,
  Maverick V2, DODO V2, Ekubo, Wintermute ETH, Curve V2, and Integral.
- No `multileg_hot_block_submit_*_summary.json` exists, so no multi-leg private
  submit was triggered.
- OKX rate/API pressure remains visible: recent JSONL contained 429 / too-many
  request records and A CSVs also showed OKX code `100004` leg-unavailable
  cases.

Follow-up at 22:18 +08:

- `multileg_hot_live_submit` remains running with `OKX_DISABLE_RFQ=false`.
- Since the RFQ-enabled restart, sampled diagnostics now contain `802` A rows
  and `784` AR rows.
- Recent 80 A rows:
  - min / median / avg / max net:
    `-687.1105 / -428.6356 / -469.0826 / 0.0 USDT`
  - no raw positive candidate.
  - rejection mix: `79` unprofitable, `1` aggregator leg unavailable.
- Recent 80 AR rows:
  - min / median / avg / max net: `0.0 / 5.0 / 4.9375 / 5.0 USDT`
  - `79` raw positive rows, but all raw positives were rejected by
    `reverse_native_repay_underfill`; no usable candidate.
- Recent 30 JSONL files still confirm `rfq_disabled=false`, no Native-like
  route hits, and no 429 / `100004` records in that most recent slice.
- No `multileg_hot_block_submit_*_summary.json` exists, so no multi-leg private
  submit has been triggered.

## 2026-06-10 23:11 +08 - Restarted Callback Router Live With Bribe80 / Priority Fee 1

Change:

- Stopped and restarted `callback_router_live_pre55`.
- New live submit parameters:
  - `CALLBACK_BRIBE_SHARE=0.80`
  - `--priority-fee-gwei 1`
  - `--pre-block-seconds 5.5`
  - `--screen-cost-gas-units 450000`
  - `--min-screen-net-quote 0`
  - `--min-submit-net-quote 0.5`
  - `--min-live-profit-quote 0.5`
  - `--direct-submit-min-net-quote 2.0`
  - `--size-variant-multipliers 1,0.8,0.6,0.5`
  - `--same-nonce-size-variants`
  - `--skip-bundle-sim`
  - `--bloxroute-trace-delay-seconds 660`
  - `--bloxroute-trace-max-per-run 20`
- New label:
  `router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1`
- New CSV:
  `reports/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260610_231115.csv`

Reason:

- User requested testing `1 gwei` priority fee while reducing direct coinbase
  bribe share to `80%`, after prio0/bribe85 runs showed bloXroute visibility
  but no on-chain inclusion.

Verification:

- `callback_router_live_pre55` tmux recreated at 23:11 +08.
- `ps aux` confirms the live process is running with
  `--priority-fee-gwei 1`.
- Watchdog command confirms `CALLBACK_BRIBE_SHARE=0.80`.
- Startup log confirms submit mode, pre-block 5.5, same-nonce variants enabled,
  and shadow mode off.
- `callback_router_v3v4_shadow` was left running and untouched.

## 2026-06-11 02:04 +08 - Bribe80 / Priority Fee 1 Router Watchdog Check

Observation:

- `callback_router_live_pre55` remained running under `caffeinate` with
  bribe80/prio1, pre-block `5.5s`, and simultaneous same-nonce variants.
- Latest bribe80/prio1 CSV had 1896 rows, 58 submitted variant rows,
  0 included rows, 16 missed target groups, and 0 stale rows.
- Submitted targets observed so far under this run:
  `25287861`, `25288046`, `25288218`, `25288229`, `25288291`, `25288340`,
  `25288455`, `25288531`, `25288546`, `25288548`, `25288560`, `25288602`,
  `25288605`, `25288649`, `25288650`, and `25288662`.
- Latest aggregate stats in the live log were
  `cycles=862 opps=141 firm=140 ethOk=161 ethErr=62 submit=58 included=0 missed=16 stale=0`.
- No DNS failure, insufficient funds, or `NativeCallFailed` appeared in the
  latest log. Flashbots diagnostics remain limited by 403 access errors; no
  included bundle was detected.
- `callback_router_v3v4_shadow` remained running; latest shadow CSV had 9318
  rows and was fresh at the time of the check.

## 2026-06-11 01:34 +08 - Bribe80 / Priority Fee 1 Router Watchdog Check

Observation:

- `callback_router_live_pre55` remained running under `caffeinate` with
  bribe80/prio1, pre-block `5.5s`, and simultaneous same-nonce variants.
- Latest bribe80/prio1 CSV had 1558 rows, 41 submitted variant rows,
  0 included rows, 11 missed target groups, and 0 stale rows.
- Submitted targets observed so far under this run:
  `25287861`, `25288046`, `25288218`, `25288229`, `25288291`, `25288340`,
  `25288455`, `25288531`, `25288546`, `25288548`, and `25288560`.
- Recent WETH/USDC misses continued to show target-1 bribe path matches and
  target / target+1 bribe path absence. The latest target `25288560` had a
  single submitted variant with target-1 bribe match, target block
  `traceValueWei=0` / `callCount=0`, and no on-chain receipt.
- No DNS failure, insufficient funds, or `NativeCallFailed` appeared in the
  latest log. Flashbots diagnostics remain limited by 403 access errors;
  bloXroute trace was skipped or unavailable due to per-run / account limits.
- `callback_router_v3v4_shadow` remained running; latest shadow CSV had 7446
  rows and was fresh at the time of the check.

## 2026-06-11 01:04 +08 - Bribe80 / Priority Fee 1 Router Watchdog Check

Observation:

- `callback_router_live_pre55` remained running under `caffeinate` with
  bribe80/prio1, pre-block `5.5s`, and simultaneous same-nonce variants.
- Latest bribe80/prio1 CSV had 1220 rows, 24 submitted variant rows,
  0 included rows, 6 missed target groups, and 0 stale rows.
- Submitted targets observed so far under this run:
  `25287861`, `25288046`, `25288218`, `25288229`, `25288291`, and `25288340`.
- Recent WETH/USDC and WETH/USDT misses continued to show target-1 bribe path
  matches, while target / target+1 trace coinbase checks did not enter the
  bribe path.
- No DNS failure, insufficient funds, or `NativeCallFailed` appeared in the
  latest log. Flashbots diagnostics remain limited by 403 access errors;
  bloXroute trace remains blocked by the account daily request limit.
- `callback_router_v3v4_shadow` remained running; latest shadow CSV had 5486
  rows and was fresh at the time of the check.

## 2026-06-11 00:34 +08 - Bribe80 / Priority Fee 1 Router Watchdog Check

Observation:

- `callback_router_live_pre55` remained running under `caffeinate` with
  bribe80/prio1, pre-block `5.5s`, and simultaneous same-nonce variants.
- Latest bribe80/prio1 CSV had 902 rows, 16 submitted variant rows, 0 included
  rows, 4 missed target groups, and 0 stale rows.
- Submitted targets observed so far under this run:
  `25287861`, `25288046`, `25288218`, and `25288229`.
- Newer missed groups repeated the same pattern: target-1 replay could match
  the coinbase bribe path for variants, while target / target+1 trace coinbase
  checks showed `traceValueWei=0` and `callCount=0`.
- No DNS failure, insufficient funds, or `NativeCallFailed` appeared in the
  latest log. Flashbots stats/conflict calls remain limited by 403; bloXroute
  trace calls remain blocked by the account daily request limit.
- `callback_router_v3v4_shadow` remained running; latest shadow CSV had 3926
  rows and was fresh at the time of the check.

## 2026-06-11 00:04 +08 - Bribe80 / Priority Fee 1 Router Watchdog Check

Observation:

- `callback_router_live_pre55` remained running under `caffeinate` with
  `CALLBACK_BRIBE_SHARE=0.80`, `--priority-fee-gwei 1`, pre-block `5.5s`,
  and simultaneous same-nonce size variants.
- Latest bribe80/prio1 CSV had 566 rows, 8 submitted variant rows, 0 included
  rows, 2 missed target groups, and 0 stale rows.
- Submitted targets observed so far under this run:
  `25287861` WETH/USDC and `25288046` WETH/USDT.
- For target `25288046`, target-1 replay showed the bribe path matched for the
  WETH/USDT variants, while target and target+1 trace coinbase checks showed
  `traceValueWei=0` / `callCount=0`; no `NativeCallFailed`, insufficient funds,
  firm quote expiry, or DNS errors were present in the latest log.
- Flashbots bundle stats / conflicting-bundle diagnostics were limited by 403
  access errors; bloXroute trace requests hit the account daily request limit.

## 2026-06-10 23:35 +08 - Updated Router Watchdog Automation to Bribe80 / Priority Fee 1

Change:

- Updated heartbeat automation `router-30m-low-report` so future watchdog
  checks target the current `callback_router_live_pre55` setup:
  `CALLBACK_BRIBE_SHARE=0.80`, `--priority-fee-gwei 1`, pre-block `5.5s`,
  same-nonce simultaneous size variants, label
  `router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1`.
- This replaced the stale heartbeat instruction that still referenced
  bribe85/prio0, preventing future automatic checks from restarting old
  parameters.

Verification:

- `tmux list-sessions` showed `callback_router_live_pre55` running.
- `ps aux` confirmed live `callback_router_monitor.py` under `caffeinate` with
  `--priority-fee-gwei 1`.
- Watchdog shell command confirmed `CALLBACK_BRIBE_SHARE=0.80`.
- Latest live CSV after restart had 4 submitted rows, 0 included, 1 missed
  target group, and no stale rows at the time of the check.

## 2026-06-10 17:10 +08 - Started Callback Router V3/V4 Monitor-Side Shadow Eth-Call

Change:

- Extended `CallbackRouterProfitCalculator.evaluate()` to accept optional
  `firm_quote_version`, passed through per pool leg to Native `/firm-quote`.
  Default behavior is unchanged when the argument is omitted.
- Added callback router monitor shadow mode:
  `--native-shadow-only`, `--native-shadow-versions`, and
  `--native-shadow-csv-path`.
- Shadow mode uses the normal detector and size-variant generation, but only
  requests Native firm quotes and runs the two-round eth_call path. It does not
  build/sign/submit transactions.
- Added separate shadow CSV fields for Native router targets,
  `buyerTokenAmount == amountOutMinimum` counts, calldata hashes, deadlines,
  per-version eth_call success/gas, and quote-to-target timing.
- Fixed shadow logging so shadow runs update
  `logs/callback_router_shadow_latest.log` instead of stealing
  `logs/callback_router_live_latest.log`; restored the live latest symlink.

Running shadow process:

- tmux session: `callback_router_v3v4_shadow`
- Contract/taker: `0x5017377b172462c53f135e8A59DF45b19Fc94618`
- Parameters: `--pre-block-seconds 5.5`, `--priority-fee-gwei 0`,
  `--screen-cost-gas-units 450000`, `--min-screen-net-quote -0.5`,
  `--size-variant-multipliers 1,0.8,0.6,0.5`,
  `--same-nonce-size-variants`, `--native-shadow-only`,
  `--native-shadow-versions 3,4`, `--skip-bundle-sim`,
  `CALLBACK_BRIBE_SHARE=0.85`, `MAX_FIRM_QUOTE_AGE_MS=30000`.
- Shadow CSV:
  `reports/callback_router_shadow_v3v4_pre55_sizevariants_screenneg05_prio0_20260610_170710.csv`
- Shadow latest log: `logs/callback_router_shadow_latest.log`

Initial verification:

- `py_compile` passed for `callback_router_monitor.py`,
  `optimizer/callback_router_profit_calculator.py`, and `feeds/native_rfq.py`.
- First restarted shadow batch wrote 32 rows. V3 rows used router
  `0xa540ec8C73322200d68E1B86c471A5C850854f22`; V4 rows used
  `0x8a2ddc0461Fcf96F81a05529Bed540d4f1eb2a00`.
- Current negative-screen samples failed eth_call as expected, but every sampled
  V3/V4 leg had `buyerTokenAmount == amountOutMinimum`.
- The live submit process `callback_router_live_pre55` was not restarted and
  remains on its existing prio0/pre5.5 simultaneous size-variant setup.

## 2026-06-11 02:36 +08 - Router Bribe80 / Priority Fee 1 Watchdog Check

Observation:

- `callback_router_live_pre55` and its `caffeinate` watchdog were running with
  `CALLBACK_BRIBE_SHARE=0.80`, `--priority-fee-gwei 1`, pre-block `5.5s`, and
  simultaneous same-nonce size variants.
- The previous bribe80/prio1 child exited at about 02:10 +08 due to an
  `aiohttp` timeout while fetching the Native orderbook; the watchdog restarted
  automatically and created a new CSV:
  `reports/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_021023.csv`.
- Current restarted CSV had 257 rows, 2 submitted variant rows, 0 included
  rows, 1 missed target group, and 0 stale rows.
- The submitted target was `25288766` WETH/USDC with two same-nonce variants:
  `13.5 WETH` and `10.8 WETH`; submit timing was about `3899ms` before target,
  and firm-quote timing was about `4467-4766ms` before target.
- Submission reached bloXroute, Titan, Beaver, and Flashbots. Bundle hashes
  observed: `0x686186f35a1ac8e3d920f286e0841dc4da6c5c94ae6b31b36bdd3f2caf5456ca`
  and `0x77a3857cedd9f50334ff6198424e46901f07a35ffc63aad89d435681d402826e`.
- Miss diagnostics showed target-1 trace coinbase bribe matched, while target
  and target+1 trace coinbase checks showed `traceValueWei=0` / `callCount=0`.
- No DNS, insufficient funds, or `NativeCallFailed` errors were present in the
  restarted log.
- `callback_router_v3v4_shadow` was also running and writing fresh shadow rows;
  latest observed shadow CSV had 11,358 rows.

Conclusion:

- The active router setup is healthy after watchdog restart, but the only
  restarted-run submit so far missed despite successful relay submission.
- The immediate missed evidence still looks like non-inclusion rather than a
  local submit failure, DNS issue, balance issue, or Native callback revert.

## 2026-06-11 03:35 +08 - Router Bribe80 / Priority Fee 1 Added Missed Target

Observation:

- `callback_router_live_pre55` and its `caffeinate` watchdog were still running
  with `CALLBACK_BRIBE_SHARE=0.80`, `--priority-fee-gwei 1`, pre-block `5.5s`,
  and simultaneous same-nonce size variants.
- Current restarted CSV had 856 rows, 6 submitted variant rows, 0 included
  rows, 2 missed target groups, and 0 stale rows.
- New submitted target since the prior check was `25289023` WETH/USDC with
  four variants: about `20.000738`, `16.000591`, `12.000443`, and
  `10.000369` WETH. Submit timing was about `3145ms` before target; firm quote
  timing was about `3865-4538ms` before target depending on variant.
- Submissions reached bloXroute, Titan, Beaver, and Flashbots. Raw bundle was
  saved at
  `diagnostics/router_bundles/router_bundle_25289023_0x63fd2d1a49e0fd75d292dccbd32a4fc7b0afcf593fa999f623015fcbdfc7474c_same_nonce_size_variants_WETH_USDC.json`.
- Target-1 missed diagnostics showed the bribe path matched for variants, while
  target-block trace coinbase checks showed `traceValueWei=0` / `callCount=0`.
  Target-block missed diag gas was around `488k`, consistent with a deeper
  target-block failure than the low-gas NativeCallFailed proxy.
- Flashbots bundle stats and conflicting-bundle diagnostics were limited by
  403 access errors; bloXroute trace requests again hit the daily account
  request limit.
- No DNS, insufficient funds, or `NativeCallFailed` errors were present in the
  latest restarted log.
- `callback_router_v3v4_shadow` was also running and writing fresh shadow rows;
  latest observed shadow CSV had 14,781 rows.

Conclusion:

- The active router setup remains operational, but the new profitable submit
  group also missed. Local evidence shows successful private relay submission
  and target-1 bribe execution, but target-block execution did not reach the
  bribe path.

## 2026-06-11 04:05 +08 - Router Bribe80 / Priority Fee 1 Added Two More Missed Targets

Observation:

- `callback_router_live_pre55` and its `caffeinate` watchdog remained running
  with `CALLBACK_BRIBE_SHARE=0.80`, `--priority-fee-gwei 1`, pre-block `5.5s`,
  and simultaneous same-nonce size variants.
- Current restarted CSV had 1,169 rows, 12 submitted variant rows, 0 included
  rows, 4 missed target groups, and 0 stale rows.
- New missed targets since the prior check:
  - `25289226` WETH/USDC, four variants around `27.75`, `22.2001`,
    `16.6501`, and `13.8751` WETH. Submit timing was about `3434ms` before
    target; firm quote timing was about `4258-4548ms` before target.
  - `25289244` WETH/USDC, two variants around `10.6472` and `8.8727` WETH.
    Submit timing was about `3838ms` before target; firm quote timing was about
    `4448-4549ms` before target.
- Raw bundles were saved under `diagnostics/router_bundles/` for both targets,
  with 4 tx hashes for `25289226` and 2 tx hashes for `25289244`.
- Target-1 missed diagnostics again showed bribe trace matches, while
  target-block trace coinbase checks showed `traceValueWei=0` /
  `callCount=0`.
- Flashbots stats/conflicting-bundle diagnostics were still limited by 403
  access errors, with occasional remote disconnects; bloXroute trace requests
  remained blocked by the daily account request limit.
- No DNS, insufficient funds, `NativeCallFailed`, or firm quote expiry errors
  were present in the latest restarted log.
- `callback_router_v3v4_shadow` remained running and fresh; latest observed
  shadow CSV had 16,950 rows.

Conclusion:

- The bribe80/prio1 router process is operational and seeing profitable submit
  groups, but the additional targets continued the same pattern: private relay
  submission succeeds, target-1 replay can reach bribe, and target-block replay
  does not reach the bribe path.

## 2026-06-11 04:35 +08 - Router Bribe80 / Priority Fee 1 Produced Two Included Transactions

Observation:

- `callback_router_live_pre55` and its `caffeinate` watchdog remained running
  with `CALLBACK_BRIBE_SHARE=0.80`, `--priority-fee-gwei 1`, pre-block `5.5s`,
  and simultaneous same-nonce size variants.
- Current restarted CSV had 1,502 rows, 27 submitted variant rows, 2 included
  rows, 6 missed groups in live stats, and 0 stale rows.
- Included transactions:
  - Target `25289319`, WETH/USDC, exact size about `20.0 WETH`,
    CSV net `1.6482017116850898 USDC`, submit timing about `3116ms` before
    target, firm quote timing about `4296-4681ms` before target, tx
    `0x0f3d69b315524c8bfd112b3d066c53d68a3f66411ef16b3538ac0cd3ccfc7569`.
  - Target `25289379`, WETH/USDC, exact size about `19.0 WETH`,
    CSV net `1.3755068341577896 USDC`, submit timing about `3367ms` before
    target, firm quote timing about `4441-4539ms` before target, tx
    `0xa81ba2e38d1cfc6cc80dd22fce52f6473f139264c38d1c2242be07d719d4dba1`.
- Raw same-nonce bundle files were present for both included targets and
  contained 4 same-nonce transaction hashes each.
- The live log still showed no DNS, insufficient funds, `NativeCallFailed`, or
  firm quote expiry errors in the restarted run.
- `callback_router_v3v4_shadow` remained running and fresh; latest observed
  shadow CSV had 19,174 rows.

Conclusion:

- The bribe80/prio1/pre5.5 same-nonce router setup has now produced on-chain
  inclusion in this restarted run. The included variants were the largest
  submitted size in each included same-nonce group.

## 2026-06-11 05:08 +08 - Router Bribe80 / Priority Fee 1 Added Three Missed Groups

Observation:

- `callback_router_live_pre55` and its `caffeinate` watchdog remained running
  with `CALLBACK_BRIBE_SHARE=0.80`, `--priority-fee-gwei 1`, pre-block `5.5s`,
  and simultaneous same-nonce size variants.
- Current restarted CSV had 1,832 rows, 31 submitted variant rows, 2 included
  rows, 7 missed target groups in live stats, and 0 stale rows.
- New whole-target missed groups since the prior included checkpoint:
  - Target `25289331`, WETH/USDC, four variants around `19.7488`, `15.7990`,
    `11.8493`, and `9.8744 WETH`.
  - Target `25289410`, WETH/USDC, three variants around `4.0023`, `3.0017`,
    and `2.5014 WETH`.
  - Target `25289549`, WETH/USDC, four variants around `20.0009`, `16.0005`,
    `12.0004`, and `10.0003 WETH`; submit timing was about `3523ms` before
    target and firm quote timing about `4252-4645ms` before target.
- Raw same-nonce bundle files were present for all three missed targets under
  `diagnostics/router_bundles/`.
- For target `25289549`, private bundle submit reached bloXroute and the
  explicit Titan relay. Target-1 diagnostics reached the coinbase bribe path
  with matching trace value, while target-block diagnostics showed
  `traceValueWei=0`, `callCount=0`, and `matched=False` for checked variants.
- Flashbots bundle stats and conflicting-bundle diagnostics continued to return
  403 access errors; bloXroute trace remained limited by the account daily
  request cap.
- No DNS, insufficient funds, `NativeCallFailed`, or firm quote expiry errors
  were present in the current restarted log.
- `callback_router_v3v4_shadow` remained running and fresh; latest observed
  shadow CSV had 21,646 rows.

Conclusion:

- After the two included bribe80/prio1 transactions, the next missed groups
  returned to the familiar pattern: relay submission and target-1 replay look
  healthy, but target-block replay does not reach the bribe path. This points
  more toward target-block execution/state drift or competition than to DNS,
  funding, or local submit plumbing.

## 2026-06-11 06:08 +08 - Router Bribe80 / Priority Fee 1 Added One Included Target

Observation:

- `callback_router_live_pre55` and its `caffeinate` watchdog remained running
  with `CALLBACK_BRIBE_SHARE=0.80`, `--priority-fee-gwei 1`, pre-block `5.5s`,
  and simultaneous same-nonce size variants.
- Current restarted CSV had 2,470 rows, 50 submitted variant rows, 3 included
  target groups, 11 missed target groups in live stats, and 0 stale rows.
- New included target since the prior checkpoint:
  - Target `25289851`, WETH/USDC, same-nonce four-variant group. The real
    included transaction was
    `0xe20b18137d6eb2191f2050e6cd3c97dbf0647f99c635f129c436d11bf4c12d44`,
    confirmed by `[ROUTER INCLUDED]` receipt poll and Titan relay log lines.
  - Exact included size was about `11.7532 WETH`; CSV expected token net was
    `1.422623270115543 USDC`.
  - Submit timing was about `3901ms` before target; firm quote timing was about
    `4661-4754ms` before target for the included variant.
  - The saved raw bundle contained four same-nonce tx hashes. CSV marked all
    four rows in the same-nonce group as `included=True`, but log receipt
    evidence showed only the largest-size tx hash above as the actual included
    transaction; the smaller same-nonce variants returned receipt-not-found
    warnings.
- New whole-target missed groups since the prior checkpoint:
  - Target `25289844`, WETH/USDC, four variants around `27.75`, `22.20`,
    `16.65`, and `13.875 WETH`.
  - Target `25289849`, WETH/USDC, four variants around `16.7505`, `13.4003`,
    `10.0502`, and `8.3753 WETH`.
  - Target `25289883`, WETH/USDC, four variants around `24.2502`, `19.4002`,
    `14.5501`, and `12.1251 WETH`.
  - Target `25289908`, WETH/USDC, three variants around `14.25`, `11.4`, and
    `8.55 WETH`.
- Raw same-nonce bundle files were present for the included target and all new
  missed targets under `diagnostics/router_bundles/`.
- For checked missed targets such as `25289883` and `25289908`, target-1
  diagnostics again reached the coinbase bribe path with matching trace value,
  while target-block diagnostics showed `traceValueWei=0`, `callCount=0`, and
  `matched=False` for checked variants.
- Flashbots bundle stats and conflicting-bundle diagnostics continued to return
  403 access errors; later bloXroute trace attempts hit the configured
  `max_per_run` cap.
- No DNS, insufficient funds, `NativeCallFailed`, or firm quote expiry errors
  were present in the current restarted log. Two Native firm-quote invalid
  parameter warnings were present earlier in the run, but they did not enter
  submit.
- `callback_router_v3v4_shadow` remained running and fresh; latest observed
  shadow CSV had 25,158 rows.

Conclusion:

- The bribe80/prio1/pre5.5 simultaneous same-nonce router run produced another
  included on-chain target, again with the largest submitted size winning. The
  current CSV row-level included count overstates actual included transactions
  for same-nonce groups; use target-level grouping and `[ROUTER INCLUDED]`
  receipt logs to identify the real on-chain tx hash.

### 2026-06-11 07:06 +08 - Router Bribe80 / Priority Fee 1 Added One Missed Target

- `callback_router_live_pre55` remained healthy under caffeinate with
  `CALLBACK_BRIBE_SHARE=0.80`, `--priority-fee-gwei 1`, `--pre-block-seconds
  5.5`, same-nonce simultaneous size variants, and skip bundle simulation.
- Since the prior checkpoint, target `25290194` submitted four WETH/USDC
  same-nonce variants at about `2704ms` before target:
  `28.250426W`, `22.599715W`, `16.949705W`, and `14.124751W`.
- All four variants missed; raw bundle data was saved at
  `diagnostics/router_bundles/router_bundle_25290194_0x1552903f5d58a149516dec97782ce05d829ce516998b2dc0275b4d1d6b5d52a8_same_nonce_size_variants_WETH_USDC.json`.
- Bundle hashes recorded for the group were
  `0xaa4d348ba401ab23c9a65091466fd9549927278999ac38a67e545ff48936aa4f`,
  `0x8db28e73f5ddf8bc7e2f111df4c9be68090faad54754bf1daf49b43040f44261`,
  `0x12a4db58f4ec9a5fc3a0c8f3add93b2dc34e2d18a2ae4e2218d8fb36db699733`,
  and `0xabb4dc6621e9fc1e1565b3a25ce5bb0b86099a3561e3a7062ed4008a113dac7e`.
- Relay submission reached bloXroute, Titan, Beaver, and Flashbots. Receipt
  polling returned not-found and the monitor logged `not retrying stale tx`.
- Target-1 traces for checked variants matched the expected coinbase bribe path.
  Target-block traces showed `traceValueWei=0`, `callCount=0`, and
  `matched=False`; target-block missed diagnostics used about `427k-429k` gas,
  consistent with a mid-execution/target-state failure rather than a pure relay
  submission failure.
- Latest run stats after this miss: `cycles=1471`, `submit=54`,
  `included=3`, `missed=12`, `stale=0`. No DNS, insufficient funds,
  `NativeCallFailed`, or firm quote expiry errors were present; Native
  firm-quote error count remained `2`.

### 2026-06-11 07:20 +08 - Router Included Profit Reconciled From Receipts

- Reconciled the three bribe80 / priority fee 1 callback-router included txs
  from local CSV plus mainnet receipts:
  `0x0f3d69b315524c8bfd112b3d066c53d68a3f66411ef16b3538ac0cd3ccfc7569`,
  `0xa81ba2e38d1cfc6cc80dd22fce52f6473f139264c38d1c2242be07d719d4dba1`,
  and `0xe20b18137d6eb2191f2050e6cd3c97dbf0647f99c635f129c436d11bf4c12d44`.
- On-chain `RouterCallbackArbExecuted` token profit totaled
  `25.232282 USDC`.
- Actual receipt gas totaled `0.001632319205987409 ETH`; explicit builder bribe
  totaled `0.010957107639671758 ETH`.
- Using the monitor's contemporaneous ETH/USDC conversion for each tx, actual
  gas was about `2.648823 USDC` and explicit bribe was about
  `17.785327 USDC`.
- Approx wallet-level net after actual gas and explicit bribe:
  `4.798132 USDC`.
- The original CSV net sum was `4.446332 USDC`; the receipt-based actual-gas
  reconciliation is about `0.351800 USDC` higher because actual gas used was
  lower than the submit-time gas estimate.

### 2026-06-11 07:36 +08 - Router Bribe80 / Priority Fee 1 Added Missed Target 25290243

- `callback_router_live_pre55` remained healthy under caffeinate with the same
  bribe80 / priority fee 1 / pre5.5 simultaneous same-nonce size-variant setup.
- Target `25290243` submitted four WETH/USDC same-nonce variants about
  `3347ms` before target:
  - `20.000000W`, expected net `1.575699 USDC`.
  - `16.000000W`, expected net `1.505132 USDC`.
  - `12.000000W`, expected net `1.286985 USDC`.
  - `10.000000W`, expected net `1.136851 USDC`.
- All four variants missed. Raw bundle data was saved at
  `diagnostics/router_bundles/router_bundle_25290243_0x1f7996e667a31b8c97f1426736bb8e7f16f5f51a2739f749467cc3ea09f64967_same_nonce_size_variants_WETH_USDC.json`.
- Bundle hashes recorded for the group were
  `0x044ab8bd23b817c319ec4bb7578bcc4e4145ba60a8086cc677c032a0418eb90b`,
  `0x49c18f97c67c3d4e85ec5b58c8f7378682d5037db0d86fcd03dcd4fd79e4fa17`,
  `0x8fbe1c47d18cebaffde5de1a1ad3ea8b116e7be08233932d4d811aaca6008591`,
  and `0x966261cd2612dee09f5759724e897b55921adb3126a9a30a464601112a29f8eb`.
- Relay submission reached bloXroute, Titan, Beaver, and Flashbots. Receipt
  polling returned not-found and the monitor logged `not retrying stale tx`.
- bloXroute trace for this group was skipped because the run hit
  `--bloxroute-trace-max-per-run 20`.
- Target-1 traces for checked variants matched the expected coinbase bribe path.
  Target-block traces showed `traceValueWei=0`, `callCount=0`, and
  `matched=False`; target-block missed diagnostics used about `428k-489k` gas,
  consistent with target-state mid-execution failure rather than pure relay
  non-delivery.
- Latest run stats after this miss: `cycles=1620`, `submit=58`,
  `included=3`, `missed=13`, `stale=0`. No DNS, insufficient funds,
  `NativeCallFailed`, or firm quote expiry errors were present; Native
  firm-quote error count remained `2`.

### 2026-06-11 08:36 +08 - Router Bribe80 / Priority Fee 1 Watchdog Restart Observed

- `callback_router_live_pre55` was observed running under the same watchdog and
  caffeinate with unchanged bribe80 / priority fee 1 / pre5.5 simultaneous
  same-nonce size-variant parameters.
- The active run file had rolled from the earlier `20260611_021023` CSV/log to
  `reports/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_082901.csv`
  and the matching log.
- New active-run stats at observation: `cycles=35`, `submit=0`, `included=0`,
  `missed=0`, `stale=0`; current screen results were negative and no new live
  submit had occurred in the restarted run.
- No DNS, insufficient funds, `NativeCallFailed`, firm quote expiry, or Native
  firm-quote errors were present in the restarted active log.
- `callback_router_v3v4_shadow` was also observed restarted/fresh with active
  shadow CSV
  `reports/callback_router_shadow_v3v4_pre55_sizevariants_screenneg05_prio0_20260611_082521.csv`.

### 2026-06-11 08:44 +08 - Included Tx Mentor Workbook And V3/V4 Shadow Summary

- Created mentor-facing workbook
  `/Users/wangjiashu/Desktop/router_included_profit_summary_for_mentor.xlsx`
  summarizing the three reconciled router included txs, exact WETH sizes,
  on-chain token profit, actual gas, explicit builder bribe, approximate wallet
  net, priority fee setting, and bribe share setting.
- The three included raw bundle files each contained Native router V3
  `0xa540ec8C73322200d68E1B86c471A5C850854f22` and did not contain Native
  router V4 `0x8a2ddc0461Fcf96F81a05529Bed540d4f1eb2a00`; the profitable live
  txs therefore used Native V3.
- Across local monitor-side V3/V4 shadow CSVs, paired rows with comparable
  `native_amount_out_weth` and gross profit showed V4 equal to V3 in
  `17842/17842` samples. Net profit was equal in `17696` samples and lower for
  V4 in `146` samples due to higher V4 gas estimates. This remains shadow-only
  evidence, not live V4 PnL.

### 2026-06-11 09:13 +08 - Project Included Ledger Workbook Created

- Created project-local included ledger workbook
  `reports/router_included_ledger.xlsx` for ongoing included transaction
  tracking.
- The first version contains the three fully reconciled recent router included
  txs and a pending historical sheet for two older included tx hashes already
  listed in the callback-router strategy note.
- The ledger is intended to be appended after each future included event with
  tx hash, target block, strategy, pair, size, gross/token profit, actual gas,
  explicit builder bribe, approximate wallet net, priority fee, bribe share,
  Native router version/address, evidence source, and notes.

### 2026-06-11 09:20 +08 - Included Ledger Reshaped And Historical Rows Backfilled

- Rebuilt `reports/router_included_ledger.xlsx` as a single cross-strategy
  `Included Ledger` table with separate columns for tx hash, strategy,
  priority fee, bribe share, size, route, quote token, expected net, token
  profit, gas, bribe, wallet net, status, evidence, and notes.
- Backfilled all locally confirmed included tx hashes found from docs/logs/CSVs:
  two single-pool callback txs, six multi-pool router callback txs, and one
  Curve-router callback tx.
- For target `25289851`, only the receipt-confirmed real same-nonce winner
  `0xe20b18137d6eb2191f2050e6cd3c97dbf0647f99c635f129c436d11bf4c12d44`
  is recorded as included; smaller same-nonce CSV rows marked `included=True`
  are treated as row-level false positives because receipt polling returned
  not-found for them.

### 2026-06-11 09:21 +08 - Retired Native Router V4 Test Path

- Stopped the `callback_router_v3v4_shadow` tmux watchdog/session. The active
  `callback_router_live_pre55` V3 submit watchdog was left running.
- Removed the temporary Native firm-quote version plumbing from
  `feeds/native_rfq.py` and `optimizer/callback_router_profit_calculator.py`.
  Native firm quotes now use the API default behavior again, matching the
  current V3 live path.
- Removed monitor-side V3/V4 shadow CLI/code from `callback_router_monitor.py`
  and deleted `scripts/native_firm_quote_version_compare.py`.
- Durable conclusion: continue callback-router live execution on Native Router
  V3/default firm quote behavior. V4 is not an active experiment.

### 2026-06-11 09:44 +08 - Router Bribe80 / Priority Fee 1 DNS Restart Observed

- `callback_router_live_pre55` remained under the same pre5.5 / bribe80 /
  priority fee 1 watchdog and `caffeinate` command, but the active run rolled
  forward again to
  `reports/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_094112.csv`
  and the matching log.
- The preceding active log
  `logs/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_082901.log`
  ended after a DNS/name-resolution failure while reading chain state, causing
  the watchdog to restart. Hostname resolution was healthy at the follow-up
  check.
- New active-run stats at observation: `cycles=14`, `submit=0`,
  `included=0`, `missed=0`, `stale=0`. Current screen results remained
  negative and no new same-nonce size-variant submit had occurred in the new
  run.
- The stopped/removed `callback_router_v3v4_shadow` path was not restarted.

### 2026-06-11 11:38 +08 - Multi-Leg OKX Screen/Size Planning Notes

- Recorded external planning guidance for the multi-leg Morpho + Native line;
  no code or live process was changed in this entry.
- Mentor guidance: with the newer Native API/key assumptions, the multi-leg hot
  loop may start work at the beginning of the observed block and only needs the
  profitable private bundle to land in the next block, instead of waiting until
  a late pre-target window for every request.
- Claude/Gemini guidance under evaluation: use OKX `/quote` as a broad screen
  and request `/swap` executable calldata only for the finalist. Local Uni V3
  multi-pool best-size should be treated as a conservative lower-bound size
  prior for OKX, so hot scans should probe around and above that local size
  rather than only descending multipliers.
- Follow-up design guardrails accepted before implementation: for OKX-first
  Family A, Native's WETH sell size must be derived from OKX's executable
  minimum/guaranteed WETH output rather than quoted `toTokenAmount`; any
  excess WETH from the actual OKX fill should stay in the profit basket. The
  first implementation should explicitly use OKX-first / Native-reactive flow
  rather than Native-first quote locking, and should define the first-positive
  submit behavior before adding same-nonce replacement variants.
- New Native API/key assumption reopens the Native-first design path: if Native
  firm quotes can be held and executed with effectively no slippage, the
  simpler hot candidate may become `USDC -> Native -> WETH -> OKX -> USDC`
  with OKX as the final exact-in exit and Morpho repayment guarded by the final
  USDC balance check. This avoids the OKX-first issue of sizing a Native WETH
  sell leg from an uncertain OKX WETH output, but shifts final-output risk to
  the OKX USDC receive amount and still requires `excludePoolAddresses` plus
  on-chain `minProfitDelta`.
- Candidate path set refined to two Native-first mirror directions for the next
  implementation plan: (1) borrow WETH, execute Native `WETH -> USDC`, then OKX
  `USDC -> WETH`, repay WETH, and keep WETH surplus; (2) borrow USDC, execute
  Native `USDC -> WETH`, then OKX `WETH -> USDC`, repay USDC, and keep USDC
  surplus. In both directions the final OKX output must satisfy the Morpho
  repay token balance check plus profit/margin; OKX must continue excluding
  Native-like pool/router addresses.

### 2026-06-11 10:09 +08 - Router Bribe60 / Priority Fee 1 Day-Run Started

- Stopped the existing `callback_router_live_pre55` watchdog that was running
  pre5.5 / bribe80 / priority fee 1.
- Started a new `callback_router_live_pre55` watchdog for a day-long bribe60
  live experiment while keeping the other live knobs unchanged:
  `CALLBACK_BRIBE_SHARE=0.60`, `MAX_FIRM_QUOTE_AGE_MS=30000`,
  `--pre-block-seconds 5.5`, `--priority-fee-gwei 1`,
  `--screen-cost-gas-units 450000`, `--min-screen-net-quote 0`,
  `--min-submit-net-quote 0.5`, `--min-live-profit-quote 0.5`,
  `--direct-submit-min-net-quote 2.0`,
  `--size-variant-multipliers 1,0.8,0.6,0.5`,
  `--same-nonce-size-variants`, `--skip-bundle-sim`,
  `--bloxroute-trace-delay-seconds 660`, and
  `--bloxroute-trace-max-per-run 20`.
- New label:
  `router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1`.
  New first CSV/log:
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_100920.csv`
  and the matching log.
- Verified the new process and `caffeinate` were running, relays included
  Flashbots, Beaver, Titan, and bloXroute, and
  `logs/callback_router_live_latest.log` pointed to the new bribe60 log.
- Updated the `router-30m-low-report` heartbeat automation to monitor/restart
  the bribe60 experiment instead of the old bribe80 run.

### 2026-06-11 10:40 +08 - Contract Funds Withdrawn To Router Owner Wallet

- Temporarily stopped `callback_router_live_pre55` to avoid nonce contention
  between owner-wallet withdraw transactions and live private bundle submission.
- Before stopping, the first bribe60 run
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_100920.csv`
  had reached `cycles=144`, `submit=4`, `included=0`, `missed=1`,
  `stale=0`. The submitted same-nonce target was `25291200` WETH/USDC with
  size variants about `16.0028`, `12.8023`, `9.6017`, and `8.0014` WETH.
- Withdrew trapped ERC20 balances back to the multi-pool router owner wallet
  `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45`:
  - Router contract `0x5017377b172462c53f135e8A59DF45b19Fc94618` USDC:
    tx `0xf9b7407da1fa0558642738dc7381985e898372923008c86ec0098a77c8980f42`.
  - Curve router contract `0x799Acc7253537D59B873Bcf3e284236764cD8B1f`
    USDC: tx
    `0xd360ed2a6813d1c3871e85576f5ed7d654d48dd7bb9a038a5f33d29343917247`.
  - Old callback contract `0x6f256cAE568C73A0f3E643cdEF817E4312f5A183`
    USDC: tx
    `0xac42d47485bfd9f4d2d00f992073de4f44894b5c773d735ac8c56b936dcfc240`.
  - Old callback contract USDT: tx
    `0x671a662fa299508e926ff1d0bd7f8495c50872ab805f236056a7eaee92a6e980`.
- Post-withdraw balance check at block `25291284`: owner wallet held
  `0.041648697 ETH`, `75.465043 USDC`, and `11.176023 USDT`; the router,
  curve-router, old-callback, and multileg contracts held zero ETH/WETH/USDC/
  USDT in the checked set.
- Restarted `callback_router_live_pre55` with the same bribe60 / priority fee
  1 / pre5.5 watchdog parameters. New active CSV:
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_103948.csv`.

### 2026-06-11 12:43 +08 - Bribe60 Target 25291827 Missed With Target-State Native Failure

- The active bribe60 / priority fee 1 run submitted four same-nonce WETH/USDC
  variants for target block `25291827`: about `20`, `16`, `12`, and `10` WETH,
  with CSV net estimates `4.1702`, `3.8159`, `3.1847`, and `2.7648` USDC.
  The group submitted about `3731 ms` before the target block and was marked
  missed, with no included variant.
- Relay submission reached bloXroute, Titan, Beaver, and Flashbots. Flashbots
  bundle stats / conflicting-bundle calls returned access/transport errors;
  bloXroute trace for the `10 WETH` variant reported initial simulation no
  errors but final simulation error. Other bloXroute trace calls hit the
  account's daily request limit.
- Missed diagnostics showed target-1 (`25291826`) execution matched the bribe
  path for all variants, but target block (`25291827`) coinbase traces had
  `traceValueWei=0`, `callCount=0`, `matched=False`.
- `scripts/router_native_transfer_trace.py --blocks target-1,target` saved
  `diagnostics/router_native_transfer_traces/native_transfer_trace_25291827_20260611_044315.json`.
  It confirmed target-1 Native/WETH and quote-token flows matched exactly for
  all variants, while target block WETH actual was `0` for all variants. Quote
  actual was about `9.05%` lower than quote expected, so this miss is evidence
  of target-state Native calldata failure/slippage rather than simple DNS,
  balance, or relay submission failure.

### 2026-06-11 15:18 +08 - Multi-Leg Native-First NW/NU Code Path Added

- Added two new multi-leg detector families without restarting the running
  `multileg_hot_live_submit` watchdog:
  - `NW.WETH.NATIVE_SELL_WETH.AGG_BUY_WETH_USDC`: borrow WETH, execute locked
    Native firm quote `WETH -> USDC`, then spend all USDC through OKX/
    DexAggregator to buy WETH back and repay Morpho.
  - `NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC`: borrow USDC, execute locked
    Native firm quote `USDC -> WETH`, then sell all WETH through OKX/
    DexAggregator back to USDC and repay Morpho.
- OKX/DexAggregator output in diagnostics remains a configurable executable
  floor. The first Native-first code version defaulted to a `5 bps` OKX
  slippage floor and `0 bps` extra buffer.
- Added `MULTILEG_NATIVE_FIRST_MODE=1` hot-loop branch. It builds a WETH/USDC
  local prior from Native orderbook + the two configured Uni V3 WETH/USDC
  pools, then tests `NW` and `NU` candidates at multipliers
  `1,1.25,1.5,1.75` on one-second cadence. In this mode the default block
  window starts near the next block start (`pre_target_s=11`) and stops
  `1s` before target. First positive candidate triggers the existing final
  `eth_call` + private submit path; there is no same-nonce replacement yet.
- Fork replay candidate filtering now accepts the new `NW`/`NU` shape pair.
- Verification: `python3 -m py_compile` passed for the detector, hot loop, fork
  replay, and detector tests. `python -m unittest
  tests.test_multileg_morpho_native_detector -v` passed `20/20`. A synthetic
  offline `NW,NU` detector smoke generated both shape summaries successfully.

### 2026-06-11 15:24 +08 - Multi-Leg OKX Floor Loosened To 0/0

- Changed the default OKX/DexAggregator floor parameters for multi-leg:
  `MULTILEG_AGG_SLIPPAGE_BPS=0` and `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`.
- Rationale: Native-first candidates still require final mainnet `eth_call` and
  on-chain BalanceCheck before private submit, so an optimistic OKX amount can
  be allowed into simulation instead of being rejected early by a detector-side
  floor. If state moves or the OKX calldata cannot return enough repay/profit,
  `eth_call` or the on-chain gate should reject the transaction atomically.
- Code changed only; the currently running `multileg_hot_live_submit` A/AR
  watchdog was not restarted and therefore did not pick up this default change.

### 2026-06-11 15:43 +08 - Owner Stables Converted To ETH And Half Sent To Executor

- Paused `callback_router_live_pre55` before owner-wallet funding operations to
  avoid live router nonce conflicts. No other live sessions were stopped.
- Converted owner wallet `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45`
  stable balances to WETH through Uniswap V3 0.05% pools with a 99.5% quoted
  minimum, then unwrapped WETH to ETH:
  - USDC approve: tx
    `0xc1698dbeedf36085b40056d66cd091ee6132a0e619f8be2583c6b4a8776c2f69`.
  - USDC -> WETH swap: tx
    `0xc6c64558ef460d863c28fd096b65e255292c08c1e2989d6b7c7a2672cb01fe07`.
  - USDT approve: tx
    `0xfe27366f2d0d677110a62bc515e1aaf637c12b1aa45fcbcb2d18b5e84e952c74`.
  - USDT -> WETH swap: tx
    `0xb4a9f1f8e608cb6c9bd15e23c64838278e9cd4f8aec342c41ad75f82404b626c`.
  - WETH unwrap: tx
    `0x241240fb978bbc32e6c2bae7642eb670bc9a8b239352a9f5975402392e1f25b4`.
- Transferred half of the post-unwrap owner ETH balance to executor/profit
  wallet `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`: tx
  `0x32565846015e93afa873bf3cf33b968c48a5a4a5b198a0301187af420d13ffe2`.
- Post-operation balance check at block `25292798`: owner held
  `0.046767493362598278 ETH`; executor/profit held
  `0.071936939827299613 ETH`; both held zero WETH/USDC/USDT/DAI in the checked
  set. The checked multi-leg contract also held zero ETH/WETH/USDC/USDT/DAI.
- Restarted `callback_router_live_pre55` with unchanged bribe60 / priority fee
  1 / pre5.5 same-nonce size-variant parameters. New active CSV:
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_154329.csv`.

### 2026-06-11 15:48 +08 - Router Missed Submit Review Since Latest Included

- Reviewed all callback-router submit rows after the latest included target
  `25289851` / tx
  `0xe20b18137d6eb2191f2050e6cd3c97dbf0647f99c635f129c436d11bf4c12d44`.
  The checked window contained 11 submitted target blocks and 40 same-nonce
  variant transactions, all not included.
- Transfer traces were regenerated for target-1 and target states under
  `diagnostics/router_native_transfer_traces/native_transfer_trace_*.json`.
  Classification by target state:
  - Native matched but whole call reverted: targets `25289883`, `25289908`,
    `25290194`, `25290672`, `25291200` (19 variants). These are not Native
    output slippage; target-block traces still ended in `execution reverted`,
    and coinbase trace showed no direct bribe call.
  - Native partial underfill: target `25290243` (4 variants), with WETH
    underfill about `-922` to `-1013 bps`.
  - Native zero-WETH target-state failure: targets `25291827`, `25292714`,
    `25292730`, `25292738`, `25292752` (17 variants). Most also had quote-token
    mismatch; `25292730` had quote matched but zero WETH output, still
    incompatible with callback repayment.
- All checked target-block coinbase traces showed `traceValueWei=0` and
  `callCount=0`, so none reached the explicit bribe call path. Bundle stats and
  conflicting-bundle diagnostics remained mostly blocked by Flashbots 403 /
  bloXroute account daily trace limits, so they do not identify builder
  competition as the primary cause.

### 2026-06-11 15:55 +08 - Native API Key Cleanup Verified

- Re-checked Native API key configuration using redacted comparisons only. The
  active `.env` `NATIVE_API_KEY` matches the user-provided managed key; the key
  value is intentionally not recorded here.
- Confirmed visible active Native-using Python processes inherit the new key:
  `callback_router_monitor.py`, `multileg_block_timed_hot_loop.py`, and the
  current `multileg_live_shadow` detector process.
- Removed the previous hard-coded Native API key from project-distributed
  reference files by replacing it with placeholders in `.env.example` and
  `native.docs`. A follow-up search outside logs/reports/diagnostics found no
  remaining old-key literal.

### 2026-06-11 15:56 +08 - Multi-Leg Native-First Live Hot Loop Started

- Re-checked executor/profit wallet
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8` at block `25292838`: it held
  `0.071936939827299613 ETH` and zero WETH/USDC/USDT/DAI.
- Stopped the old `multileg_hot_live_submit` A/AR watchdog and started a new
  `multileg_hot_live_submit` watchdog in `MULTILEG_NATIVE_FIRST_MODE=1` at
  about 15:54 +08.
- Parameters: OKX-only aggregator legs, `OKX_DISABLE_RFQ=false`,
  `MULTILEG_HOT_LIVE_SUBMIT=1`, `MULTILEG_ENABLE_PRIVATE_SUBMIT=1`,
  `MULTILEG_BRIBE_SHARE=0.5`, `MULTILEG_ANCHORED_MARGIN_USDC=5`,
  `MULTILEG_HOT_QUOTE_MAX_AGE_MS=24000`, `MULTILEG_PRE_TARGET_SECONDS=11`,
  `MULTILEG_STOP_BEFORE_TARGET_SECONDS=1`,
  `MULTILEG_NATIVE_FIRST_MULTIPLIERS=1,1.25,1.5,1.75`,
  `MULTILEG_NATIVE_FIRST_CANDIDATE_INTERVAL_SECONDS=1`,
  `MULTILEG_AGG_SLIPPAGE_BPS=0`, `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`,
  `MULTILEG_PRIORITY_FEE_GWEI=0`, `MULTILEG_TX_GAS_LIMIT=0`, and skip bundle
  sim.
- Fixed `scripts/multileg_block_timed_hot_loop.py` so Native-first async
  clients reuse one event loop. Without this fix, the first restart initialized
  but then failed every round with `RuntimeError:Event loop is closed`.
- First observed healthy rounds produced `NU` candidates
  (`1x,1.25x,1.5x,1.75x`) with `status=none`; no private submit fired in the
  checked sample.

### 2026-06-11 16:10 +08 - Dedicated Morpho Native OKX WETH/USDC Line Added

- Added a new independent Morpho Blue flash-liquidity strategy line for
  WETH/USDC only. It does not reuse or modify callback router, callback curve,
  multi-leg aggregator, or aggregator live execution code.
- New Solidity executor:
  `contracts/src/MorphoNativeOkxWethUsdcArb.sol`.
  It supports two fixed paths:
  `borrow WETH -> Native WETH/USDC -> OKX USDC/WETH -> repay WETH` and
  `borrow USDC -> Native USDC/WETH -> OKX WETH/USDC -> repay USDC`.
  The contract is owner-only, uses Native/OKX router and OKX spender allowlists,
  gates stale quotes by deadline, checks OKX output, checks token profit, and
  pays direct coinbase bribe after Morpho settlement.
- New Python files:
  `morpho_native_okx_weth_usdc_monitor.py`,
  `optimizer/morpho_native_okx_weth_usdc_calculator.py`, and
  `executor/morpho_native_okx_weth_usdc_executor.py`.
  The monitor watches the configured two Uni V3 WETH/USDC pools for local
  split-sizing signal, then requests exact Native firm quote and OKX executable
  calldata for multipliers over the local best size.
- Added `MORPHO_BLUE`, `MORPHO_NATIVE_OKX_WETH_USDC_CONTRACT`,
  `MORPHO_NATIVE_OKX_BRIBE_SHARE`, and `MORPHO_NATIVE_OKX_GAS_LIMIT` settings.
- Removed the old dedicated Aave flashloan Solidity files:
  `contracts/src/NativeUniFlashLoanArb.sol`,
  `contracts/script/DeployNativeUniFlashLoan.s.sol`, and
  `contracts/test/NativeUniFlashLoanArb.t.sol`.
  Legacy `ArbitrageBot.sol` remains untouched because it is a separate
  historical proof/assignment contract.
- Verification:
  `forge build --contracts contracts/src/MorphoNativeOkxWethUsdcArb.sol`
  succeeded; `python -m py_compile` succeeded for the new monitor/calculator/
  executor. A one-cycle dry smoke with `--simulate none`, `--max-weth 0.2`,
  `--step-weth 0.2`, and multiplier `1` initialized the two WETH/USDC pools,
  found a USDC-borrow base candidate, and completed Native firm quote plus OKX
  exact evaluation. The sampled net was negative, so no eth_call, simulation,
  or submit was attempted.

### 2026-06-11 16:28 +08 - Morpho Native OKX WETH/USDC Deployed And Live Started

- Deployed `MorphoNativeOkxWethUsdcArb` to mainnet using the same owner wallet
  as the callback router:
  `0x62c35D40F5Dd1150FE2Af3A8bc5EE277698f8d5b`.
- Deployment tx:
  `0xdbfab63cfd8151254173ba79debb12e7fb648e62d09f0d8d1e12b60025b45d63`.
- Initialized allowlists:
  - Native V3 router:
    `0xa540ec8C73322200d68E1B86c471A5C850854f22`, tx
    `0xc14962af6360b901c9b85b32c0edef3f2334dc1b8c69d1790bf43cd16b6a53b5`.
  - OKX router:
    `0x28b1Dc1a5E3699A428BC51d234DFab7C9CB2a183`, tx
    `0x52c87e236611751e6b261a866375c6e42b565eee692cc3a5b6146bc3ec89b2d1`.
  - OKX approval spender:
    `0x40aA958dd87FC8305b97f2BA922CDdCa374bcD7f`, tx
    `0x745c8857441f29661bb189f3cc96bbdacd0d92fbe0c3eb4ab0cc11bd3b2b95f3`.
- Updated `.env` with
  `MORPHO_NATIVE_OKX_WETH_USDC_CONTRACT_ADDRESS=0x62c35D40F5Dd1150FE2Af3A8bc5EE277698f8d5b`.
- Started a separate `morpho_native_okx_weth_usdc_live` tmux watchdog under
  `caffeinate`; existing callback router and multi-leg sessions were not
  stopped. Initial parameters: `--submit`, `--simulate both`,
  `--pre-block-seconds 8.5`, `--priority-fee-gwei 0`,
  `MORPHO_NATIVE_OKX_BRIBE_SHARE=0.5`, `MAX_FIRM_QUOTE_AGE_MS=30000`,
  `OKX_DISABLE_RFQ=false`, and Native V3/V4/CreditVault/Bridge addresses in
  `OKX_EXCLUDE_POOL_ADDRESSES`.
- The first live start with multipliers `1,1.1,1.25,1.5,1.75,2,2.25` hit OKX
  429 pressure. A second start with `1,1.1,1.25` still saw 429s while the
  existing multi-leg OKX hot loop was active. The running watchdog was reduced
  to `--multipliers 1` to preserve OKX request budget while still keeping the
  new line live.
- Early observed live samples completed Native firm quote + OKX exact swap but
  were net negative, so `min-sim-profit=0` filtered them before eth_call/
  Flashbots simulation and no bundle was submitted. At the post-start balance
  check, the owner wallet held about `0.046281327064956686 ETH`.

### 2026-06-11 16:34 +08 - Morpho Native OKX Bribe Share Raised To 0.85

- Reviewed the prior `morpho_native_okx_weth_usdc_live` single-multiplier log
  before restart. Observed: 31 cycles, 29 exact Native+OKX evaluations, 4 OKX
  429 responses, zero bundle submits, and zero inclusions. Best exact net was
  about `-0.76720005 USDC`; worst exact net was about `-1.29848688 USDC`.
- Restarted only the dedicated `morpho_native_okx_weth_usdc_live` tmux watchdog;
  callback router and multi-leg sessions were not stopped.
- New active parameter: `MORPHO_NATIVE_OKX_BRIBE_SHARE=0.85`. Other live
  parameters were preserved: `--submit`, `--simulate both`,
  `--pre-block-seconds 8.5`, `--priority-fee-gwei 0`, `--multipliers 1`,
  Native V3/V4/CreditVault/Bridge in `OKX_EXCLUDE_POOL_ADDRESSES`, and
  `caffeinate`.
- First observed bribe85 cycles still produced net-negative exact results
  around `-0.9998 USDC`; no eth_call, simulation, or bundle submit fired.

### 2026-06-11 16:36 +08 - Morpho Native OKX Pre-Block Timing Reduced To 4s

- Restarted only the dedicated `morpho_native_okx_weth_usdc_live` tmux watchdog;
  callback router and multi-leg sessions were not stopped.
- Changed `--pre-block-seconds` from `8.5` to `4` because `8.5s` was considered
  too early for the desired hot timing. Preserved `MORPHO_NATIVE_OKX_BRIBE_SHARE=0.85`,
  `--multipliers 1`, `--priority-fee-gwei 0`, `--simulate both`, and the same
  Native V3/V4/CreditVault/Bridge OKX exclusion list.
- Gas modeling clarification: the current prefilter/exact calculation uses
  `MORPHO_NATIVE_OKX_GAS_LIMIT=900000` gas units as the conservative gas
  estimate. More accurate `eth_call` + `estimate_gas` is already wired in
  `executor.eth_call()` and logged as `eth_call_gas_estimate`, but live samples
  have been net negative so they have not yet reached the eth_call stage.
- First observed pre4 cycle completed Native + OKX exact evaluation with net
  about `-0.97498218 USDC`; no eth_call, simulation, or bundle submit fired.

### 2026-06-11 16:42 +08 - Morpho Native OKX Priority Fee 1 And Gas 300k

- Restarted only the dedicated `morpho_native_okx_weth_usdc_live` tmux watchdog;
  callback router and multi-leg sessions were not stopped.
- Changed `--priority-fee-gwei` from `0` to `1` and set
  `MORPHO_NATIVE_OKX_GAS_LIMIT=300000` in the process environment. Preserved
  `MORPHO_NATIVE_OKX_BRIBE_SHARE=0.85`, `--pre-block-seconds 4`,
  `--multipliers 1`, `--simulate both`, and the same Native V3/V4/CreditVault/
  Bridge OKX exclusion list.
- Current implementation uses `MORPHO_NATIVE_OKX_GAS_LIMIT` both as the
  off-chain gas-cost estimate for screening and as the transaction gas limit.
  `executor.eth_call()` still performs `eth_call` plus `estimate_gas` for any
  candidate that passes `min-sim-profit`; Flashbots/builder simulation remains
  enabled before submit.
- First observed post-restart cycles completed Native + OKX exact evaluation
  with net results around `-0.72` to `-0.79 USDC`; no eth_call, simulation, or
  bundle submit fired in the checked sample.

### 2026-06-11 16:52 +08 - Morpho Native OKX Same-Nonce Size Variants Added

- Changed only `morpho_native_okx_weth_usdc_monitor.py`; callback router,
  callback curve, and multi-leg code were not edited.
- Added `--same-nonce-size-variants` support for the dedicated Morpho Native
  OKX WETH/USDC monitor. When enabled, exact multiplier results that pass
  `min-sim-profit` are grouped by the best result's direction, each candidate
  still runs through eth_call plus Flashbots/builder simulation, and all ready
  variants are signed with the same pending nonce and submitted concurrently as
  separate one-transaction bundles.
- The submission path reuses the existing `FlashbotsClient`, so each variant is
  submitted to the configured Flashbots relay set (`relay.flashbots.net`,
  Beaver, Titan) plus bloXroute when enabled.
- Restarted only the `morpho_native_okx_weth_usdc_live` watchdog under
  `caffeinate` with `--multipliers 1,0.9,0.8,0.6` and
  `--same-nonce-size-variants`, preserving `MORPHO_NATIVE_OKX_BRIBE_SHARE=0.85`,
  `MORPHO_NATIVE_OKX_GAS_LIMIT=300000`, `--pre-block-seconds 4`,
  `--priority-fee-gwei 1`, `--simulate both`, and the same Native V3/V4/
  CreditVault/Bridge OKX exclusion list.
- First observed cycles evaluated multiple exact variants but remained
  net-negative, so no eth_call, bundle simulation, or submit fired. OKX HTTP
  429 appeared on later variants (`0.8x`/`0.6x`) in the checked sample, so
  request budget remains a live constraint for this four-variant run.

### 2026-06-11 17:11 +08 - Stopped Incorrect Morpho Native OKX Live Session

- Stopped only the `morpho_native_okx_weth_usdc_live` tmux watchdog because the
  intended next Morpho line should be Native + Uni V3 WETH/USDC pools, not OKX
  aggregator execution. The stopped process had been running
  `morpho_native_okx_weth_usdc_monitor.py` in submit mode with multipliers
  `1,0.9,0.8,0.6`.
- Confirmed after stop that `callback_router_live_pre55`,
  `multileg_hot_live_submit`, `multileg_live_shadow`, and `multileg_fork_anvil`
  remained running. No callback router or multi-leg process was changed.

### 2026-06-11 18:32 +08 - Morpho Native UniV3 WETH/USDC Line Implemented

- Added an independent Native + direct Uni V3 WETH/USDC Morpho flash-liquidity
  line without editing callback router or multi-leg live code:
  - `contracts/src/MorphoNativeUniV3WethUsdcArb.sol`
  - `contracts/script/DeployMorphoNativeUniV3WethUsdc.s.sol`
  - `morpho_native_univ3_weth_usdc_monitor.py`
  - `optimizer/morpho_native_univ3_weth_usdc_calculator.py`
  - `executor/morpho_native_univ3_weth_usdc_executor.py`
- Added `MORPHO_NATIVE_UNIV3_*` settings for contract address, bribe share,
  screen gas units, and tx gas limit. The new monitor keeps
  `--screen-gas-units` separate from `--tx-gas-limit`.
- The new Solidity executor uses Morpho Blue flash liquidity, validates a
  Native firm-quote call, and executes one or more direct Uniswap V3 pool
  `swap` legs. It allowlists Native router targets and Uni V3 pools separately;
  OKX/DexAggregator calldata is not part of this path.
- The calculator recomputes the two-pool Uni V3 route for every multiplier
  (`1,0.9,0.8,0.6`) instead of scaling the `1x` allocation. A raw-rounding cap
  was added so tiny float-to-raw differences do not drop valid variants.
- Deleted the incorrect OKX Solidity source
  `contracts/src/MorphoNativeOkxWethUsdcArb.sol` and its stale Foundry artifact
  after the Uni V3 line compiled. The already-deployed historical OKX contract
  remains on-chain, but its source is no longer part of the active code path.
- Updated project boundary docs so future work treats the new Morpho Native
  UniV3 line as the active independent line, while the old Aave-style flashloan
  and Morpho Native OKX lines remain paused/historical unless explicitly
  reopened.
- Verification:
  - Python compile passed for the new monitor/calculator/executor and settings.
  - `forge build` passed for the full project after deleting the incorrect OKX
    contract source.
  - A no-submit/no-simulation smoke produced four exact Native+UniV3 variants
    for multipliers `1,0.9,0.8,0.6`; all were net negative in the checked
    sample, so no eth_call, simulation, or submit fired.
- Re-ran the no-submit/no-simulation smoke at 18:39 +08 after documentation and
  artifact cleanup. Pool initialization succeeded, the monitor produced one
  base candidate and four exact multiplier candidates, best checked net was
  about `-0.697991 USDC`, and no eth_call, bundle simulation, or submit fired.
- No new live watchdog was started and no new contract was deployed. Existing
  callback router and multi-leg live sessions were left running.

### 2026-06-11 16:22 +08 - Multi-Leg Native-First NW/NU Fallback Enabled

- Changed `scripts/multileg_block_timed_hot_loop.py` so Native-first scan plans
  still generate a direction when the local Uni/Native prior has no best
  candidate. The fallback size is controlled by
  `MULTILEG_NATIVE_FIRST_FALLBACK_WETH` and defaults to `0.2 WETH`.
- Restarted `multileg_hot_live_submit` with
  `MULTILEG_NATIVE_FIRST_FALLBACK_WETH=0.2`; other Native-first live-submit
  knobs were intentionally kept the same: OKX-only, RFQ enabled,
  `MULTILEG_BRIBE_SHARE=0.5`, margin `5 USDC`, quote max age `24000ms`,
  `pre_target_s=11`, `stop_before_s=1`, multipliers `1,1.25,1.5,1.75`,
  candidate cadence `1s`, zero priority fee, and OKX floor/slippage `0/0`.
- First observed full round produced eight candidates per target block:
  `NW_1x,NU_1x,NW_1.25x,NU_1.25x,NW_1.5x,NU_1.5x,NW_1.75x,NU_1.75x`.
  The first startup block was too late for all candidates and one detector
  timed out; the next observed block completed the eight-candidate sequence
  with no positive candidate and no private submit.

### 2026-06-11 17:00 +08 - Multi-Leg Private Submit Relay Detail Added

- Changed `executor/flashbots_client.py` and
  `scripts/multileg_private_submit_once.py` so future multi-leg one-candidate
  private submit summaries record relay-level details instead of only an
  `included`/`missed` boolean.
- The submit path now persists configured Flashbots-like relay submissions,
  bundle hashes, bloXroute submission state, per-relay wait results, and
  included relay(s). The underlying fanout still uses `FLASHBOTS_RELAY_URLS`
  (Flashbots, Beaver, Titan by default) plus bloXroute when configured.
- Added `--nonce` to `scripts/multileg_private_submit_once.py` so a future
  hot-loop batch path can submit same-nonce size variants explicitly. The
  currently running `multileg_hot_live_submit` watchdog was not restarted by
  this code-only change and still submits only the first positive candidate.
- Verification: `python3 -m py_compile executor/flashbots_client.py
  scripts/multileg_private_submit_once.py` passed. Recent checked multi-leg
  hot-loop logs still showed `status=none`, so no live bundle fired during
  this patch.

### 2026-06-11 17:35 +08 - Multi-Leg Native-First Heartbeat: RPC DNS Degradation

- Heartbeat check found `multileg_hot_live_submit` still running in the
  Native-first `NW`/`NU` fallback0.2 configuration, with no positive candidate,
  no final `eth_call`, no private submit, and no included/missed multi-leg
  bundle in the checked window.
- The last ~25 minutes were degraded by repeated block polling failures:
  `block_poll_error=ConnectionError` / DNS resolution failure for the current
  HTTP RPC host. The process later resumed block observation, but only 17
  recent hot JSONL rows were generated in the 25-minute mtime window.
- Recent diagnostics still show the same non-viable pattern:
  `native_first_weth_repay_underfill`, `native_first_usdc_repay_underfill`,
  and `unprofitable[net≈-22.xx<=0]`; zero viable positive rows.
- Public balances were unchanged in the checked token set: executor/profit
  wallet held `0.071936939827299613 ETH` and zero WETH/USDC/USDT/DAI; the
  multi-leg contract held zero ETH/WETH/USDC/USDT/DAI.

### 2026-06-11 18:18 +08 - Multi-Leg Native-First Heartbeat: RPC Degradation Continued

- Heartbeat check found `multileg_hot_live_submit` still alive in the same
  Native-first `NW`/`NU` fallback0.2 live-submit configuration. No positive
  candidate, final `eth_call`, private submit, included bundle, or missed
  bundle appeared in the checked window.
- RPC/block polling degradation continued: recent log tail contained repeated
  DNS/block-poll errors for the configured HTTP RPC host, 11 stop-window skips,
  and only 106 hot JSONL rows in the 25-minute mtime window.
- Recent hot candidates remained non-viable: all 106 JSONL rows were rejected,
  with main reasons still `unprofitable[net≈-22.xx<=0]`,
  `native_first_weth_repay_underfill`, and
  `native_first_usdc_repay_underfill`. Local prior was occasionally positive
  but detector `status` remained `none`, so nothing reached private submit.
- Public balances were unchanged in the checked token set: executor/profit
  wallet held `0.071936939827299613 ETH` and zero WETH/USDC/USDT/DAI; the
  multi-leg contract held zero ETH/WETH/USDC/USDT/DAI.

### 2026-06-11 18:43 +08 - Multi-Leg Native-First Heartbeat: Candidate Flow Recovered, No Submit

- Heartbeat check found `multileg_hot_live_submit` still alive in the same
  Native-first `NW`/`NU` fallback0.2 live-submit configuration. The recent
  window had recovered candidate production after the earlier RPC/block-poll
  degradation: 499 hot JSONL rows and 124 observed target blocks were present.
- No positive candidate, nonzero detector net, final `eth_call`, private submit,
  included bundle, or missed bundle appeared in the checked window.
- Recent diagnostics remained fully rejected: 499/499 rows rejected, split
  across `NW` 274 and `NU` 225. Best recorded net was still negative
  (`-22.0635` USDC), with main rejects `unprofitable[net≈-22.xx<=0]`,
  `native_first_weth_repay_underfill`, and
  `native_first_usdc_repay_underfill`.
- Recent log tail still had some block-poll errors, stop-window skips, and OKX
  429/50011 responses, but the immediate blocker in this window was lack of a
  viable candidate rather than missing execution safety checks.
- Public balances were unchanged in the checked token set: executor/profit
  wallet held `0.071936939827299613 ETH` and zero WETH/USDC/USDT/DAI; the
  multi-leg contract held zero ETH/WETH/USDC/USDT/DAI.

### 2026-06-11 19:58 +08 - Multi-Leg Native-First Heartbeat: RPC Stable, Edge Still Below Cost

- Heartbeat check found `multileg_hot_live_submit` still alive in the same
  Native-first `NW`/`NU` fallback0.2 live-submit configuration. Recent log tail
  showed no block-poll errors, so the earlier RPC observation degradation was
  not present in this window.
- No positive candidate, final `eth_call`, private submit, included bundle, or
  missed bundle appeared in the checked window.
- Recent diagnostics had 725 hot JSONL rows, all rejected, split across `NW`
  397 and `NU` 328. Local prior reached about `+7.24 USDC`, but executable
  Native + OKX validation still stayed negative; the best executable net was
  about `-4.30 USDC`.
- OKX still produced some rate-limit/API errors in the log tail, but the main
  blocker in this window was economic: validated candidates remained below the
  gas/bribe/margin cost line.
- Public balances were unchanged in the checked token set: executor/profit
  wallet held `0.071936939827299613 ETH` and zero WETH/USDC/USDT/DAI; the
  multi-leg contract held zero ETH/WETH/USDC/USDT/DAI.

### 2026-06-11 20:25 +08 - Multi-Leg Native-First Heartbeat: Below-Margin Positive Net

- Heartbeat check found `multileg_hot_live_submit` still alive in the same
  Native-first `NW`/`NU` fallback0.2 live-submit configuration.
- No accepted positive candidate, final `eth_call`, private submit, included
  bundle, or missed bundle appeared in the checked window.
- Recent diagnostics had 680 hot JSONL rows, all rejected, split across `NW`
  375 and `NU` 305. Two `NU` candidates validated with positive executable net
  but were rejected by the configured `5 USDC` margin: best observed
  `NU_1.25x` had `net=3.8696 USDC` and reject reason
  `below_margin[net=3.87<=5.00]`; `NU_1x` had `net=1.6971 USDC`.
- Recent local prior reached about `+14.22 USDC`, but the final Native + OKX
  executable check remained below the configured margin threshold, so the hot
  loop correctly did not call `eth_call` or submit.
- Public balances were unchanged in the checked token set: executor/profit
  wallet held `0.071936939827299613 ETH` and zero WETH/USDC/USDT/DAI; the
  multi-leg contract held zero ETH/WETH/USDC/USDT/DAI.

### 2026-06-11 20:51 +08 - Multi-Leg Native-First Margin Lowered to 0.5 USDC

- Restarted only the `multileg_hot_live_submit` tmux watchdog after the latest
  Native-first heartbeat produced executable positive `NU` candidates that were
  rejected by the previous `5 USDC` margin.
- New live parameter: `MULTILEG_ANCHORED_MARGIN_USDC=0.5`. Other live
  parameters were kept the same: Native-first `NW`/`NU`, OKX-only, RFQ enabled,
  zero priority fee, `MULTILEG_BRIBE_SHARE=0.5`, quote max age `24000ms`,
  `pre_target_s=11`, `stop_before_s=1`, multipliers `1,1.25,1.5,1.75`,
  fallback `0.2 WETH`, and aggregator floor/slippage `0`.
- Verified the new log printed `anchored_margin_usdc=0.5` and continued
  Native-first target-block scanning. Existing callback router, Morpho Native
  UniV3, shadow, and fork/anvil sessions were not changed.

### 2026-06-11 18:51 +08 - Morpho Native UniV3 Deployed And Live Started

- Deployed `MorphoNativeUniV3WethUsdcArb` on mainnet at
  `0xffcCBa7649FbAe29C1E1AD3d4d0F3e6C2F75904d` using the callback owner wallet.
  Deploy tx: `0xbfc3cf64cad51b549dc14af12f517a7a58e59f76d7274e84b0301e7dd4d5d2f6`.
- The deploy script allowlisted the two configured Uni V3 WETH/USDC pools:
  `0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640` and
  `0xE0554a476A092703abdB3Ef35c80e0D76d32939F`.
- Added `.env` config:
  `MORPHO_NATIVE_UNIV3_WETH_USDC_CONTRACT_ADDRESS=0xffcCBa7649FbAe29C1E1AD3d4d0F3e6C2F75904d`
  and explicit `MORPHO_NATIVE_UNIV3_BRIBE_SHARE=0.60` so this line does not
  inherit the old `FLASHLOAN_BRIBE_SHARE=0.95` default.
- Allowlisted the observed Native V3 router
  `0xa540ec8C73322200d68E1B86c471A5C850854f22` on the new contract.
  Tx: `0xc55b86bb97043f64304b6cd58f753cf28d2acd953c864f857f8092bcadfab1ed`.
- A deployed-contract smoke with zero Uni slippage reached `eth_call` and
  reverted with `InsufficientUniOutput(actual=248477847, minimum=248477854)`,
  a `0.000007 USDC` local-vs-chain drift. The live run therefore uses
  `--uni-slippage-bps 1`; `minProfit` remains the hard gas/bribe/profit guard.
- Started `morpho_native_univ3_weth_usdc_live` under `caffeinate` without
  touching callback router or multi-leg sessions. Live parameters:
  `--submit`, `--simulate both`, `--pre-block-seconds 4`, priority fee `1 gwei`,
  `MORPHO_NATIVE_UNIV3_BRIBE_SHARE=0.60`, `MAX_FIRM_QUOTE_AGE_MS=30000`,
  `--screen-gas-units 450000`, `--tx-gas-limit 650000`,
  `--multipliers 1,0.9,0.8,0.6`, `--same-nonce-size-variants`,
  `--uni-slippage-bps 1`, `--min-sim-profit 0`, and `--min-live-profit 0`.
- Confirmed live startup log shows Flashbots relay fanout to Flashbots, Beaver,
  Titan, and bloXroute enabled. Initial observed cycles generated one base
  candidate and four exact variants per cycle, all net negative, so no eth_call,
  bundle simulation, private submit, inclusion, or miss fired in the checked
  sample.

### 2026-06-11 19:32 +08 - Morpho Native UniV3 Skips Flashbots Simulation

- Clarified the live execution path: the previous Morpho Native UniV3 monitor
  used one mainnet `eth_call` plus one Flashbots bundle simulation before
  private submit. It was not doing two `eth_call` rounds.
- Added `--skip-bundle-sim` to `morpho_native_univ3_weth_usdc_monitor.py`.
  When enabled, a successful mainnet `eth_call` marks the candidate as
  `simulation_ok=True`, records `flashbots_ok=skipped`, and proceeds to the
  existing private submit path if live profit gates pass. Same-nonce variant
  submission and relay/bloXroute fanout are unchanged.
- Restarted only `morpho_native_univ3_weth_usdc_live` under `caffeinate` with
  the same live parameters as before plus `--skip-bundle-sim`: pre-block `4s`,
  priority fee `1 gwei`, `MORPHO_NATIVE_UNIV3_BRIBE_SHARE=0.60`,
  `MAX_FIRM_QUOTE_AGE_MS=30000`, screen gas `450000`, tx gas limit `650000`,
  multipliers `1,0.9,0.8,0.6`, `--same-nonce-size-variants`, Uni slippage
  `1 bps`, `--min-sim-profit 0`, and `--min-live-profit 0`.
- The previous live session had reached 8 submits, all missed, with no included
  bundle. The new skip-sim session initialized both Uni V3 WETH/USDC pools and
  completed the first checked cycles normally; those cycles were net negative,
  so no eth_call or submit fired yet after the restart.
- Callback router and multi-leg sessions were left running and were not
  restarted or edited by this change.

### 2026-06-11 23:25 +08 - Multi-Leg Native-First Live Window Hit RPC / DNS Degradation

- `multileg_hot_live_submit` remained alive in Native-first `NW`/`NU` mode with
  the 20:51 parameters (`MULTILEG_ANCHORED_MARGIN_USDC=0.5`, OKX-only,
  RFQ enabled, zero priority fee, `MULTILEG_BRIBE_SHARE=0.5`, fallback
  `0.2 WETH`, multipliers `1,1.25,1.5,1.75`).
- Recent 25-minute diagnostics had 619 JSONL rows: 331 `NW`, 288 `NU`, zero
  viable/positive candidates, zero `eth_call`, zero private submit, and zero
  included/missed results. Balances for the executor/profit wallet and deployed
  multi-leg contract were unchanged.
- The same window showed material infrastructure degradation: 33 block-poll RPC
  errors, Native orderbook prior errors (`TimeoutError` /
  `ClientConnectorDNSError`), 21 OKX 429/50011 tail hits, and 91 detector
  timeouts. This window should not be interpreted as a clean market-only
  negative sample.
- For rows that completed normally, rejects remained dominated by
  `unprofitable[net≈-22.xx<=0]`, with some zero-output repayment underfills
  from failed/timeout quote legs.

### 2026-06-12 02:45 +08 - Multi-Leg Native-First NU Positives Refused by Final eth_call

- `multileg_hot_live_submit` remained alive in Native-first `NW`/`NU` mode with
  the 20:51 parameters: margin `0.5 USDC`, OKX-only, RFQ enabled, zero priority
  fee, `MULTILEG_BRIBE_SHARE=0.5`, fallback `0.2 WETH`, multipliers
  `1,1.25,1.5,1.75`, and final mainnet `eth_call` as the hard submit gate.
- Recent 25-minute diagnostics showed the first sustained executable-positive
  detector window for this line: 692 JSONL rows, 371 `NW`, 321 `NU`, with
  37 positive/viable `NU_1x` candidates. Best detector nets included
  `+124.1697 USDC`, `+114.5486 USDC`, and several around `+78.7 USDC`.
- None of those positives became a private bundle. Every attempted
  `multileg_private_submit` was refused by the final mainnet `eth_call` before
  relay submission. The revert decoded to
  `StepCallFailed(index=1, ret=0x34373fbc...)`, which points to the second
  route step in `NU` (`OKX/DexAggregator WETH -> USDC`) reverting inside the
  deployed `MultiLegMorphoNativeArb` execution path.
- No bundle was submitted, included, or missed. Public balances for the
  executor/profit wallet and deployed multi-leg contract were unchanged.
- The durable conclusion is that the detector can now find apparent positive
  `NU` opportunities, but the OKX executable calldata/allowance/state path is
  not yet passing final on-chain execution. Treat these as rejected pre-submit
  positives, not realized opportunities.

### 2026-06-12 03:10 +08 - Multi-Leg NU Positive Window Reproduced, Still No Relay Submit

- The next 25-minute heartbeat window reproduced the same pattern at larger
  sample size: 250 JSONL rows, 125 `NW`, 125 `NU`, with 124 positive/viable
  `NU` rows and 124 generated submit summaries.
- Every submit summary had `status=refused`, `reason=eth_call_failed`, and
  `eth_call.ok=false`. The final `eth_call` revert remained
  `StepCallFailed(index=1, ret=0x34373fbc...)`, so no transaction was sent to
  relays/builders and there were no included/missed results.
- Best detector net in the window was about `+124.9232 USDC`; many later
  positives were around `+79 USDC`. Public balances for the executor/profit
  wallet and deployed multi-leg contract remained unchanged.
- This confirms the blocker is no longer opportunity detection for `NU_1x`;
  the current blocker is making the OKX/DexAggregator `WETH -> USDC` route step
  executable through the deployed `MultiLegMorphoNativeArb` contract.

### 2026-06-12 11:16 +08 - Morpho Native UniV3 Missed-Bundle Diagnosis

- Reviewed all Morpho Native UniV3 WETH/USDC live submit records from
  `reports/morpho_native_univ3_weth_usdc_live_pre4_bribe60*.csv` and matching
  logs. The strategy had 285 submitted rows across 82 target blocks: 8 rows
  from the pre-skip-simulation run and 277 rows from the skip-simulation run.
  All submitted rows were `borrow_usdc_buy_native_sell_uni`, all were marked
  `missed`, and no `included` result was observed.
- Relay submission itself was not the main failure: the logs show successful
  bundle-hash responses from bloXroute, Flashbots, Beaver, and Titan. Titan had
  some read timeouts, but bloXroute/Flashbots/Beaver continued accepting
  submissions.
- The main timing finding is that 75 of 82 target-block submit groups were
  logged after the target block timestamp. Median target lead was about
  `-0.96s`; only 7 target groups were submitted before the target timestamp.
  With `--pre-block-seconds 4`, the cycle often spends the available window on
  Native orderbook refresh, Uni light refresh, firm quotes, sequential
  `eth_call`/`estimate_gas` for size variants, signing, and relay fanout before
  the bundle reaches builders.
- Economic quality is also thin for many attempts: target-best net buckets were
  12 below `0.1 USDC`, 17 in `0.1-0.5`, 11 in `0.5-1`, 25 in `1-3`, 8 in
  `3-6`, and 9 above `6`. Low-bribe attempts are unlikely to be attractive even
  when they arrive on time.
- Durable conclusion: the current Morpho Native UniV3 line is submitting to
  relays, but zero inclusion is best explained by late arrival relative to the
  target block plus weak builder economics on many candidates. The next code
  changes should focus on earlier block timing, parallelizing/short-circuiting
  variant `eth_call`, and filtering or repricing low-net/low-bribe submits.

### 2026-06-12 11:35 +08 - Morpho Native UniV3 Adds Periodic Full Pool Refresh

- Added a Morpho Native UniV3 monitor background full-refresh path. Startup
  still performs `uni.initialize()`, each hot cycle still performs
  `uni.refresh_light_state()` for slot0/current tick/active liquidity, and a
  background task now calls `uni.refresh_full_state(reason="morpho-univ3-periodic")`
  every `--full-refresh-seconds`.
- Added CLI parameter `--full-refresh-seconds` with default `120.0`. The
  background full refresh updates initialized ticks and liquidityNet without
  blocking the per-block hot path unless a refresh is already running.
- `python -m py_compile morpho_native_univ3_weth_usdc_monitor.py` passed.
- Restarted only `morpho_native_univ3_weth_usdc_live` under `caffeinate` with
  the previous live parameters plus `--full-refresh-seconds 120`. The new log
  label/CSV path include `fullrefresh120`; startup printed `full refresh s :
  120.0`, initialized the two WETH/USDC pools, and entered live cycles.
- Verified the first periodic refresh in the live log: at 11:38:33 +08 it
  started `reason=morpho-univ3-periodic`, completed in about `3200ms`, and
  cycles continued afterward.
- Callback router, multi-leg, and other live sessions were left running and
  were not edited or restarted by this change.

### 2026-06-12 11:36 +08 - Multi-Leg Native-First Also Adds 120s Full Pool Refresh; Live Restarted

- Added the same pool-state refresh discipline to the multi-leg Native-first
  local prior: startup still calls `uni.initialize()`, each hot window still
  uses `uni.refresh_light_state()` for slot0/current tick/active liquidity, and
  `NativeFirstSizer.refresh()` now runs
  `uni.refresh_full_state(reason="multileg-native-first-periodic")` every
  `MULTILEG_NATIVE_FIRST_FULL_REFRESH_SECONDS` seconds, default `120`.
- `python3 -m py_compile scripts/multileg_block_timed_hot_loop.py
  morpho_native_univ3_weth_usdc_monitor.py` passed.
- Restarted `multileg_hot_live_submit` under `caffeinate` with the previous
  Native-first `NW`/`NU` live-submit parameters plus
  `MULTILEG_NATIVE_FIRST_FULL_REFRESH_SECONDS=120`. The new log label includes
  `fullrefresh120`, and startup printed
  `native_first_full_refresh_s=120.00`.
- Restarted `morpho_native_univ3_weth_usdc_live` under `caffeinate` with the
  previous live parameters plus explicit `--full-refresh-seconds 120`; startup
  printed `full refresh s  : 120.0`.
- `callback_router_live_pre55`, `multileg_live_shadow`, and
  `multileg_fork_anvil` were left running and were not restarted.

### 2026-06-12 12:09 +08 - Last 10h Live Summary Snapshot

- Summarized local evidence from reports/diagnostics/logs over
  `2026-06-12 02:09 -> 12:09 +08`. Active sessions remained
  `callback_router_live_pre55`, `multileg_hot_live_submit`,
  `morpho_native_univ3_weth_usdc_live`, plus `multileg_live_shadow` and
  `multileg_fork_anvil`.
- Callback router: 6 recent CSV files / 7,295 rows. CSV rows show 63 submitted
  same-nonce size-variant rows, 157 `eth_call_ok`, and 3 rows marked
  `included` across tx hashes
  `0x5d3c76b6d8e75bf86740a3fb1efcf22d7422adf8c79ef8344df2b7152c84d6e4`,
  `0x4b3815a0f84ac7cb077a67dc75978cffbeedb89cd4093c131e11874ac7e1a12e`,
  and `0xee38fa06ecb8034ed9530c2dce87afad07e6b7e7a48e7316ae59436c0761c6e2`.
  Because same-target variants can overcount in CSV, receipt-level
  reconciliation remains the source of truth.
- Morpho Native UniV3 WETH/USDC: 2 recent live CSVs / 312 rows, all
  `borrow_usdc_buy_native_sell_uni`. 281 rows passed `eth_call` and were
  submitted, but all 281 were marked `missed`; no inclusion. Submitted net
  ranged from about `0.00035` to `8.15226 USDC`, average about `1.86 USDC`.
- Multi-leg Native-first: 17,382 hot JSONL rows and 17,786 summaries. The
  detector found 405 positive `NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC`
  summaries, max best net about `150.5997 USDC`, but all 405 private-submit
  attempts were refused before relay submission by final mainnet `eth_call`
  failure. Logs show the same `StepCallFailed(index=1, ret=0x34373fbc...)`
  pattern on the OKX/DexAggregator `WETH -> USDC` step. No multi-leg bundle was
  sent to relays.
- Public balance check at block `25298910`: owner wallet had about
  `0.041926414 ETH`; executor/profit wallet had about `0.071936940 ETH`; the
  multi-leg and Morpho-UniV3 contracts held zero ETH/WETH/USDC/USDT/DAI.

### 2026-06-12 13:00 +08 - Multi-Leg Positive/Net Accounting and OKX Revert Decoded

- Clarified the multi-leg "positive summary" accounting: it is a detector-level
  positive when `best_net_profit_usdc > 0` with a viable best candidate. The
  field is already after detector-estimated gas and direct builder bribe share;
  it is not proof of final mainnet `eth_call`, relay submission, or inclusion.
- Rechecked the max detector-net sample
  `diagnostics/multileg_hot_block_20260612_040537_NU_1x_summary.json`:
  `gross_edge_usdc=323.6994`, `gas_cost_usdc=22.5`, `priority_fee_usdc=0`,
  `bribe_usdc=150.5997`, `margin_usdc=0.5`, and
  `net_profit_usdc=150.5997`. Margin is a gate, not subtracted from the
  reported detector net.
- The matching submit summary
  `diagnostics/multileg_hot_block_submit_20260612_040537_NU_1x_summary.json`
  refused before relay submission with final `eth_call.ok=false`. The outer
  revert is `StepCallFailed(index=1, ...)`, and the inner OKX/DexAggregator
  revert decodes to `Error("Min return not reached")`, indicating the final
  OKX `WETH -> USDC` route did not meet its embedded minimum output in the
  simulated mainnet state.

### 2026-06-12 13:10 +08 - Multi-Leg Main OKX Failure Mode Identified as EulerSwap

- Re-decoded all available `multileg_hot_block_submit_*_summary.json` final
  `eth_call` failures instead of relying on the max-net sample only. Current
  local count: `404` failures have inner selector `0x34373fbc`, while `2`
  decode to `Error("Min return not reached")`.
- External selector lookups agree that `0x34373fbc` is
  `E_AccountLiquidity()`. The corresponding detector JSONL files show the OKX
  route protocols as `EulerSwap V1` at `100%` on the `NU` final
  `WETH -> USDC` step. Example:
  `diagnostics/multileg_hot_block_20260612_023836_NU_1x.jsonl`.
- Durable conclusion: the main current multi-leg blocker is not generic
  approval/taker failure. Most positive NU candidates route OKX through
  EulerSwap, which reverts from an account-liquidity check when executed by the
  arbitrage contract in this atomic context. Euler/EulerSwap should be added to
  the OKX route denylist, then live/fork tests should measure how many positive
  candidates remain without that venue. The max-net Fluid/Uniswap V3 outlier is
  a separate min-return/staleness case.

### 2026-06-12 14:05 +08 - Morpho Native UniV3 Pre-Block Raised to 6s

- Restarted only `morpho_native_univ3_weth_usdc_live`; callback router,
  multi-leg, and fork sessions were left running.
- Motivation: prior missed-bundle diagnosis found most submitted target groups
  arrived after the target block timestamp, with median submit lead about
  `-0.96s`.
- Changed live parameter from `--pre-block-seconds 4` to
  `--pre-block-seconds 6`; all other observed Morpho UniV3 parameters were
  preserved: `bribe_share=0.60`, priority fee `1 gwei`, screen gas `450000`,
  tx gas limit `650000`, multipliers `1,0.9,0.8,0.6`, same-nonce variants,
  `--skip-bundle-sim`, Uni slippage `1 bps`, and full pool refresh `120s`.
- New live CSV/log label:
  `morpho_native_univ3_weth_usdc_live_pre6_bribe60_skipsim_variants_1_09_08_06_fullrefresh120_20260612_140509`.
- Startup was verified under `caffeinate`; the first cycle completed with
  negative exact candidates and no submit.

### 2026-06-12 14:54 +08 - Morpho Native UniV3 Pre6 Timing Check

- Checked the first roughly 48 minutes of the `pre6` run. Process remained
  alive under `caffeinate`.
- Latest stats around 14:52 +08: `cycles=240`, `base=240`, `exact=960`,
  `ethOk=12`, `ethErr=0`, `submit=12`, `included=0`, `missed=12`.
- CSV rows for submitted candidates covered 4 target blocks. All 12 submitted
  rows were sent before the target block timestamp: lead time range `2.0s` to
  `3.0s`, median `3.0s`; no submitted row was late.
- Relay fanout worked for the checked submits: bloXroute accepted in about
  `21-81ms`, Titan in about `124-343ms`, Beaver in about `527-637ms`, and
  Flashbots in about `875-957ms`.
- Durable conclusion: raising pre-block from 4s to 6s materially improved the
  "too late for target block" issue. The remaining misses are more likely due
  to builder selection, competition, or effective bribe/transaction quality
  rather than raw submit timing.

### 2026-06-12 14:38 +08 - Multi-Leg NU-Only Live Restart with OKX EulerSwap Denylist

- Implemented an OKX route executability denylist for multi-leg aggregator
  routes. `feeds/okx_client.py` now fetches and caches OKX
  `/api/v6/dex/aggregator/get-liquidity`, matches denied venue names by
  normalized substring (`euler` by default), and appends all matched dexIds to
  `excludeDexIds` for both `/quote` and `/swap`. Local discovery on Ethereum
  matched `EulerSwap V2,EulerSwap V1` as ids `6623,6621`.
- Added a detector-side second guard:
  `aggregator_route_contains_denied_dex:*` rejects any aggregator route whose
  returned protocols still contain denied names, without rejecting unrelated
  venues such as `Fluid` unless they produce their own evidence-backed
  execution-context failures.
- Added final `eth_call` revert classification in
  `scripts/multileg_private_submit_once.py`: `E_AccountLiquidity()` is recorded
  as `execution_context_revert`, `Min return not reached` as
  `economic_min_return_revert`, and any new selector falls into
  `unknown_revert` with the raw selector preserved.
- Added `MULTILEG_NATIVE_FIRST_DIRECTIONS`, defaulting live Native-first mode
  to `NU` only. This stops the WETH-borrow `NW` side for the current live
  experiment while preserving the code path for future reactivation.
- Verification:
  `python3 -m py_compile feeds/okx_client.py
  optimizer/multileg_morpho_native_detector.py
  scripts/multileg_private_submit_once.py
  scripts/multileg_block_timed_hot_loop.py` passed, and
  `/Users/wangjiashu/quant_env/bin/python -m unittest tests.test_okx_client
  tests.test_multileg_private_submit_once
  tests.test_multileg_morpho_native_detector` passed (`26` tests).
- Detector-only NU smoke with the new OKX exclude produced a post-exclude OKX
  route using `Uniswap V4 - Angstrom Hook` and no denied-dex hits. The smoke
  was rejected by USDC repayment underfill, which is expected economics rather
  than the prior Euler execution-context failure.
- Restarted only `multileg_hot_live_submit` under `caffeinate` with label
  `multileg_hot_live_submit_native_first_nu_eulerdeny_fallback02_margin05_0floor_fullrefresh120`.
  Preserved `OKX_DISABLE_RFQ=false`, `MULTILEG_BRIBE_SHARE=0.5`,
  `MULTILEG_ANCHORED_MARGIN_USDC=0.5`, zero priority fee,
  `quote_max_age_ms=24000`, pre-target `11s`, stop-before-target `1s`,
  multipliers `1,1.25,1.5,1.75`, fallback `0.2 WETH`, and full refresh
  `120s`. Added `MULTILEG_NATIVE_FIRST_DIRECTIONS=NU`,
  `OKX_AUTO_EXCLUDE_DENIED_DEX_IDS=1`, `OKX_DENY_DEX_NAME_PATTERNS=euler`, and
  `MULTILEG_DENIED_AGG_DEX_PATTERNS=euler`.
- Startup was verified: log prints `native_first_directions=NU`, first observed
  live round produced four candidates (`NU_1x,NU_1.25x,NU_1.5x,NU_1.75x`) and
  sampled JSONL files showed non-Euler OKX protocols (`Unknown Uniswap V3
  Fork`, `DODO V2`, `Uniswap V4 - Angstrom Hook`) with no submit.

### 2026-06-12 15:49 +08 - Multi-Leg Post-Euler-Deny Live Data

- Rechecked `multileg_hot_live_submit` after the 14:38 +08 restart that enabled
  OKX EulerSwap auto-deny and NU-only Native-first scanning. Current live log:
  `logs/multileg_hot_live_submit_native_first_nu_eulerdeny_fallback02_margin05_0floor_fullrefresh120_20260612_143813.log`.
- Post-change diagnostics from 14:38 through about 15:49 contained `1419`
  NU rows across `1419` JSONL files. All rows used shape
  `NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC`; no `NW` rows appeared.
- Euler denylist worked as intended: `0/1419` rows contained Euler protocol text
  and `0/1419` rows hit the denied-dex route prefilter. Observed OKX protocols
  shifted to AMM-style venues such as Uniswap V3, Uniswap V4 / Angstrom, DODO
  V2, Ekubo, Curve, PancakeSwap, and a small number of Fluid routes.
- Economic result after removing EulerSwap: `0` positive candidates,
  `0` candidates above the `0.5 USDC` margin, `0` submit summaries, and no
  final `eth_call` / private submit. Detector net distribution was tightly
  negative: min about `-22.50 USDC`, median about `-22.44 USDC`, mean about
  `-22.42 USDC`, max about `-21.47 USDC`.
- Interpretation: the code change successfully removed the prior
  `E_AccountLiquidity()` execution-context failure source, but it also removed
  the apparent NU positive edge. The prior `~79 USDC` median positive cluster
  was very likely EulerSwap-created and not directly executable by the current
  taker contract.

### 2026-06-12 17:24 +08 - Multi-Leg EulerSwap EVC Adapter Pre-Scoping

- Performed a zero-contract-change fork/trace validation to decide whether an
  EulerSwap/EVC adapter project is worth opening. The active
  `multileg_hot_live_submit` process was left untouched.
- Targeted the representative 100% EulerSwap NU positive candidate
  `diagnostics/multileg_hot_block_20260612_032600_NU_1.25x.jsonl`, not the
  separate 25 WETH Fluid/Uniswap V3 outlier. This candidate used
  `420.585838 USDC -> Native -> 0.250025579 WETH -> OKX/EulerSwap V1 ->`
  `645.962457 USDC`, with detector net `101.4383 USDC`.
- Decoded the OKX selector `0xf2c42696` as
  `dagSwapByOrderId(uint256,(uint256,address,uint256,uint256,uint256),(address[],address[],uint256[],bytes[],uint256)[])`.
  The OKX leg routed through target `0x0A2F161922D0D156e0caA6A25EFf59A6276c3e3d`
  into EulerSwap pool `0xC88b618C2c670c2e2a42e06B466B6F0e82A6E8A8`, backed by
  USDC vault `0x797DD80692c3b2dAdabCe8e30C07fDE5307D48a9` and WETH vault
  `0xD8b27CF359b7D15710a5BE299AF6e7Bf904984C2`.
- On historical block `25296297`, `computeQuote(WETH,USDC,0.250025579,true)`
  returned `645.962458 USDC`, and `getLimits` allowed the quoted size. However,
  both the OKX leg trace with local WETH balance/allowance overrides and a
  direct EulerSwap V1 periphery `swapExactIn` trace reverted with
  `0x34373fbc` / `E_AccountLiquidity()`.
- Direct EulerSwap periphery size sweep at the same block showed the same
  `E_AccountLiquidity()` revert even for `0.001 WETH`, while `computeQuote`
  still returned very high outputs. This indicates the quote/limit layer was
  advertising output that the Euler account health check would not allow to
  settle.
- Conclusion: this is not primarily an OKX calldata formatting issue or our
  taker contract lacking an EVC wrapper. The failing account is the EulerSwap
  LP/Euler account health check after borrowing USDC against WETH collateral.
  A new EVC adapter contract should **not** be started from this evidence
  alone; keep EulerSwap denied unless a fresh sample can pass direct
  EulerSwap-periphery fork execution.

### 2026-06-12 16:05 +08 - Multi-Leg Non-Euler NU Outlier Review

- Reviewed the non-Euler NU outlier
  `diagnostics/multileg_hot_block_submit_20260612_040537_NU_1x_summary.json`
  with `net_profit_usdc=150.5997` and final `eth_call` revert
  `Error("Min return not reached")`.
- Candidate details: borrowed/spent `42032.957245 USDC`, Native firm quote
  produced `24.999330722173802 WETH`, and OKX quoted the final
  `WETH -> USDC` leg at `42356.656689 USDC`. OKX route protocols were
  `Fluid` (`51.99%`) and `Uniswap V3` (`48.01%`), with no Euler text.
- The apparent gross edge was `323.699444 USDC`; after estimated gas
  `22.5 USDC` and planned bribe `150.5997 USDC`, detector net was
  `150.599744 USDC`. The break-even output including the configured
  `0.5 USDC` margin was about `42206.556945 USDC`, leaving roughly
  `150.099744 USDC` or `35.44 bps` of theoretical economic room.
- Important interpretation: this revert does **not** prove that the full
  `150 USDC` edge was consumed by market movement. At the time this candidate
  was built, OKX calldata used `MULTILEG_AGG_SLIPPAGE_BPS=0` and
  `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`, so the embedded OKX minimum return was
  the exact quoted output (`42356.656689 USDC`). Any output even slightly below
  the quote would revert before the contract's looser balance/profit gate could
  decide whether the trade was still profitable.

### 2026-06-12 15:57 +08 - Multi-Leg Euler Flow Share for 404 Failures

- Computed per-candidate Euler route share for the `404` historical
  `E_AccountLiquidity()` failures by joining each
  `multileg_hot_block_submit_*_summary.json` back to its detector JSONL and
  reading the OKX `DexAggregator` leg's `extra.protocols` list.
- Wrote row-level output to
  `diagnostics/multileg_euler_accountliquidity_flow_share_20260612.csv`.
  The primary metric is `euler_input_weth_flow_percent`: the share of the
  OKX input WETH flow whose first swap segment used a dex name containing
  `Euler`.
- Result: `393/404` failures had `100%` WETH input routed through
  `EulerSwap V1`; `1/404` was in `50-75%`; `10/404` were below `50%`.
  Min `2.87%`, median `100%`, mean about `98.02%`, max `100%`.
- The five highest detector-net failures were not all 100% Euler: their Euler
  shares were `8.01%`, `2.87%`, `30.0%`, `69.0%`, and `9.52%`, with detector
  nets from about `123.36` to `127.07 USDC`. This means the main failure mode is
  overwhelmingly Euler-dominated, but some high-net outliers only require a
  small Euler share to trigger the same execution-context revert.

### 2026-06-12 14:55 +08 - Multi-Leg Euler Revert Profit Distribution

- Recomputed the `404` historical multi-leg final `eth_call` failures with
  inner selector `0x34373fbc` / `E_AccountLiquidity()` and joined each submit
  summary back to its detector JSONL.
- Detector net distribution for those rejected positives:
  min `58.6851 USDC`, median `78.7983 USDC`, mean `79.9372 USDC`, p90
  `79.2008 USDC`, p95 `79.3592 USDC`, p99 `123.0934 USDC`, max
  `127.0726 USDC`. Bucket counts: `2` in `50-75`, `387` in `75-100`, `13` in
  `100-125`, and `2` in `125-150`.
- Route composition: `393/404` were `EulerSwap V1` at effectively `100%`.
  The remaining `11` were mixed routes with partial Euler exposure; those had
  higher dispersion and median about `100.6432 USDC`.
- Interpretation: the Euler/EVC path was not a tiny tail; it produced a
  sustained cluster around `~79 USDC` detector net after estimated gas and
  bribe. Any EVC-support contract work should be evaluated against additional
  per-transaction gas/complexity and the fact that these are detector nets, not
  proven final executable profits.

### 2026-06-12 14:43 +08 - Callback Router Noon Submit/Miss Review

- Reviewed the active callback router live run
  `router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1`
  from 2026-06-12 12:00 +08 through 14:43 +08.
- Local CSV/log evidence showed `18` submit rows across `5` target blocks and
  no receipt-confirmed inclusions. Direct receipt checks for all `18` submitted
  tx hashes returned `TransactionNotFound`.
- Missed target-block replay/trace evidence was mixed but not a relay/DNS send
  failure: bundles were submitted to bloXroute, Titan, Beaver, and Flashbots;
  target-block traces for the latest high-profit groups showed no direct
  coinbase bribe call match, consistent with target-block execution state
  diverging from the pre-submit eth_call / Native firm-quote state.
- Flashbots bundle stats and conflicting bundle calls still returned `403`
  access errors; bloXroute trace was rate-limited after the daily introductory
  allowance, so those endpoints did not provide full builder-side cause data.

### 2026-06-13 11:05 +08 - Callback Router Overnight Missed-Submit Review

- Reviewed the active callback router run
  `router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1`
  from 2026-06-12 19:00 +08 through 2026-06-13 11:05 +08.
- Local CSV showed `85` submitted same-nonce size-variant tx rows across `24`
  target blocks, `0` included rows, and `0` stale rows. Direct receipt checks
  for all `85` tx hashes returned no receipt.
- Classification by target block: `2` target groups were submitted after the
  target time, `5` replayed through the bribe path at target block but were not
  selected, `1` was a NativeCallFailed-style early revert proxy, `15` were
  target-block mid-revert/no-bribe traces, and `1` was high-gas/no-bribe
  unclear. Relay submission itself was not the primary failure mode: most
  groups had relay acknowledgements before target, with only one group having
  some slow relay acknowledgements after target.
- Operational diagnostics remained limited by Flashbots `403` bundle
  stats/conflicting-bundle access and bloXroute trace daily-tier rate limits.
## 2026-06-13 11:20 SGT - Missed submit analysis since 2026-06-12 19:00

- Scope: inspected live processes, current logs, CSV reports, and diagnostics from 2026-06-12 19:00 SGT onward.
- Morpho Native UniV3 WETH/USDC live (`pre_block_seconds=6`, skip bundle sim, same-nonce size variants): 165 report rows in scope, 135 submitted rows all `missed`, 30 `not_submitted`; no included transactions. The 30 non-submitted rows failed final eth_call with selector `0xafb61d60`, decoded as `InsufficientUniOutput(uint256,uint256)`. RPC block timestamp comparison shows pre-6s improved timing but still had 32 late rows across 8 target groups.
- Callback router live (`pre_block_seconds=5.5`): 85 submitted rows across 24 target blocks in scope, 0 included, 0 stale. Existing router missed traces show target-1 matched for all 85 submitted rows, target matched for only 4 rows, and target+1 matched for none, so most missed submissions were executable one block earlier but no longer matched in the actual target block.
- Multi-leg hot live: no post-19:00 private submit summary files were found, so there were no missed private submits to analyze in that window.
- Conclusion: since last night 19:00, missed behavior is mainly quote/state decay by target block for callback router and a mix of Uni output protection failures plus some remaining late targeting for Morpho. No evidence of realized profit or included tx in this window.

## 2026-06-14 09:10 SGT - 2026-06-13 realized-profit check

- Scope: checked local CSV/log records and chain receipts for 2026-06-13 00:00:00 through 2026-06-13 23:59:59 SGT.
- Callback router CSVs in that window recorded 21 unique submitted tx hashes, all with `included=false`.
- Morpho Native UniV3 WETH/USDC CSV recorded 64 unique submitted tx hashes, all with `submit_status=missed`; 4 additional rows were `not_submitted`.
- Direct RPC receipt lookup for all 85 unique submitted tx hashes returned 0 receipts and 85 missing transactions, confirming no submitted tx landed on-chain during 2026-06-13.
- Historical included ledger check shows the latest recorded included tx was on 2026-06-12 01:20:23 SGT, not on 2026-06-13.
- Conclusion: no evidence of realized profit on 2026-06-13. The day had submitted private transactions, but none were included.

## 2026-06-14 09:35 SGT - Morpho UniV3 included tx correction

- Follow-up after Etherscan contract-balance observation: the Morpho Native UniV3 WETH/USDC contract did receive a successful included transaction just after the prior 2026-06-13 natural-day window.
- Tx: `0x1b444dbde4b15d535f068f03de7cb75790edd49d9b2bfe194c5dab03a96de1cf`, block `25309639`, timestamp `2026-06-14 00:05:47 SGT`, status `1`, gas used `422015`.
- CSV row: `submit_status=included`, direction `borrow_usdc_buy_native_sell_uni`, multiplier `1.0`, route split `USDC 0.05%:9.98308215->16730.88407800 | USDC 0.01%:0.77000000->1290.41227600`.
- Contract event decoded: `flashToken=USDC`, `flashAmount=18013.615967 USDC`, `uniLegCount=2`, token profit `7.679850 USDC`, `coinbaseBribeWei=0.002386789263256107 ETH`.
- Receipt costs: gas cost `0.00049095725089884 ETH`; total ETH outlay for bribe plus gas was about `0.002877746514154947 ETH`. Using contemporaneous WETH/USDC around `1670-1680`, realized net is roughly `2.85-2.87 USDC`.
- Correction: the earlier 2026-06-13 check was correct for the strict 2026-06-13 SGT calendar day, but missed the overnight included tx at 2026-06-14 00:05:47 SGT. The Morpho UniV3 line has now produced a receipt-confirmed profitable inclusion.

## 2026-06-16 10:35 SGT - Data-scope guidance added

- Reviewed Morpho Native UniV3 live data footprint after repeated live runs.
- Current Morpho UniV3 durable CSV is still small relative to logs: the main live CSV had about `809` rows and `478 KB`, with `694` submit-like rows (`690` missed, `4` included) and `115` not-submitted rows at the time of review. The main verbose live log was about `29 MB`, and the monitor mirror log about `8.9 MB`.
- Added data-scope guidance to `docs/RUNBOOK_LIVE.md` and Morpho UniV3 strategy docs: routine live answers should start from the current process `--csv-path`, filter submit rows, and only open verbose logs/diagnostics when debugging timing, reverts, traces, or missed causes.
- No data files were deleted in this step.

## 2026-06-14 17:18 SGT - Multi-Leg Non-Euler Positive Fork Replay Gate

- Tested the Claude-proposed gate for multi-leg aggregator work: identify
  non-Euler positive samples and fork replay them at their own target blocks
  before investing in more OKX API throughput or new venue adapters.
- Local evidence did not support the stated `39` fully executable non-Euler
  positives. Across `128,624` `multileg_hot_block_*.jsonl` files, there were
  `19,512` non-Euler rows with `net_profit_usdc > 0`, but `19,509` were
  already detector-rejected AR rows with
  `reverse_native_repay_underfill[...]`. Only `3` rows were both
  `rejected=false` and `executable=true`.
- Strict per-target-block fork replay results:
  - `NU` candidate
    `diagnostics/multileg_hot_block_20260612_040537_NU_1x.jsonl:0`,
    target block `25296493`, detector net `150.5997 USDC`: failed
    `StepCallFailed(index=1)` in the OKX/DexAggregator step with
    `SafeERC20: low-level call failed`.
  - `AR` candidate
    `diagnostics/multileg_hot_block_20260611_153427_AR.jsonl:0`,
    target block `25292752`, detector net `11.3942 USDC`: failed
    `StepCallFailed(index=0)` in the OKX/DexAggregator step with
    `Min return not reached`.
  - `AR` candidate
    `diagnostics/multileg_hot_block_20260611_153427_AR.jsonl:1`,
    target block `25292752`, detector net `18.7418 USDC`: failed
    `StepCallFailed(index=0)` in the OKX/DexAggregator step with
    `Min return not reached`.
- Replay summaries:
  `diagnostics/multileg_fork_replay_20260612_040537_NU_1x_target25296493_strict_summary.json`,
  `diagnostics/multileg_fork_replay_20260611_153427_AR_idx0_target25292752_strict_summary.json`,
  and
  `diagnostics/multileg_fork_replay_20260611_153427_AR_idx1_target25292752_strict_summary.json`.
- Conclusion: `3/3` fully executable non-Euler apparent positives failed at
  the saved OKX/DexAggregator calldata step before BalanceCheck. This supports
  the current thesis that, after excluding Euler/EulerSwap, the multi-leg OKX
  line does not yet show a proven executable edge. More OKX request capacity
  should not be prioritized until a non-Euler sample survives strict fork
  replay.

## 2026-06-14 21:36 SGT - Multi-Leg Fixed USDC Grid Status

- Checked the active `multileg_hot_live_submit` fixed-grid NU log
  `logs/multileg_hot_live_submit_native_first_nu_fixedgrid_30k_50k_100k_150k_200k_250k_300k_slip50_prio1_stop05_20260614_175331.log`.
- Since the 17:53 restart, the loop scanned `6,751` completed candidates across
  `1,102` target blocks. All completed scan lines were `status=none`; no
  positive detector result, final `eth_call`, private submit summary, included
  result, or missed private-submit result was observed in this check.
- Grid coverage was strong for the lower sizes and weaker for late sizes:
  `30k` ran `1,102` times, `50k` `1,101`, `100k` `1,096`, `150k` `1,089`,
  `200k` `1,036`, `250k` `847`, and `300k` `480`. Timeouts mainly hit the
  larger end of the grid (`300k`: `358`, `250k`: `186`, `200k`: `53`).
- Recent diagnostic JSONL rows showed no positive rows; sampled rejected rows
  were all `native_first_usdc_repay_underfill[...]` with negative detector net.
  The best sampled row was still about `-199.3922 USDC` at the `30k` size.
- Current interpretation: bypassing the local UniV3 prior and scanning larger
  fixed USDC sizes did not reveal a missed executable NU edge in this interval;
  the `USDC -> Native -> WETH -> OKX -> USDC` market edge remained negative
  after Euler-denied OKX routing and 50 bps OKX slippage.
- Follow-up comparison against prior native-first NU diagnostics: historical
  prior-sized NU rows from 2026-06-12 contained `405` positive/non-rejected
  detector rows with max detector net `150.5997 USDC`, but that population is
  not directly comparable because the durable post-analysis showed the apparent
  positives were dominated by unexecutable OKX/Euler or stale OKX calldata
  cases. After Euler denial, the prior-sized live logs also showed only
  `status=none`. The fixed-grid run is still meaningfully worse economically:
  `0/6,950` JSONL rows were positive, with best sampled net about
  `-165.9516 USDC` and median about `-909.3320 USDC`.

## 2026-06-14 22:00 SGT - Multi-Leg Hot Loop Switched Back to Local Prior Sizing

- User clarified that "continue running" meant the earlier Native-first local
  prior flow, not the fixed-USDC-grid experiment.
- Stopped the fixed-grid `multileg_hot_live_submit` watchdog and restarted the
  same tmux session as prior-based `NU` only. The new log is
  `logs/multileg_hot_live_submit_native_first_nu_priorbest_eulerdeny_fallback02_margin05_slip50_prio1_m6_stop05_fullrefresh120_20260614_220030.log`.
- Preserved the latest safety/execution parameters: OKX-only RFQ-enabled legs,
  Euler denylist, `MULTILEG_AGG_SLIPPAGE_BPS=50`,
  `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`, priority fee `1 gwei`, bribe share `0.5`,
  margin `0.5 USDC`, quote max age `24000ms`, pre-target `12s`,
  stop-before-target `0.5s`, full Uni V3 prior refresh every `120s`, and live
  gates enabled.
- Removed `MULTILEG_NATIVE_FIRST_FIXED_USDC_GRID` from the live environment and
  restored local Native+UniV3 prior best-size sizing with multipliers
  `1,1.25,1.5,1.75,2,2.25` and fallback WETH `0.2`.
- Startup confirmation: log printed `native_first_sizer_ready pair=WETH/USDC`,
  `native_first_fixed_usdc_grid=` empty, and candidate labels
  `NU_1x,NU_1.25x,NU_1.5x,NU_1.75x,NU_2x,NU_2.25x` with
  `prior_source=best`. No contract code changed.

## 2026-06-15 09:19 SGT - Multi-Leg Prior-Based NU Overnight Review

- Reviewed the active prior-based `multileg_hot_live_submit` log
  `logs/multileg_hot_live_submit_native_first_nu_priorbest_eulerdeny_fallback02_margin05_slip50_prio1_m6_stop05_fullrefresh120_20260614_220030.log`
  from its 2026-06-14 22:00 +08 restart through 2026-06-15 09:19 +08.
- Live process is still running. Log stats: `3,158` target plans,
  `17,514` completed `native_first_scan_done` rows, `705` detector timeouts,
  `3` late-block skips, and `0` non-`none` statuses. Target range observed in
  the log was `25316183 -> 25319556`.
- Candidate coverage by label: `NU_1x=3,144`, `NU_1.25x=3,125`,
  `NU_1.5x=3,080`, `NU_1.75x=2,969`, `NU_2x=2,771`,
  `NU_2.25x=2,425`. Timeouts mainly hit later multipliers:
  `NU_2.25x=334`, `NU_2x=194`, `NU_1.75x=111`, `NU_1.5x=43`,
  `NU_1.25x=17`, `NU_1x=6`.
- Narrow diagnostics check over files named `20260614_22*`, `20260614_23*`,
  and `20260615_*` found `17,641` rows, all shape
  `NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC`, `0` submit summaries, and
  `0` positive `net_profit_usdc` rows. `net_profit_usdc` median was about
  `-25.3512 USDC`, p95 about `-24.2617 USDC`, and max `0.0`.
- `gross_edge_usdc` had `10` positive rows and max `0.5884 USDC`, but all
  candidates remained rejected; dominant reject reason was
  `native_first_usdc_repay_underfill[...]`.
- Local prior itself occasionally looked positive (`NU_1x` prior had `49`
  samples above zero and `14` above `0.5 USDC`, with rare outliers), but none
  survived the full Native + OKX executable candidate check. No final
  mainnet `eth_call`, private submit, included, or missed multi-leg tx was
  observed in this window.

## 2026-06-15 09:30 SGT - Multi-Leg NU Multiplier Trend Check

- Grouped prior-based NU diagnostics since the 2026-06-14 22:00 +08 restart by
  multiplier label (`NU_1x`, `NU_1.25x`, `NU_1.5x`, `NU_1.75x`, `NU_2x`,
  `NU_2.25x`).
- Full-candidate gross edge worsened as multiplier increased. Median
  `gross_edge_usdc` by label was: `-1.8195`, `-2.2799`, `-2.7401`, `-3.1995`,
  `-3.6587`, and `-4.1160`. Median `net_profit_usdc` similarly worsened:
  `-24.3195`, `-24.7799`, `-25.2401`, `-25.6995`, `-26.1587`, `-26.6160`.
- On the `2,635` target windows where all six labels completed, adjacent
  larger multipliers were better than the previous multiplier in only
  `0.1%-0.4%` of cases. Complete-window average gross edge also degraded
  monotonically from `-2.1419` at `1x` to `-4.9432` at `2.25x`.
- Underfill grew roughly linearly with size: median USDC shortfall increased
  from about `1.8197 USDC` at `1x` to `4.1160 USDC` at `2.25x`, while
  shortfall bps stayed near `54-55 bps` median.
- Conclusion: the live full-route data does not show a "larger multiplier gets
  better" trend. The local prior may occasionally look better at larger implied
  size, but after Native firm quote plus OKX executable route, larger sizes
  mostly amplify the same repayment underfill.

## 2026-06-15 10:42 SGT - Multi-Leg NU Multipliers Contracted

- Changed the Native-first hot-loop default multipliers in
  `scripts/multileg_block_timed_hot_loop.py` from the broad/upsize set to
  `1,0.8,0.75,1.25`.
- Restarted only `multileg_hot_live_submit`; unrelated live processes were not
  touched. New log:
  `logs/multileg_hot_live_submit_native_first_nu_priorbest_eulerdeny_fallback02_margin05_slip50_prio1_m4_1_08_075_125_stop05_fullrefresh120_20260615_104153.log`.
- Live controls preserved: prior-based `NU` only, OKX-only RFQ-enabled
  aggregator leg, Euler denylist, `MULTILEG_AGG_SLIPPAGE_BPS=50`,
  `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`, priority fee `1 gwei`, bribe share
  `0.5`, margin `0.5 USDC`, quote max age `24000ms`, pre-target `12s`,
  stop-before `0.5s`, and full Uni V3 prior refresh `120s`.
- Verification: `py_compile` passed, startup log printed
  `native_first_multipliers=[1.0, 0.8, 0.75, 1.25]`, and the first full
  observed plan had labels `NU_1x,NU_0.8x,NU_0.75x,NU_1.25x`.

## 2026-06-15 13:39 SGT - Multi-Leg Contracted Multiplier 2h Review

- Reviewed the `1,0.8,0.75,1.25` prior-based NU run from its
  2026-06-15 10:41 +08 restart through 13:39 +08. Active log:
  `logs/multileg_hot_live_submit_native_first_nu_priorbest_eulerdeny_fallback02_margin05_slip50_prio1_m4_1_08_075_125_stop05_fullrefresh120_20260615_104153.log`.
- Log stats: `886` target plans, `3,434` completed scan rows, `63` timeouts,
  `5` stop/late-window skips, and `0` non-`none` statuses. Completed rows by
  label were `NU_1x=880`, `NU_0.8x=875`, `NU_0.75x=861`, `NU_1.25x=818`;
  timeouts were much lower than the previous 6-multiplier run and mostly hit
  `NU_1.25x`.
- Diagnostics contained `3,454` rows and `0` submit summaries. There were
  `0` positive `net_profit_usdc` rows and `0` non-rejected rows; no final
  mainnet `eth_call`, private submit, included, or missed result occurred.
- Smaller multipliers improved absolute underfill but not enough to beat fixed
  gas/bribe costs. Median `gross_edge_usdc` / median `net_profit_usdc`:
  `NU_1x=-1.8176/-24.3176`, `NU_0.8x=-1.4468/-23.9468`,
  `NU_0.75x=-1.3561/-23.8561`, `NU_1.25x=-2.2704/-24.7704`.
- Median USDC repayment underfill fell from `1.8179 USDC` at `1x` to
  `1.4469 USDC` at `0.8x` and `1.3561 USDC` at `0.75x`; underfill bps stayed
  roughly constant near `52-53 bps`. Gross edge had `8` positive rows and `4`
  above `0.5 USDC`, but all remained rejected before submit.
- Prior-best distribution over the same window: `NU_1x` had `908` base rows,
  median size `343.8006 USDC`, p95 `344.6070 USDC`, p99 `1719.9949 USDC`, and
  max `27101.6454 USDC`. `prior_weth=0.2` dominated (`871/908` rows). Median
  `prior_profit` was `-0.1262 USDC`; `42` rows were positive and only `5`
  exceeded `0.5 USDC`. Positive prior outliers mostly came from the `1 WETH`
  bucket around `1718-1722 USDC`, plus one `15.75 WETH` outlier with
  `4.8844 USDC` prior profit; none translated into executable positive NU
  candidates after the OKX leg.

## 2026-06-15 14:00 SGT - OKX Project/API-Key Quota Probe

- Ran a read-only OKX `/api/v6/dex/aggregator/quote` quota probe using the
  newly provided OKX project/API-key groups. No keys, secrets, passphrases, or
  full auth headers were written to files or docs.
- Initial hand-written HTTP signer returned `401 / 50113 Invalid Sign` because
  the test harness URL normalization did not match the signed request path.
  Retesting through the repository `OKXClient` succeeded for all nine keys.
- Sanity check: `9/9` keys successfully returned one `USDC -> WETH` quote.
- Same-project burst test (`3` keys in one project, `5` fast rounds): each
  project returned `3` OK quotes and `12` `HTTP 429 / code 50011 Too Many
  Requests`. This strongly suggests the three keys under the same project share
  the relevant quote quota rather than receiving independent per-key quotas.
- Cross-project burst test (first key from each of three projects, `5` fast
  rounds): `9` OK quotes and `6` rate-limited responses. This suggests quota
  capacity can be partially increased by spreading requests across different
  projects, although OKX/IP/global throttles may still apply.
- Design implication: implement an OKX key pool at the project level, not as
  nine fully independent lanes. Use one active lane per project with
  project-level rate limiting/backoff and reserve additional keys in the same
  project for failover or slower staggered requests.

## 2026-06-15 14:00 SGT - Multi-Leg Non-Euler Positive Size Check

- Rechecked positive multi-leg submit summaries by loading each summary's
  original `candidate_jsonl` route data instead of relying on the submit summary
  text. Result: `406` positive submit summaries, of which `404` contained
  Euler in the original candidate route and `2` were non-Euler.
- The two non-Euler positive submit attempts both failed final mainnet
  `eth_call` with inner `Error("Min return not reached")` from the
  OKX/DexAggregator leg.
- Non-Euler submit attempts:
  - `diagnostics/multileg_hot_block_submit_20260612_040537_NU_1x_summary.json`:
    `NU_1x`, size/prior base `42032.957245 USDC`, final variant
    `USDC:42033->Native->WETH->OKX->USDC`, route DEX names `Fluid` and
    `Uniswap V3`, detector net `150.5997 USDC`.
  - `diagnostics/multileg_hot_block_submit_20260611_153427_summary.json`:
    selected `AR` row index `1`, fixed grid size `10 WETH` (about
    `30000 USDC` notional), final variant `WETH:10->OKX->USDT->Native->WETH`,
    route DEX names `Curve V2`, `Fluid`, `LitePSM`, `Uniswap V3`, and
    `Uniswap V4`, detector net `18.7418 USDC`.
- The same AR JSONL also had a positive non-Euler `5 WETH` row with detector
  net `11.3942 USDC`, but it was not the selected submit summary row because
  the `10 WETH` row had higher detector net.

## 2026-06-14 22:10 SGT - Workspace Low-Risk Cleanup

- Inspected current git status, tmux sessions, live process commands, and
  workspace size before cleanup. Active sessions remained
  `callback_router_live_pre55`, `morpho_native_univ3_weth_usdc_live`,
  `multileg_hot_live_submit`, `multileg_live_shadow`, and `multileg_fork_anvil`.
- Removed low-risk workspace noise only: project-level `.DS_Store` files and
  stale root `.flashloan_live.csv`, `.flashloan_live.log`, and
  `.flashloan_live.pid` from the paused old flashloan line. Also attempted to
  remove project-level Python `__pycache__` directories; some were immediately
  recreated by active Python live processes.
- Did not delete or modify the currently active strategy code, contracts,
  diagnostics, logs, reports, `.venv`, or live tmux processes. Large retained
  evidence directories remain: `diagnostics` about `8.0G`, `logs` about
  `684M`, and `reports` about `173M`.

## 2026-06-14 23:06 SGT - Removed Multi-Leg Shadow Raw Diagnostics

- User confirmed that `diagnostics/multileg_live_shadow_*` files are simulation
  shadow artifacts and can be deleted.
- Removed `12,877` historical `multileg_live_shadow_*` files from
  `diagnostics`, freeing about `4.6G` by file size and reducing `du -sh
  diagnostics` from about `8.0G` to about `3.4G`.
- Preserved active strategy code, live tmux sessions, hot-loop diagnostics,
  submit summaries, fork replay summaries, logs, and reports. The
  `multileg_live_shadow` tmux session remains running, so new
  `multileg_live_shadow_*` files can continue to appear until that shadow
  process is stopped.
- Post-cleanup diagnostic composition: about `416,687` files by direct scan,
  with `multileg_hot_block_*` accounting for about `415,803` files and `2.31G`
  by file size; only `3` newly generated `multileg_live_shadow_*` files remained
  immediately after cleanup.

## 2026-06-14 23:07 SGT - Stopped Multi-Leg Live Shadow Loop

- Stopped the `multileg_live_shadow` tmux session on user request because it is
  a non-submit simulation/shadow loop and the live `multileg_hot_live_submit`
  process is already running.
- Verified the remaining relevant sessions are
  `callback_router_live_pre55`, `morpho_native_univ3_weth_usdc_live`,
  `multileg_hot_live_submit`, and `multileg_fork_anvil`.
- No strategy code, contracts, hot-loop live process, callback router live
  process, or Morpho Native UniV3 WETH/USDC live process was modified.

## 2026-06-15 17:55 SGT - Confirmed Two Recent Included Balance Changes

- Callback router contract `0x5017377b172462c53f135e8A59DF45b19Fc94618`
  produced receipt-confirmed tx
  `0xabd30e4bd4839949da406df97d2d5acbe611c5cb59b76238d62b70d6a430e890`
  in block `25319585`. CSV row:
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260615_085159.csv`.
  Size was `13.50031545346173 WETH` on `WETH/USDT`, two Uni V3 quote-token
  legs. Contract event profit was `2.206597 USDT`; CSV net after estimated gas
  and bribe was `0.5303799830568977 USDT` (`0.5310599830539425 USDT` if using
  the event profit with the same gas/bribe quote estimates). Receipt gas used
  was `423655`; direct coinbase bribe was `0.000463171602407302 ETH`.
- Morpho Native UniV3 WETH/USDC contract
  `0xffcCBa7649FbAe29C1E1AD3d4d0F3e6C2F75904d` produced receipt-confirmed tx
  `0x8a50d2ebd692f7542b81663b0fe3657345880b7c5097308ba7696618f02f88e7`
  in block `25319597`. CSV row:
  `reports/morpho_native_univ3_weth_usdc_live_pre6_bribe60_skipsim_variants_1_09_08_06_fullrefresh120_20260612_140509.csv`.
  Size was `20534.092697 USDC` borrowed, buying about `12 WETH` through Native
  and selling WETH back to USDC across two Uni V3 legs. Contract event profit
  was `1.641714 USDC`; CSV net after estimated gas and bribe was
  `0.3119328824715997 USDC` (`0.31134688247159964 USDC` if using the event
  profit with the same gas/bribe estimates). Receipt gas used was `404905`;
  direct coinbase bribe was `0.000273256285271424 ETH`.

## 2026-06-15 18:20 SGT - Built Cross-Strategy Included Summary

- Generated `reports/included_all_strategies_summary_20260615.csv` for the
  user's boss-facing summary of all locally known included transactions across
  four strategy buckets: single-pool callback, multi-pool router callback,
  Curve-router callback, and Morpho Native UniV3 WETH/USDC.
- The table has `14` transaction-level rows after excluding same-nonce CSV
  false-positive variants. Summary by strategy using local expected-net quote
  fields:
  - single-pool callback: `2` included, gross `27.8774`, net `1.1638`.
  - multi-pool router callback: `9` included, gross `76.051721`, net
    `18.9712691320661461`.
  - Curve-router callback: `1` included, gross `6.237678`, net
    `0.5281591364068388`.
  - Morpho Native UniV3 WETH/USDC: `2` included, gross `9.322687`, net
    `2.9803685914257827`.
- Total local expected net across stable-quote rows is
  `23.6435968598987675` quote-token units, treating USDC/USDT as USD. Some
  rows also have receipt/event reconciled wallet-net fields in the evidence
  notes; the summary table keeps the CSV/log expected-net column for consistent
  cross-strategy comparison.

## 2026-06-15 18:34 SGT - Corrected Included Net-Profit Reporting to Actual Wallet Net

- The previous cross-strategy summary used the common CSV/log expected-net
  field, which can include estimated gas. User clarified that boss-facing
  profit must answer "how much money was actually earned."
- Generated
  `reports/included_all_strategies_actual_wallet_net_20260615.csv` with the
  preferred receipt/event wallet-net formula:
  `actual token profit - actual receipt gas fee - actual explicit coinbase bribe`.
- Strict receipt/event-confirmed wallet net across locally reconciled rows is
  `23.07994555540522183317424607230618330893` quote-token units, treating
  USDC/USDT as USD.
- Additional fallback/log-only included net is
  `1.8038865140143681` quote-token units. This includes two old single-pool
  rows that only have local `GAS_REFINE` net evidence and one router included
  row whose token-profit actual decode is still pending.
- Total if fallback rows are included as provisional evidence:
  `24.88383206941958993317424607230618330893` quote-token units.
- Future external summaries should label `expected net` and `actual wallet net`
  separately, and should lead with receipt/event wallet net when discussing
  realized profit.

## 2026-06-16 07:45 SGT - Reconciled Overnight Router and Morpho UniV3 Included Profit

- Generated
  `reports/included_actual_wallet_net_20260615_evening_to_20260616_morning.csv`
  for the user's request to calculate each overnight included transaction using
  actual receipt/event wallet-net math.
- Calculation formula:
  `chain event token profit - receipt gasUsed * effectiveGasPrice converted to quote token - actual explicit coinbase bribe`.
  ETH gas/bribe was converted to USDC using the per-row CSV bribe quote divided
  by actual `coinbase_bribe_wei`, so gas and bribe share the same contemporaneous
  quote-token conversion.
- Callback router actual receipt-confirmed included transactions:
  - `0x735f8e96434dbbf8a481e74635c39456a064d5b768fc8bff6103622c9fd9547d`
    at block `25323811`: event profit `8.501301 USDC`, gas `1.448866 USDC`,
    bribe `4.051358 USDC`, actual net `3.001077 USDC`.
  - `0x1bde4d51ae628796cef017d4b7d485992acff854b97a97b513f599f956ee82bb`
    at block `25324996`: event profit `5.604345 USDC`, gas `0.950114 USDC`,
    bribe `2.691113 USDC`, actual net `1.963118 USDC`.
  - `0xf91d3a65c2ecdb2e94688bc850d230d76367d4bd975f8ab780faf94c2406d407`
    at block `25325952`: event profit `8.967795 USDC`, gas `0.845465 USDC`,
    bribe `4.794944 USDC`, actual net `3.327387 USDC`.
  - `0xc6b710afcd4b0198e6fea57865cfb85b4bbc3cfc85d697c663d72c748f8bfbdf`
    at block `25325988`: event profit `2.723632 USDC`, gas `0.521609 USDC`,
    bribe `1.276456 USDC`, actual net `0.925567 USDC`.
- Morpho Native UniV3 WETH/USDC actual receipt-confirmed included
  transactions:
  - `0x68a15e03b2acf8179857049945d79f1b5f290fd3fb4e5102072964a58295f030`
    at block `25323904`: event profit `10.169470 USDC`, gas `1.489459 USDC`,
    bribe `4.725961 USDC`, actual net `3.954050 USDC`.
  - `0x7295d643e0e8de59aa4923914a3728d9421b5c1118c6f9d200e66031b480cc13`
    at block `25324273`: event profit `27.019842 USDC`, gas `1.061151 USDC`,
    bribe `15.325398 USDC`, actual net `10.633293 USDC`.
- Total overnight strict receipt/event actual wallet net across these six
  transactions is `23.804490537841047243664225956703878025637214603097`
  USDC-equivalent.

## 2026-06-15 15:15 SGT - Multi-Leg NU Fixed Large Grid With OKX Project Pool

- Added an OKX project-lane provider wrapper in `feeds/okx_client.py` and wired
  the multi-leg detector's `okx` provider factory through it. When
  `OKX_KEY_POOL_MODE=project_first`, consecutive OKX `/swap`/quote calls now
  round-robin across configured project lanes and retry another lane on OKX
  `429` / `50011` rate-limit responses. The wrapper logs only lane labels and
  client counts, never API keys/secrets/passphrases.
- Created local gitignored `.env.local` with `0600` permissions containing the
  first OKX API key from each of the three user-provided projects. Raw
  credentials are intentionally not recorded in docs.
- Restarted only `multileg_hot_live_submit`; callback router live,
  Morpho Native UniV3 WETH/USDC live, and `multileg_fork_anvil` were left
  running. New multi-leg live parameters:
  `NU` only, Native-first fixed USDC grid
  `50000,100000,150000,200000,250000,300000,400000,450000,500000`,
  OKX-only RFQ-enabled aggregator, OKX Euler denylist, project-first OKX lanes
  `p1,p2,p3`, `MULTILEG_AGG_SLIPPAGE_BPS=50`,
  `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`, priority fee `1 gwei`,
  bribe share `0.5`, margin `0.5 USDC`, quote max age `24000ms`,
  pre-target `12s`, stop-before `0.5s`, candidate cadence `1s`, and live
  submit gates enabled with final mainnet `eth_call` still required.
- Smoke verification: `/Users/wangjiashu/quant_env/bin/python -m py_compile`
  passed for the changed files and `tests/test_okx_client.py` passed
  `2/2`. A read-only OKX pool quote succeeded through a redacted lane label.
- First short live sample after restart: 153 recent fixed-grid CSV rows,
  `0` positive net rows, no private submit, no Euler protocol hits in recent
  JSONL (`euler_protocol_hits=0`). Median detector net by size was strongly
  negative and worsened with size: about `-305.10 USDC` at `50k`,
  `-605.17` at `100k`, `-912.47` at `150k`, `-1231.11` at `200k`,
  `-1567.41` at `250k`, `-1911.64` at `300k`, `-2643.07` at `400k`,
  `-3023.79` at `450k`, and one observed `500k` row at `-3358.91`.
  Dominant reject remained `native_first_usdc_repay_underfill[...]`. Higher
  grid entries often timed out before the `0.5s` cutoff, so this is an
  initial live sample rather than a final conclusion.

## 2026-06-15 15:56 SGT - Multi-Leg Native-First Parallel OKX-Lane Batch

- Implemented bounded parallel detector scheduling for the multi-leg
  Native-first hot loop in `scripts/multileg_block_timed_hot_loop.py`.
  New env controls:
  `MULTILEG_NATIVE_FIRST_PARALLEL_BATCH_SIZE` and
  `MULTILEG_NATIVE_FIRST_PARALLEL_LANES`.
- Default behavior remains serial (`batch_size=1`). The live restart uses
  `MULTILEG_NATIVE_FIRST_PARALLEL_BATCH_SIZE=3` and
  `MULTILEG_NATIVE_FIRST_PARALLEL_LANES=p1,p2,p3`, so each target block launches
  up to three detector subprocesses at a time and assigns their OKX project lane
  explicitly instead of relying on each subprocess's independent round-robin
  starting state.
- Restarted only `multileg_hot_live_submit`; callback router live,
  Morpho Native UniV3 WETH/USDC live, and `multileg_fork_anvil` were not
  touched. Live grid and economics are unchanged from the previous large-grid
  run: `NU` only, fixed USDC grid
  `50000,100000,150000,200000,250000,300000,400000,450000,500000`,
  OKX RFQ enabled, Euler denylist, `MULTILEG_AGG_SLIPPAGE_BPS=50`, priority fee
  `1 gwei`, bribe share `0.5`, margin `0.5 USDC`, pre-target `12s`, and
  stop-before `0.5s`.
- Verification: `py_compile` passed for the changed hot loop plus OKX/detector
  modules, and `tests/test_okx_client.py` passed `2/2`.
- First live parallel sample: after startup, complete windows ran three
  batches per block (`50/100/150k`, `200/250/300k`, `400/450/500k`) with lane
  assignment `p1/p2/p3`. Sample stats from the new log showed `20` target
  plans, `57` batches, `165` completed candidate scans, `3` detector timeouts,
  `0` OKX rate-limit lines, and `0` positives. Throughput improved from the
  prior serial large-grid run's roughly `6.25` completed candidates/block to
  about `8.25` completed candidates/block, and `500k` candidates now commonly
  finish several seconds before target instead of almost always hitting the
  cutoff. Market edge remained negative in the sampled rows.

## 2026-06-15 16:08 SGT - Multi-Leg Parallel NU Detector Slippage Set To 0 bps

- Restarted only `multileg_hot_live_submit`; callback router live,
  Morpho Native UniV3 WETH/USDC live, and `multileg_fork_anvil` were left
  running.
- The new watchdog keeps the large fixed-USDC-grid `NU` experiment and
  three-lane OKX project batching unchanged, but sets
  `MULTILEG_AGG_SLIPPAGE_BPS=0` with
  `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`. This removes the prior detector-time
  50bps OKX output haircut from net calculation. It also makes the OKX
  executable swap request use `0` slippage, so final mainnet `eth_call` and the
  on-chain BalanceCheck remain the hard protection before any private submit.
- Confirmed startup log:
  `multileg_hot_live_submit_native_first_nu_fixedgrid_50k_100k_150k_200k_250k_300k_400k_450k_500k_okx3p_parallel3_slip0_prio1_stop05_20260615_160431.log`.
  Startup printed `native_first_agg_slippage_bps=0`,
  `native_first_parallel_batch_size=3`, and lanes `p1,p2,p3`.
- First short sample from the slip0 log: `8` target plans, `21` batches,
  `57` completed candidate scans, `3` detector timeouts, `0` OKX rate-limit
  lines, `0` positives, and `0` submit markers. Coverage was about
  `7.125` completed scans/block in the startup sample. Best sampled detector
  net was still negative: `-72.5706 USDC` at `NU_grid_50000`; all larger grid
  buckets were more negative in the sample.

## 2026-06-15 16:16 SGT - Multi-Leg OKX Slippage Split From Detector Floor

- Split the multi-leg detector's aggregator slippage controls so executable
  OKX `/swap` slippage and detector-time amountOut flooring can be configured
  independently. New detector CLI/env:
  `--agg-detector-floor-slippage-bps` /
  `MULTILEG_AGG_DETECTOR_FLOOR_SLIPPAGE_BPS`. When unset, it defaults to
  `--agg-slippage-bps` for backward compatibility.
- Updated `scripts/multileg_block_timed_hot_loop.py` to pass the new parameter
  and print `native_first_detector_floor_slippage_bps` at startup. Syntax
  check passed:
  `/Users/wangjiashu/quant_env/bin/python -m py_compile
  optimizer/multileg_morpho_native_detector.py
  scripts/multileg_block_timed_hot_loop.py`.
- Restarted only `multileg_hot_live_submit` again. Current live setup keeps
  OKX executable swap slippage at `MULTILEG_AGG_SLIPPAGE_BPS=50` but sets
  detector/net floor to `MULTILEG_AGG_DETECTOR_FLOOR_SLIPPAGE_BPS=0`, matching
  the intended behavior: detector net no longer applies the 50bps haircut,
  while OKX calldata still has a 50bps minReturn cushion before final mainnet
  `eth_call`.
- Confirmed startup log:
  `multileg_hot_live_submit_native_first_nu_fixedgrid_50k_100k_150k_200k_250k_300k_400k_450k_500k_okx3p_parallel3_okxslip50_detfloor0_prio1_stop05_20260615_161308.log`.
  Startup printed `native_first_agg_slippage_bps=50` and
  `native_first_detector_floor_slippage_bps=0`.
- First short sample from the split-parameter run: `7` target plans, `19`
  batches, `51` completed candidate scans, `3` detector timeouts, `0` OKX
  rate-limit lines, `0` positives, and `0` submit markers. Best sampled
  detector net was still negative: `-61.1466 USDC` at `NU_grid_50000`.

## 2026-06-15 16:54 SGT - Multi-Leg OKX Lane / Profit Check

- Reviewed the active `okxslip50_detfloor0` multi-leg live log from its
  16:13 +08 restart through 16:53 +08. No live process or parameter was
  changed.
- Log summary: `207` target plans, `617` parallel batches, `1839` completed
  candidate scans, `9` detector timeouts, `0` OKX rate-limit lines
  (`429`/`50011`/lane rate-limit), `0` positive lines, and `0` submit markers.
  Completed coverage was about `8.884` scans/block and about `0.733`
  scans/second by block timestamps.
- Diagnostics summary: `1854` CSV rows / `1857` JSONL rows, `0` positive
  `net_profit_usdc` rows, and `0` JSONL Euler hits. Best sampled detector net
  was `-24.8627 USDC` at `NU_grid_50000`; all size buckets remained negative.
  Dominant reject shape remains USDC repay underfill.

## 2026-06-16 10:32 SGT - Multi-Leg Data Volume And Positive/Missed Observation

- Reviewed the active multi-leg `okxslip50_detfloor0` run and local data
  layout. No live process or live parameter was changed.
- Data-volume observation: top-level `logs/` has `1084` files and about
  `744 MB`; `reports/` is about `179 MB`; `traces/` is about `4.2 MB`; `docs/`
  is about `448 KB`. Full `diagnostics/` scans using `find`/`ls` were slow
  enough to hang interactive response, so the strategy doc now records a
  query-hygiene rule: use latest log tails, CSV, and `*_summary.json` first,
  and avoid reading full JSONL/calldata or full-scanning `diagnostics/` unless
  specifically needed.
- New live event seen in the log: target block `25327094` produced a positive
  `NU_grid_150000` candidate with detector net about `20.7548 USDC`; final
  mainnet `eth_call` passed (`gas_estimate=6008896`) and the private bundle
  was submitted to Flashbots, Beaver, Titan, and bloXroute.
- Outcome: the bundle was **missed**, not included. Submit summary:
  `diagnostics/multileg_hot_block_submit_20260616_102849_NU_grid_150000_summary.json`.
  Two later positives in the same target window were marked
  `native_first_positive_too_late` with nets about `14.340447` and
  `4.441294`, so they did not become successful on-chain executions.

## 2026-06-16 10:49 SGT - Historical Multi-Leg JSONL Calldata Cleanup

- Deleted historical top-level `diagnostics/*.jsonl` files older than
  10 minutes to remove the largest saved calldata / route-metadata payloads
  while preserving current hot-window JSONL files that may still be needed by
  submit/replay scripts.
- No CSV files, shape summaries, submit summaries, logs, reports, traces,
  contracts, or live processes were deleted or changed.
- Post-cleanup check: `multileg_hot_live_submit` remained running, and the
  active hot-loop log continued to show normal `NU_grid_*` scans. A bounded
  recent-window check found `459` JSONL files from the last 10 minutes still
  present, so the current live window was not wiped.

## 2026-06-16 10:41 SGT - Callback Router Old Log/CSV Cleanup

- Cleaned old main callback-router and retired V3/V4 shadow CSV/log files after
  first extracting submit/included/missed/diagnostic evidence into
  `archive/callback_router_submit_only_20260616_104058/`.
- Preserved current live callback-router files:
  `logs/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260616_091311.log`
  and
  `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260616_091311.csv`.
- Deleted `282` old CSV files and `428` old log files, about `228.0 MiB` total.
  The archive preserved `1738` submit-related CSV rows and `318575`
  submit/eth_call/trace/diagnostic log lines. `callback_curve_router`,
  multi-leg, Morpho, active live files, and `diagnostics/router_bundles/` were
  not touched.

## 2026-06-16 14:00 SGT - Callback Router Restart Check And Recent Missed Analysis

- User reported withdrawing contract balance to their own wallet, pausing live,
  then restarting the callback-router live process. Observed active process:
  `callback_router_monitor.py` with contract
  `0x5017377b172462c53f135e8A59DF45b19Fc94618`,
  `CALLBACK_BRIBE_SHARE=0.60`, `MAX_FIRM_QUOTE_AGE_MS=30000`,
  `--pre-block-seconds 5.5`, `--priority-fee-gwei 1`,
  `--screen-cost-gas-units 450000`, thresholds `0/0.5/0.5/2.0`,
  same-nonce size variants `1,0.8,0.6,0.5`, `--skip-bundle-sim`,
  bloXroute trace delay `660s`, and log label
  `router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1`.
  This matches the prior intended main callback-router live configuration.
- The restarted log had no submit yet in the checked sample and no observed
  `insufficient funds`, `NativeCallFailed`, or submit error lines.
- Reviewed the latest `200` submitted-but-not-included callback-router rows
  from the submit-only archive and current CSVs. The sample spans
  `2026-06-15T14:07:18Z` through `2026-06-16T05:26:53Z`, across `56` target
  blocks: `196` WETH/USDC rows and `4` WETH/USDT rows, all
  `same_nonce_size_variant_submit_result`.
- Target-block missed diagnostics were available for the `200` rows:
  `28` had gas `<350k` (NativeCallFailed proxy), `117` were `350k-450k`
  mid-execution reverts, and `55` were `450k-650k` later reverts or
  profit-path failures. Coinbase target-block traces were mostly absent from
  the final bribe path (`215` zero traces versus `35` matched traces across
  the relevant trace records). bloXroute trace diagnostics were mostly capped
  by account-tier rate limits rather than showing useful execution outcomes.
- Current raw bundle JSON preserves firm quote amount-in/out, router, expiry,
  calldata hash, and fetched time, but not the full Native raw response fields
  needed to prove whether recent `buyerTokenAmount == amountOutMinimum`.
  Historical failed-submit evidence still shows Native `amountOutMinimum`
  around `-100 bps` versus buyer WETH amount; this remains unresolved for
  recent misses until raw Native response/minOut is persisted or calldata is
  decoded.

## 2026-06-16 11:14 SGT - Multi-Leg JSONL Auto-Compaction

- Changed `optimizer/multileg_morpho_native_detector.py` so detector JSONL
  defaults to `MULTILEG_JSONL_MODE=auto`: rejected/negative candidates write a
  compact route summary with calldata and large tx data stripped, while
  executable candidates that may enter `eth_call` / private submit still keep
  full calldata for replay and submission handoff.
- Added `--jsonl-mode {auto,compact,full}` for explicit override. `full`
  preserves legacy behavior, `compact` strips all calldata, and `auto` is now
  the storage-friendly default.
- Added a detector unit test covering the new behavior. Verified with
  `python -m py_compile optimizer/multileg_morpho_native_detector.py scripts/multileg_block_timed_hot_loop.py scripts/multileg_private_submit_once.py executor/multileg_morpho_native_executor.py`
  and `python -m unittest tests.test_multileg_morpho_native_detector`.
- No live watchdog was restarted and no trading parameters changed. The active
  multi-leg hot loop spawns fresh detector subprocesses, so future candidate
  files inherit the lighter JSONL behavior automatically.

## 2026-06-16 11:28 SGT - Multi-Leg Positive-Net JSONL Preservation

- Adjusted the `MULTILEG_JSONL_MODE=auto` rule so full calldata is preserved
  for every detector-positive `net_profit_usdc > 0` candidate, even if the row
  is later marked rejected by a route/gate reason. This keeps route evidence for
  debugging venue-specific false positives such as the earlier EulerSwap class.
- Ordinary non-positive candidates still write compact route-summary JSONL with
  calldata stripped. `--jsonl-mode full` and `--jsonl-mode compact` remain
  explicit overrides.
- Verified with `python -m py_compile optimizer/multileg_morpho_native_detector.py scripts/multileg_block_timed_hot_loop.py scripts/multileg_private_submit_once.py executor/multileg_morpho_native_executor.py`
  and `python -m unittest tests.test_multileg_morpho_native_detector`.
- No live watchdog was restarted and no trading parameters changed; future
  detector subprocesses inherit the new save rule automatically.

## 2026-06-16 12:03 SGT - Multi-Leg Missed Submit Async Trace Diagnostics

- Added `scripts/multileg_missed_trace_call.py`, a read-only background worker
  that runs `debug_traceCall` for a missed multi-leg private submit at both
  `target-1` and `target`, then summarizes ERC20 transfers and per-step actual
  in/out amounts from the trace logs.
- Updated `scripts/multileg_private_submit_once.py` so future live private
  submits that pass final `eth_call` but miss inclusion automatically schedule
  this trace worker. The submit path writes an unsigned exact call object
  (`from/to/data/value/gas/fee`) for replay; it does not save private keys,
  signatures, or raw signed transactions.
- Output path:
  `diagnostics/multileg_missed_traces/multileg_missed_trace_input_*.json` and
  `diagnostics/multileg_missed_traces/multileg_missed_trace_result_*.json`.
  The hook is enabled by default and can be disabled with
  `--no-trace-missed` or `MULTILEG_TRACE_MISSED_SUBMIT=0`.
- Verified with `python -m py_compile scripts/multileg_missed_trace_call.py scripts/multileg_private_submit_once.py executor/multileg_morpho_native_executor.py optimizer/multileg_morpho_native_detector.py`
  and `python -m unittest tests.test_multileg_morpho_native_detector`.
- No live watchdog was stopped or restarted, and no trading parameter changed;
  the currently running hot loop will pick up the updated submit script on
  future positive submissions.

## 2026-06-16 12:49 SGT - Multi-Leg First Async Missed Trace Result

- Observed the first missed-submit trace produced by the new async diagnostic
  hook. Candidate `NU_grid_200000` for target block `25327790` had detector net
  `+5.704463 USDC`, passed final mainnet `eth_call`
  (`gas_estimate=5211289`), and submitted tx
  `0x37cbb42c8c9e2a018424714aac9ae5ec78d1c5b997fd449a435ad399b63b304b`
  to Flashbots, Beaver, Titan, and bloXroute. It was missed on all relays.
- Async `debug_traceCall` output:
  `diagnostics/multileg_missed_traces/multileg_missed_trace_result_20260616_124841_target25327790_37cbb42c.json`.
  At `target-1` (`25327789`) the exact call traced successfully with
  `105` ERC20 transfers and no root errors: Native returned exactly
  `113.60514578575258 WETH` for `200000 USDC`; OKX/DexAggregator returned
  `200032.918748 USDC` versus quoted `200033.908926 USDC` (about
  `0.990178 USDC` lower, still above the chain gate at that state).
- At the target block (`25327790`) the exact call reverted before any ERC20
  transfers with `BalanceCheckFailed(address,uint256,uint256)` on USDC:
  actual `199907.503628 USDC` versus required `200005.000000 USDC`, short by
  `97.496372 USDC`. This is evidence that the missed bundle would not have
  remained profitable/executable in the target block state, even though it was
  valid in the immediately preceding state.
- No live process, parameter, or code was changed by this observation.

## 2026-06-16 22:28 SGT - Multi-Leg OKX Route Composition Since Async Trace

- Reviewed positive multi-leg NU submit summaries and their saved JSONL route
  metadata since the async missed-trace hook was added at `12:03 +08`.
  Sample set: `16` detector-positive submit attempts, of which `9` passed final
  mainnet `eth_call` and private-submitted; all submitted samples were missed
  in the local summaries reviewed.
- OKX route metadata is protocol-level (`dexName` + percent) and often includes
  multiple internal segments, so percents were normalized across all protocol
  entries rather than treated as one route summing to `100%`.
- For the `9` final-eth_call-passed samples, the dominant OKX venues were:
  Uniswap V3 (`~33.20%` normalized route weight, present in `9/9` samples),
  LitePSM (`~26.83%`, `7/9`), Uniswap V4 (`~21.68%`, `9/9`), Ekubo V3
  (`~8.72%`, `7/9`), Fluid (`~2.81%`, `7/9`), and Angstrom Hook
  (`~1.97%`, `8/9`). This suggests the current positive OKX leg is a
  multi-segment WETH-to-stable route dominated by Uni V3/V4 plus frequent
  internal LitePSM / Ekubo participation, not a single-pool edge.

## 2026-06-16 16:38 SGT - Multi-Leg Second Async Missed Trace Result

- From the 12:40 +08 onward window, observed additional multi-leg positive
  detector samples. `NU_grid_100000` at target `25328850` had detector net
  `+5.608761 USDC` but was refused by final mainnet `eth_call`.
- Target `25328934` produced three positive detector rows:
  `NU_grid_150000` net `+43.764049 USDC`,
  `NU_grid_100000` net `+34.573303 USDC`, and
  `NU_grid_50000` net `+17.023160 USDC`. The `150000 USDC` row passed final
  mainnet `eth_call`, submitted tx
  `0xa1696256064c4904a4c5aa02578cec3fb78d26c0c10c170a589b5ade7807a798`
  to the private submit path, and missed on all relays; the later two positives
  were marked `native_first_positive_too_late`.
- Async trace:
  `diagnostics/multileg_missed_traces/multileg_missed_trace_result_20260616_163805_target25328934_a1696256.json`.
  At `target-1` (`25328933`) the exact call traced successfully: Native
  returned exactly `84.05755054732528 WETH` for `150000 USDC`, and OKX/
  DexAggregator returned exactly `150110.028097 USDC`. At target post-state
  (`25328934`) the exact call reverted with
  `BalanceCheckFailed(address,uint256,uint256)` on USDC: actual
  `149846.823409 USDC` versus required `150005.000000 USDC`, short
  `158.176591 USDC`.
- No live process, parameter, or code was changed by this observation.

## 2026-06-16 22:25 SGT - Multi-Leg Detector Gas Model Updated

- Restarted only `multileg_hot_live_submit`; callback router,
  Morpho Native UniV3 WETH/USDC, and `multileg_fork_anvil` were left running.
- Reason: the multi-leg detector net model was still inheriting stale defaults
  (`MULTILEG_ETH_PRICE=3000`, `MULTILEG_GAS_UNITS=1500000`,
  `MULTILEG_BASE_FEE_GWEI=5`, detector priority default `0`) while the live
  submit path was using `MULTILEG_PRIORITY_FEE_GWEI=1`.
- New live detector/submit environment:
  `MULTILEG_ETH_PRICE=1900`, `MULTILEG_GAS_UNITS=2000000`,
  `MULTILEG_BASE_FEE_GWEI=1.5`, `MULTILEG_PRIORITY_GWEI=1`, and
  `MULTILEG_PRIORITY_FEE_GWEI=1`. The detector now models about
  `2,000,000 * (1.5 + 1.0) gwei * 1900 ~= 9.5 USDC` of gas before bribe/margin.
- Preserved the rest of the live setup: Native-first `NU` only, fixed USDC
  grid `50000,100000,150000,200000,250000,300000,400000,450000,500000`,
  OKX three-project lanes `p1,p2,p3`, parallel batch size `3`, RFQ enabled,
  Euler denylist, `MULTILEG_AGG_SLIPPAGE_BPS=50`,
  `MULTILEG_AGG_DETECTOR_FLOOR_SLIPPAGE_BPS=0`, bribe share `0.5`,
  margin `0.5 USDC`, pre-target `12s`, stop-before `0.5s`, quote age
  `24000ms`, and final mainnet `eth_call` before private submit.
- Confirmed the new watchdog command contains the intended env vars and the
  new log
  `logs/multileg_hot_live_submit_native_first_nu_fixedgrid_50k_100k_150k_200k_250k_300k_400k_450k_500k_okx3p_parallel3_okxslip50_detfloor0_gas2m_base15_eth1900_prio1_stop05_20260616_222544.log`
  is scanning normally.

## 2026-06-16 23:18 SGT - Multi-Leg Hot Live Submit Stopped

- Stopped only the `multileg_hot_live_submit` tmux session on user request.
  Verified the session is gone and no `scripts/multileg_block_timed_hot_loop.py`
  process remains.
- Left unrelated live strategies running: `callback_router_live_pre55` and
  `morpho_native_univ3_weth_usdc_live`.
- Last multi-leg live configuration before stop was the Native-first `NU`
  fixed-USDC-grid experiment:
  `50000,100000,150000,200000,250000,300000,400000,450000,500000`, OKX
  three-project lanes `p1,p2,p3`, parallel batch size `3`, RFQ enabled, Euler
  denylist, `MULTILEG_AGG_SLIPPAGE_BPS=50`,
  `MULTILEG_AGG_DETECTOR_FLOOR_SLIPPAGE_BPS=0`, `MULTILEG_ETH_PRICE=1900`,
  `MULTILEG_GAS_UNITS=2000000`, `MULTILEG_BASE_FEE_GWEI=1.5`,
  priority `1 gwei`, bribe share `0.5`, margin `0.5 USDC`, pre-target `12s`,
  and stop-before `0.5s`.

## 2026-06-16 23:48 SGT - Multi-Leg Coarse/Refine + Strict Gate Live Restart

- Implemented the next multi-leg live-submit iteration:
  - `scripts/multileg_block_timed_hot_loop.py` now supports
    `MULTILEG_NATIVE_FIRST_REFINE_ENABLED=1` for fixed-USDC-grid `NU` scans:
    first run a coarse grid, then if any coarse candidate is detector-positive,
    run two local refine sizes at `best_size +/- MULTILEG_NATIVE_FIRST_REFINE_STEP_USDC`,
    and submit only the best positive candidate from coarse + refine.
  - `scripts/multileg_private_submit_once.py` now defaults
    `--min-profit-usdc` to `MULTILEG_MIN_PROFIT_USDC`, falling back to
    `MULTILEG_ANCHORED_MARGIN_USDC`, so the intended `0.5 USDC` margin is no
    longer masked by the old `5 USDC` submit default.
  - The submit path now has `MULTILEG_STRICT_PROFIT_GATE=1`: after the first
    successful mainnet `eth_call + estimate_gas`, it computes
    `estimated_gas_usdc + planned_builder_payment_usdc + margin_usdc`, raises
    the primary profit token `minProfitDelta` to that value, reruns `eth_call`,
    and only signs/submits if the stricter second call passes.
  - Added unit coverage for strict minProfitDelta raising and gas-cost
    conversion.
- Verification:
  - `python3 -m py_compile scripts/multileg_block_timed_hot_loop.py scripts/multileg_private_submit_once.py executor/multileg_morpho_native_executor.py`
  - `/Users/wangjiashu/quant_env/bin/python -m unittest tests.test_multileg_morpho_native_executor tests.test_multileg_private_submit_once`
  - `/Users/wangjiashu/quant_env/bin/python -m unittest tests.test_multileg_morpho_native_detector tests.test_okx_client`
- Restarted `multileg_hot_live_submit` only. Callback router and Morpho Native
  UniV3 WETH/USDC live processes were left running.
- New live configuration:
  `NU` only, coarse grid `150000,200000,250000`, refine step `25000`,
  OKX lanes `p1,p2,p3`, parallel batch size `3`, RFQ enabled, Euler denied,
  OKX `/swap` slippage `50bps`, detector floor slippage `0bps`,
  `MULTILEG_ETH_PRICE=1900`, `MULTILEG_GAS_UNITS=2000000`,
  `MULTILEG_BASE_FEE_GWEI=1.5`, priority `1 gwei`, bribe share `0.60`,
  margin/min-profit `0.5 USDC`, strict profit gate enabled, pre-target `12s`,
  stop-before `0.5s`, quote age `24000ms`.
- Confirmed startup log:
  `logs/multileg_hot_live_submit_native_first_nu_refine_150k_200k_250k_step25k_okx3p_parallel3_strictgate_bribe60_okxslip50_detfloor0_gas2m_base15_eth1900_prio1_stop05_20260616_234711.log`.
  Initial observed rounds completed the three coarse candidates in about
  `1.7-1.9s` with `status=none`; no refine or submit had triggered in the
  first checked sample.

## 2026-06-17 09:45 SGT - Multi-Leg Overnight Result Check

- Checked multi-leg hot-live data from 2026-06-16 23:00 SGT through the
  morning of 2026-06-17, using the stopped 22:25 fixed-grid log plus the active
  23:47 coarse/refine strict-gate log.
- Fixed-grid window before the 23:18 stop:
  - `6` detector-positive rows across targets `25330698` and `25330855`.
  - The target `25330855` `NU_grid_100000` candidate had detector
    `net_profit_usdc=9.4859`, passed final `eth_call`, submitted via bloXroute,
    Titan, Beaver, and Flashbots, and local summary/log marked it
    `included=True`.
  - Included tx:
    `0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`.
- Active 23:47 coarse/refine strict-gate run:
  - `7` detector-positive rows: two on target `25332043` and five on target
    `25332052` including refine sizes.
  - Best detector net was `20.977134 USDC` at `NU_grid_150000`.
  - Both attempted positive candidates were refused before signing/submission
    by final mainnet `eth_call` with `BalanceCheckFailed`-selector payload
    `0x1abb4fbd`; no private bundle was submitted by the strict-gate run.
  - Current active log tail still shows `status=none` scans. Recent operational
    noise includes OKX/HTTP `429` occurrences and intermittent BlockPI DNS /
    timeout `block_poll_error`; the process remained alive and resumed block
    observations afterward.

## 2026-06-17 11:50 SGT - Multi-Leg Coarse Grid Expanded And Detector Priority Set To Zero

- Restarted only `multileg_hot_live_submit`; callback router and Morpho Native
  UniV3 WETH/USDC live processes were left running.
- New active multi-leg configuration:
  - `NU` only.
  - Coarse fixed-USDC grid:
    `50000,100000,150000,200000,250000`.
  - Refine remains enabled and still runs only after a coarse detector-positive
    sample, using `best_size +/- 25000`.
  - OKX lanes `p1,p2,p3`, parallel batch size `3`, RFQ enabled, Euler denied.
  - Detector gas model now uses `MULTILEG_PRIORITY_GWEI=0` while live/private
    submit still uses `MULTILEG_PRIORITY_FEE_GWEI=1`.
  - Other controls preserved: `MULTILEG_ETH_PRICE=1900`,
    `MULTILEG_GAS_UNITS=2000000`, `MULTILEG_BASE_FEE_GWEI=1.5`,
    `MULTILEG_BRIBE_SHARE=0.60`, margin/min-profit `0.5 USDC`,
    OKX `/swap` slippage `50bps`, detector floor slippage `0bps`, pre-target
    `12s`, stop-before `0.5s`, strict profit gate enabled.
- Confirmed startup log:
  `logs/multileg_hot_live_submit_native_first_nu_refine_50k_100k_150k_200k_250k_step25k_okx3p_parallel3_strictgate_bribe60_okxslip50_detfloor0_gas2m_base15_eth1900_detprio0_submitprio1_stop05_20260617_114934.log`.
  Initial observed rounds completed the five coarse candidates in two batches
  with `status=none`.

## 2026-06-17 11:55 SGT - Multi-Leg Bribe Share Raised To 80%

- Restarted only `multileg_hot_live_submit`; callback router and Morpho Native
  UniV3 WETH/USDC live processes were left running.
- Changed `MULTILEG_BRIBE_SHARE` from `0.60` to `0.80`.
- Preserved the rest of the current multi-leg live setup:
  `NU` only, coarse grid `50000,100000,150000,200000,250000`, refine
  `best_size +/- 25000`, OKX lanes `p1,p2,p3`, parallel batch size `3`, RFQ
  enabled, Euler denied, detector priority `0 gwei`, submit priority `1 gwei`,
  `MULTILEG_ETH_PRICE=1900`, `MULTILEG_GAS_UNITS=2000000`,
  `MULTILEG_BASE_FEE_GWEI=1.5`, margin/min-profit `0.5 USDC`,
  OKX `/swap` slippage `50bps`, detector floor slippage `0bps`, pre-target
  `12s`, stop-before `0.5s`, and strict profit gate enabled.
- Confirmed startup log:
  `logs/multileg_hot_live_submit_native_first_nu_refine_50k_100k_150k_200k_250k_step25k_okx3p_parallel3_strictgate_bribe80_okxslip50_detfloor0_gas2m_base15_eth1900_detprio0_submitprio1_stop05_20260617_115407.log`.
  Initial observed rounds completed the five coarse candidates in two batches;
  first checked rows were `status=none`.

## 2026-06-17 10:35 SGT - Multi-Leg Included Tx Actual Wallet Net

- Reconciled included tx
  `0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`
  from public RPC receipt data instead of detector net.
- Receipt facts: block `25330855`, status `1`, gas used `2,343,274`,
  effective gas price `1.506544605 gwei`.
- Wallet/token result: USDC transfer logs show
  `+6.278888 USDC` to profit receiver / executor wallet
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`.
- ETH costs paid by the same wallet: gas `0.00353024680273677 ETH` plus
  explicit builder payment / tx value `0.004992578947368422 ETH`, total
  `0.008522825750105192 ETH`.
- Realized economic result is therefore token-positive but USD-negative once
  ETH costs are included. At an ETH mark around `1792.59 USDC`, net is about
  `-8.9990 USDC`; at the strategy's internal `ETH=1900` model, net is about
  `-9.9145 USDC`.
- Durable lesson: the pre-strict fixed-grid submit path allowed inclusion while
  BalanceCheck did not fully gate gas plus builder payment. The 23:48 strict
  two-pass gate was added specifically to prevent this accounting miss.

## 2026-06-17 10:48 SGT - Multi-Leg Included Tx Leg-Level Reconciliation

- For included tx
  `0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`,
  compared saved detector/submit artifacts with public RPC receipt logs.
- Final pre-submit `eth_call` summary: `ok=true`, return `0x`,
  `estimate_gas=3,002,147`; receipt gas used was `2,343,274`.
- Native leg (`USDC -> WETH`) was not the slippage source. Saved executable
  Native amount out was `56.19970860136214 WETH`, and receipt logs show
  `56.19970860136214 WETH` transferred from Native CreditVault to the
  multi-leg contract.
- OKX/DexAggregator leg (`WETH -> USDC`) was the main route slippage source.
  Saved OKX quote/executable amount out was `100,028.471766 USDC`; receipt
  logs show actual `100,006.278888 USDC` returned to the contract, lower by
  `22.192878 USDC` (`~2.2187 bps`).
- Native firm quote hold timing from local hot-loop evidence: target block
  `25330855` had timestamp `2026-06-16 23:03:23 +08`; the scan finished with
  `ms_until_target=8861`, and batch start had `ms_until_target=10304`. Because
  `firm_quote_age_ms=0` at detector save, the Native quote was held roughly
  `8.9-10.3s` before the target block timestamp. The quote still had about
  `81s` until its saved expiry at target execution.
- Submit timing: private submit started at `23:03:15.110 +08`; target block
  timestamp was `23:03:23 +08` (`~7.89s` later), and the local
  bloXroute-included log appeared at `23:03:25.051 +08` (`~9.94s` after submit
  start).

## 2026-06-17 10:58 SGT - Multi-Leg Included Tx debug_traceCall Results

- Generated included-tx trace inputs/results for
  `0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`:
  `diagnostics/multileg_missed_traces/multileg_included_trace_input_20260617_target25330855_369f8d2c.json`,
  `diagnostics/multileg_missed_traces/multileg_included_trace_result_20260617_target25330855_369f8d2c.json`,
  and actual transaction trace
  `diagnostics/multileg_missed_traces/multileg_included_trace_transaction_20260617_target25330855_369f8d2c.json`.
- `debug_traceCall` at target-1 block `25330854` succeeded with no root errors.
  Native output matched expected exactly (`56.19970860136214 WETH`); OKX output
  was `100,028.224210 USDC` versus expected `100,028.471766 USDC`, short
  `0.247556 USDC`.
- `debug_traceCall` at target block `25330855` post-state reverted before any
  transfers. The revert path was inside the Native router / underlying Native
  quote contract with selector `0x1f6d5aef`, consistent with replaying after
  the actual included transaction had already consumed/changed the firm-quote
  state. This target post-state trace is not the same as top-of-block execution.
- `debug_traceTransaction` for the actual included tx succeeded and matches the
  receipt-level reconciliation: Native output matched expected exactly, while
  OKX returned `100,006.278888 USDC`, short `22.192878 USDC`.

## 2026-06-17 13:35 SGT - Multi-Leg First eth_call Shortfall Attribution

- Reviewed the current strict-gate private-submit path and recent positive
  `NU` submit summaries. The first `eth_call` is `w3.eth.call(..., "latest")`
  and runs before gas/bribe strict BalanceCheck tightening; if it fails, no
  `estimate_gas` or second strict `eth_call` is reached.
- The latest positive sample
  `diagnostics/multileg_hot_block_submit_20260617_130813_NU_grid_100000_summary.json`
  failed this first `eth_call` with `BalanceCheckFailed` on USDC: current
  `99,925.049976 USDC`, required `100,000.500000 USDC`, short
  `75.450024 USDC`.
- Saved OKX/DexAggregator quote for that sample was
  `55.73936458127192 WETH -> 100,008.510741 USDC`, while latest-state
  execution inside `eth_call` left only `99,925.049976 USDC`; the drift was
  about `83.460765 USDC` (`~8.35 bps` of notional). This is not a gas/bribe
  issue; it is OKX quoted/executable route output diverging from latest-state
  execution.
- Checked the last 10 positive submit-attempt JSONLs. The saved OKX route
  metadata includes protocols, quoted/executable amounts, route gas estimate,
  router/spender, RFQ flag, and denylist hits, but no `blockNumber`, `height`,
  or timestamp field from OKX. Therefore the claim that OKX routes are priced
  from three blocks earlier is not directly provable from current saved
  metadata; proving it requires logging local latest block before/after each
  OKX request and before `eth_call`, or an OKX response/header field if one is
  later exposed.

## 2026-06-17 15:13 SGT - Multi-Leg Dynamic OKX Gas Model And One-Call Strict Gate

- Updated the multi-leg detector/executor path so detector gas accounting can
  use OKX `/swap` route gas as the live screen input instead of a fixed
  `2,000,000` gas unit model. The enabled live model is
  `gas_units = 1.3 * OKX swap gas_estimate`, with latest block `baseFeePerGas`,
  `priorityFee=1 gwei`, and ETH price from Native WETH/USDC mid when
  available (`MULTILEG_ETH_PRICE=1900` remains only a fallback).
- Correct cost formula is
  `gas_units * (latest_base_fee_gwei + priority_fee_gwei) * 1e-9 * ETH_USDC`.
  The user shorthand "`1 + latest basefee`" is interpreted as
  `1 gwei priority + latest base fee`; not as a dimensionless multiplier.
- Added candidate-carried gas metadata (`base_fee_gwei`, `eth_price_usdc`,
  `gas_model_source`) and changed the live submit script to support
  `MULTILEG_STRICT_PROFIT_GATE_MODE=candidate`: the saved detector candidate's
  gas/bribe/margin cost is inserted into `minProfitDelta` before the single
  final mainnet `eth_call`, avoiding the previous two-pass
  `eth_call -> estimateGas -> rebuild -> eth_call` flow.
- Restarted only `multileg_hot_live_submit` at `15:08:29 +08` with label
  `multileg_hot_live_submit_native_first_nu_refine_50k_100k_150k_200k_250k_step25k_okx3p_parallel3_candidate1call_bribe80_okxgas13_latestbase_nativeeth_okxslip50_detfloor0_submitprio1_stop05_20260617_150829`.
  Active NU grid remains `50k,100k,150k,200k,250k` with `best +/-25k` refine,
  OKX project lanes `p1,p2,p3`, Euler denylist, RFQ enabled,
  `MULTILEG_AGG_SLIPPAGE_BPS=50`, detector floor slippage `0`,
  bribe share `80%`, margin `0.5 USDC`, and submit priority `1 gwei`.
- First checked post-restart rounds produced no detector-positive candidate and
  no private-submit summary, so there was no new traceCall to inspect. Other
  live strategies were not restarted or modified.

## 2026-06-17 15:21 SGT - Multi-Leg OKX Post-Block Delay Added

- User reported OKX support's guidance that OKX route data has about `200ms`
  block-data latency. To avoid requesting OKX `/swap` inside the first
  `~200ms` after a newly observed Ethereum block and potentially receiving
  previous-block route data, added
  `MULTILEG_POST_OBSERVED_BLOCK_DELAY_SECONDS` to
  `scripts/multileg_block_timed_hot_loop.py`.
- The hot loop now computes `effective_start_at = max(start_at,
  local_seen + delay)` after observing a new block, and serial/parallel
  candidate cadence starts from this effective delayed start. Startup and
  per-block logs now print `post_observed_block_delay_s` and
  `effective_start_in_ms` for verification.
- Restarted only `multileg_hot_live_submit` at `15:20:40 +08` with
  `MULTILEG_POST_OBSERVED_BLOCK_DELAY_SECONDS=0.4`. Other multi-leg controls
  were preserved: `NU` only, grid `50k,100k,150k,200k,250k`, refine
  `best +/-25k`, OKX lanes `p1,p2,p3`, bribe share `80%`, candidate-mode
  strict profit gate, dynamic OKX gas model, submit priority `1 gwei`, OKX
  slippage `50bps`, detector floor `0`, and stop-before `0.5s`.
- New log confirmed `post_observed_block_delay_s=0.400` and per-block
  `effective_start_in_ms=400`. First checked post-restart rounds produced
  `status=none` and no private-submit summary. Callback router and
  Morpho-Native-UniV3 live processes were not modified.

## 2026-06-17 16:27 SGT - Multi-Leg OKX No-Native Slippage Probe

- Ran a one-off diagnostic probe for the multi-leg NU path without stopping or
  modifying the active live process. The probe temporarily forced full JSONL
  capture in an isolated temp directory, filtered out any OKX route containing
  Native markers, traced samples with `debug_traceCall`, then deleted the temp
  calldata directories and temporary script.
- With the current RFQ-enabled OKX setting, the first probe found `80/80`
  generated candidates disabled as `aggregator_route_contains_native`
  (`calldata:0x5d1a...`, NativeRouter V3 `0xa540...`, `dexName:Native`), so
  there were no qualifying no-Native calldata samples under that exact setting.
- For the requested no-Native condition, reran the one-off probe with
  `OKX_DISABLE_RFQ=true` only inside the diagnostic process. It collected `15`
  no-Native OKX executable calldata samples across sizes
  `50k,100k,150k,200k,250k USDC`. Protocols included Uniswap V3/V4,
  PancakeSwap V3, Curve V2, Fluid, Maverick V2, DODO/DODO V2, Cypher V4, and
  LitePSM; none contained Native after filtering.
- The no-Native samples all reverted at the contract's USDC repay/balance gate
  because they were economically negative, but the `0x1abb4fbd` revert payload
  exposed final USDC balance. Comparing that parsed final USDC to OKX quoted
  output showed `14/15` exact matches and one sample at `-0.090600 USDC`
  (`-0.004535 bps`). Median quoted-vs-actual difference was `0 bps`; mean was
  about `-0.000302 bps`.
- Conclusion: this no-Native sample did **not** reproduce a meaningful OKX
  quoted-output versus target-state actual-output drift. The failures were
  normal economic underfill versus flash repay (`~8.77-14.39 bps` short), not
  OKX calldata slippage. The temporary calldata and experimental script were
  removed after analysis.

## 2026-06-17 15:29 SGT - Multi-Leg Strict Gate Corrected Back To Two eth_calls

- Corrected an implementation misunderstanding from the 15:08 change. The
  intended live submit path is still two mainnet `eth_call` passes:
  1. build candidate params and apply a candidate-stage gas/bribe/margin gate
     from the detector's dynamic OKX gas model;
  2. run the first `eth_call` / `estimate_gas`;
  3. rebuild from the original base params, apply a stricter
     `estimateGas + planned builder payment + margin` gate, and require a
     second `eth_call` before signing/private submit.
- Added `MULTILEG_STRICT_PROFIT_GATE_MODE=candidate_then_estimate` to
  `scripts/multileg_private_submit_once.py`. This keeps the first gate from
  being loose while ensuring the second gate uses the actual `estimate_gas`
  result instead of the candidate gas model. The second pass rebuilds from a
  deep copy of the base params so the candidate pre-gate does not accidentally
  become a permanent `max(candidate, estimateGas)` floor.
- Restarted only `multileg_hot_live_submit` at `15:28:20 +08` with
  `MULTILEG_STRICT_PROFIT_GATE_MODE=candidate_then_estimate`; all other
  controls from the OKX-delay run were preserved, including
  `MULTILEG_POST_OBSERVED_BLOCK_DELAY_SECONDS=0.4`, `NU` grid
  `50k,100k,150k,200k,250k`, refine `best +/-25k`, OKX lanes `p1,p2,p3`,
  dynamic OKX gas model, bribe share `80%`, margin `0.5 USDC`, OKX slippage
  `50bps`, detector floor `0`, and submit priority `1 gwei`.
- First checked post-restart rounds produced `status=none` and no private
  submit. Callback router and Morpho-Native-UniV3 live processes were not
  modified.

## 2026-06-17 17:36 SGT - Self-Developed Router Shadow Prototype With Firm Quote

- Added a shadow-only self-developed router prototype for the multi-leg
  Native-first `NU` idea. New files:
  `optimizer/multileg_self_developed_router.py`,
  `scripts/multileg_self_developed_router_shadow.py`, and
  `tests/test_multileg_self_developed_router.py`. This does not edit
  `claude_okx_like_router/`, does not deploy a contract, and does not stop,
  restart, or attach to any live submit process.
- The first router scope is deliberately narrow: three direct Uni V3
  `USDC/WETH` pools plus three Uni V3 `DAI/WETH` pools normalized through
  LitePSM `DAI -> USDC` as virtual WETH->USDC pools. The allocator uses the
  existing V3 tick-walking primitives with a self-developed mixed-decimal
  chunk allocator, default `0.1 WETH` chunks, and the WETH grid
  `0.2,1,5,10,15,20,25,30,40,50,60,70,80,90,100` followed by
  `REFINE_MAX_POINTS=20` on the more promising side of the coarse best.
- Ran targeted tests:
  `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_self_developed_router` (`3/3` passed). Coverage checks
  virtual DAI/PSM participation in a split, refine side selection, and firm
  quote repricing from actual Native `amountOut`.
- Ran one shadow scan with Native firm quote enabled:
  `scripts/multileg_self_developed_router_shadow.py --firm-quote`. Best scanned
  point was `0.2 WETH`: Native orderbook estimated `354.466112 USDC` in,
  self-developed router estimated `354.279636 USDC` out, so
  `profit_no_gas=-0.186476 USDC`. Native firm quote confirmed
  `354.466112 USDC -> 0.200033514 WETH`; repricing the actual WETH through the
  router produced `354.339002 USDC`, so `profit_no_gas=-0.127110 USDC`. The
  firm-quote allocation was mostly direct Uni V3 `USDC/WETH 0.01%`, with a
  small tail through `DAI/WETH 0.05% -> LitePSM`, demonstrating that the
  virtual DAI/PSM route can participate at the margin.
- Diagnostics written:
  `diagnostics/multileg_self_developed_router_shadow_firmquote_20260617_173539.json`
  and
  `diagnostics/multileg_self_developed_router_shadow_firmquote_20260617_173539.csv`.
  Current conclusion from this single sample: the self-developed router
  scaffold is operational, but the sampled market was negative before gas and
  bribe, so it is not a live-submit candidate.

## 2026-06-17 22:46 SGT - Contract USDC Consolidation Split To Owner And Executor ETH

- Paused the two owner-nonce live sessions (`callback_router_live_pre55` and
  `morpho_native_univ3_weth_usdc_live`) before public owner-wallet
  transactions. The independent `multileg_hot_live_submit` session was left
  running.
- Withdrew/rescued `55.094346 USDC` from callback router
  `0x5017377b172462c53f135e8A59DF45b19Fc94618` and `10.478745 USDC` from
  Morpho UniV3 `0xffcCBa7649FbAe29C1E1AD3d4d0F3e6C2F75904d` to owner
  `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45`.
- Split the withdrawn USDC as requested: swapped `35.070000 USDC` to WETH and
  unwrapped it for the owner, producing `0.019963516542949926 ETH`; swapped the
  remaining callback-router `20.024346 USDC` plus all Morpho `10.478745 USDC`
  to WETH, unwrapped it, and transferred `0.017365675066666678 ETH` to
  executor/profit wallet `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`.
- Post-operation mainnet balances checked via the configured RPC: owner
  `0.057115960809366405 ETH`, executor/profit
  `0.090775597636093099 ETH`; callback router and Morpho UniV3 USDC balances
  both `0`.
- Restarted `callback_router_live_pre55` and
  `morpho_native_univ3_weth_usdc_live` at `22:46:38 +08` with their prior live
  parameters. Verified callback router, Morpho UniV3, and multi-leg live
  sessions were all running afterward.
- Generated a lifetime chain-event profit report at
  `reports/contract_lifetime_profit_actual_net_v3_20260617.csv`. The report
  uses actual included contract events for gross profit, transaction receipt
  `gasUsed * effectiveGasPrice` for gas, transaction `value` for actual
  coinbase bribe on these ERC20 Native paths, and the historical Uniswap V3
  WETH/USDC price at each block to value ETH costs in USDC/USDT terms. Current
  totals: callback router `17` included events, realized stable net about
  `48.015953 USD`; Morpho UniV3 `8` included events, realized stable net about
  `25.922106 USD`.

## 2026-06-17 23:44 SGT - 6/18 Cross-Strategy Included Realized-Profit Report

- Built a user-requested cross-strategy included-arbitrage report from the
  explicit tx hash list covering five strategies: single-pool callback,
  callback router with Curve contract, callback router, Morpho + Native +
  UniV3, and Multi-leg Morpho Native.
- Added read-only audit script
  `scripts/audit_included_6_18_report.py`. It reads local Foundry ABIs,
  configured mainnet RPC receipts/blocks, local CSV/diagnostic metadata, and
  the historical Uni V3 WETH/USDC 0.05% price at each tx block. It does not
  touch live processes.
- Report outputs:
  `reports/included_6_18_realized_profit_report.md`,
  `reports/included_6_18_realized_profit_report.csv`, and
  `reports/included_6_18_realized_profit_report.json`.
- Uniform realized-profit convention: gross profit from successful contract
  events or swept basket; gas from receipt `gasUsed * effectiveGasPrice`;
  direct bribe from `tx.value` or `BuilderPayment`; ETH costs converted to USD
  using the transaction block's historical WETH/USDC price; USDC/USDT/DAI
  treated as USD.
- Totals from the supplied 31 tx hashes: `31` arbitrages, gross
  `272.345085 USD`, net `68.214284 USD`, total Native WETH size
  `529.815074 WETH`, with `49` Native buy-WETH legs and `0` Native sell-WETH
  legs.
- Strategy net totals: single-pool callback `-8.881138 USD`, Curve-router
  callback `0.728120 USD`, callback router `59.335334 USD`, Morpho + Native +
  UniV3 `25.922106 USD`, and Multi-leg Morpho Native `-8.890138 USD`.
- Appended the table report to Notion page
  `https://app.notion.com/p/382901a51658805b8d53e7aeb23acdb6`.

## 2026-06-17 23:55 SGT - Project Cleanup Of Stale Processes And Old Logs

- Stopped stale non-submit `dry_run.py --no-eval` process `PID 19285`, which
  had been running since 2026-05-26 and was not part of the current tmux live
  watchdog set.
- Stopped old Jupyter `ipykernel_launcher` processes from 2026-05-21 and
  2026-05-22 after user confirmation.
- Deleted `dry_run.py` generated archive logs/symlink:
  `archive/dry_run_latest.log`, `archive/dry_run_20260528_135633.log`, and
  `archive/dry_run_20260527_213058.log`.
- Removed project-level cache/junk files: known `.DS_Store` files, source-tree
  `__pycache__` directories, `*.pyc` files, and stale `*.pid` files outside
  live/history-heavy directories and outside `claude_okx_like_router/`.
- Deleted four old large historical logs while preserving current 2026-06-17
  live logs:
  `logs/callback_live_live_quote01_bribe95_fb_beaver_blxr_parallel_pre7_besttarget_parallelsim_quote10s_restart_20260531_211629.log`,
  `logs/flashloan_live_submit_quote01_bribe95_20260531_211645.log`,
  `logs/morpho_native_univ3_weth_usdc_live_pre6_bribe60_skipsim_variants_1_09_08_06_fullrefresh120_20260612_140509.log`,
  and
  `logs/multileg_hot_live_submit_native_first_nu_fixedgrid_50k_100k_150k_200k_250k_300k_400k_450k_500k_okx3p_parallel3_okxslip50_detfloor0_prio1_stop05_20260615_161308.log`.
- Verified after cleanup that the three current live tmux sessions remain
  running: `callback_router_live_pre55`,
  `morpho_native_univ3_weth_usdc_live`, and `multileg_hot_live_submit`.

## 2026-06-18 00:08 SGT - Self-Developed Router Contract, Executor, And Shadow Loop

- Added isolated self-developed router execution contract
  `contracts/src/MultiLegSelfDevelopedRouterArb.sol` for the first narrow
  Native-first `NU` scope: Morpho USDC flash liquidity -> Native firm quote
  `USDC -> WETH` -> split WETH across direct Uni V3 `USDC/WETH` legs and Uni
  V3 `DAI/WETH` legs normalized through LitePSM `DAI -> USDC`. The contract
  uses allowlisted Native router / Uni pools, Uniswap V3 callback repayment,
  LitePSM `buyGem`, direct coinbase bribe cap, and final USDC
  `BalanceCheckFailed(actual, required)` with
  `required = startUsdc + flashAmount + minProfitDelta`. USDC profit is swept
  to the supplied profit receiver.
- Added deploy script
  `contracts/script/DeployMultiLegSelfDevelopedRouterArb.s.sol`. It seeds the
  six v1 Uni V3 pools, the currently observed Native firm-quote router
  `0xa540ec8C73322200d68E1B86c471A5C850854f22`, and authorizes
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8` as executor/profit wallet.
  No mainnet deployment was broadcast in this step.
- Added Python executor
  `executor/multileg_self_developed_router_executor.py`. It encodes the new
  contract params, carries router `zero_for_one` per leg, screens gas with
  `latest_base_fee * 1.01 + 1 gwei`, defaults bribe share to `70%`, and builds
  strict `minProfitDelta = gas_cost + planned_bribe + min_live_profit`.
  After an `estimate_gas` pass it can rebuild params with
  `estimate_gas * SELF_DEVELOPED_ROUTER_GAS_MULTIPLIER` before the second
  required `eth_call`.
- Added one-shot gate script
  `scripts/multileg_self_developed_router_submit_once.py` and block-timed
  shadow loop `scripts/multileg_self_developed_router_shadow_loop.py`. The loop
  starts scans about `7s` before the target block, does light pool refreshes
  each round, full tick refresh every `120s`, and fetches Native firm quotes
  only when the no-gas scan is positive. Default is shadow-only; live submit
  still requires a deployed contract plus explicit
  `SELF_DEVELOPED_ROUTER_I_UNDERSTAND_LIVE=1` and
  `SELF_DEVELOPED_ROUTER_ENABLE_PRIVATE_SUBMIT=1`.
- Tests run:
  `forge test --match-contract MultiLegSelfDevelopedRouterArbTest -vv`
  passed `5/5`; `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_self_developed_router
  tests.test_multileg_self_developed_router_executor` passed `5/5`; Python
  `py_compile` passed for the self-developed optimizer/executor/scripts.
- Ran one shadow-only one-shot. Summary
  `diagnostics/multileg_selfdev_submit_once_shadow_20260618_000506.json`
  finished `status=not_profitable_after_screen_gas_bribe_margin`,
  elapsed `6410ms`. Best scan was `0.2 WETH`, no-gas best
  `-0.359704 USDC`; firm quote repricing produced gross
  `-0.335496 USDC`, planned gas `2.427119 USDC`, bribe `0`, and
  strict min delta `2.927119 USDC`.
- Started independent tmux session `multileg_selfdev_router_shadow` with
  `--no-live-submit`, `SELF_DEVELOPED_ROUTER_PRE_TARGET_SECONDS=7`,
  `SELF_DEVELOPED_ROUTER_FULL_REFRESH_SECONDS=120`,
  `SELF_DEVELOPED_ROUTER_FIRM_QUOTE_MIN_PROFIT_USDC=0`,
  and `SELF_DEVELOPED_ROUTER_BRIBE_SHARE=0.70`. Log:
  `logs/multileg_selfdev_router_shadow_20260618_000754.log`. First checked
  light-refresh rounds took about `912-984ms`, best no-gas profits were
  negative (`-0.128227`, `-0.085822`), so no firm quote occurred. A later
  checked round for target `25338364` had no-gas best `+0.116446 USDC`, fetched
  a Native firm quote, then correctly stopped with
  `status=not_profitable_after_screen_gas_bribe_margin`: firm-quote gross
  `+0.058850 USDC`, planned gas `2.306694 USDC`, bribe `0`, strict min delta
  `2.806695 USDC`. No submit occurred.

## 2026-06-18 07:35 +08 - Multi-leg Contract Included Tx Profit Check

- Investigated contract `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`.
- Strict Singapore calendar day `2026-06-17` block scan
  (`25331139-25338322`) found no successful logs from this contract. Local
  submit summaries on that day contained three `missed` tx hashes, none of
  which had receipts on RPC.
- Found one included multi-leg tx involving the contract at UTC
  `2026-06-17T19:46:11` / Singapore `2026-06-18 03:46:11`:
  `0x13bdc79458d09369466bbe8c39f1dcce8e04f551a438036779e15809e538d123`,
  block `25339450`, status `1`.
- Realized result from receipt/events: swept `19.970768 USDC` to the profit
  wallet; direct builder payment `0.007253127213805997 ETH`; receipt gas
  `1,907,389` at `1.302301074 gwei`, gas fee
  `0.002483994743235786 ETH`. Total ETH cost paid by the submitting wallet was
  `0.009737121957041783 ETH`.
- Approx wallet-level net: `+3.033229 USDC` using ETH/USD `1739.481` from the
  block-near WETH price; about `+2.93` to `+3.03 USDC` for ETH/USD
  `1750-1739`.
- Existing included report row for this contract
  `0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`
  remains a separate earlier tx at Singapore `2026-06-16 23:03:23`, net about
  `-8.890138 USD`.
- Evidence:
  `diagnostics/multileg_included_tx_0x13bd_profit_analysis.json` and
  `diagnostics/multileg_contract_0x5249_events_20260617.json`.

## 2026-06-18 07:45 +08 - Multi-leg Larger Included Tx Profit Check

- Investigated included tx
  `0x0554809a5018ede40b20c165b0a8f1ccd228eec36b73bb0d29319ddcb13da455`
  for contract `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`.
- Local submit summary:
  `diagnostics/multileg_hot_block_submit_20260618_020102_NU_grid_100000_summary.json`
  shows target block `25338926`, label `NU_grid_100000`, detector net
  `+33.0582 USDC`, strict two-pass `eth_call` passed, and the bundle was
  included via bloXroute, Flashbots, Beaver, and Titan relay reporting.
- Chain receipt/events: status `1`, block `25338926`, Singapore
  `2026-06-18 02:01:11`; swept `171.000750 USDC` to the profit wallet; direct
  builder payment `0.074964082546179296 ETH` to
  `0xdadb0d80178819f2319190d340ce9a924f783711`; gas `2,488,235` at
  `1.158273129 gwei`, gas fee `0.002882055739137315 ETH`.
- Total ETH cost was `0.077846138285316611 ETH`. Using the executor's recorded
  ETH price `1763.94742 USDC/ETH`, wallet-level net was about
  `+33.684255 USDC`; using `1771.3 USDC/ETH`, net was about `+33.111885 USDC`.
- Evidence:
  `diagnostics/multileg_included_tx_0x0554_profit_analysis.json`.

## 2026-06-18 07:55 +08 - Included Native/OKX Quote-vs-Actual Check

- Compared quoted versus actual leg outputs for the two included
  `MultiLegMorphoNativeArb` txs:
  `0x0554809a5018ede40b20c165b0a8f1ccd228eec36b73bb0d29319ddcb13da455`
  and
  `0x13bdc79458d09369466bbe8c39f1dcce8e04f551a438036779e15809e538d123`.
- `0x0554...`, `NU_grid_100000`: Native quote and actual were both
  `56.61625530653649 WETH`; OKX quoted/executable/actual were all
  `100171.000750 USDC`.
- `0x13bd...`, `NU_grid_75000`: Native quote and actual were both
  `43.31965408623921 WETH`; OKX quoted/executable was `75019.971517 USDC`,
  actual was `75019.970768 USDC`, a difference of `-0.000749 USDC`
  (`-0.00009984 bps`).
- Note: the older auxiliary `native.extra.weth_out` value in the second
  candidate was stale relative to `amount_out_raw`; chain actual matched
  `amount_out_raw`, which is the value used for execution.
- Evidence:
  `diagnostics/multileg_included_0x0554_0x13bd_leg_quote_vs_actual.json`.

## 2026-06-18 08:10 +08 - Post-0.4s Delay Positive Target-1 Quote-vs-Actual Check

- Scope: positive `NU` multi-leg OKX candidates after the 2026-06-17 15:20
  +08 hot-loop restart that added
  `MULTILEG_POST_OBSERVED_BLOCK_DELAY_SECONDS=0.4`.
- Found `46` positive submit summaries. `12` had a target block / tx hash and
  could be checked with target-1 `debug_traceCall`; `34` were refused before a
  target/call object was persisted, so they cannot be honestly labeled
  target-1 trace samples without reconstructing target timing from logs.
- Of the `12` traceable positives, `9` target-1 traces succeeded. In those
  `9` successful traces, Native `USDC -> WETH` actual output matched quoted
  output exactly in every case (`0 bps` deviation).
- OKX `WETH -> USDC` target-1 deviations among the `9` successful traces:
  seven were exact or effectively exact, one missed sample was
  `-5.610514 USDC` / `-0.560840682 bps`, one included sample was
  `-0.000750 USDC` / `-0.000099973 bps`, and one missed sample was
  `-0.000001 USDC`.
- Three target-1 traces failed before leg execution with RPC insufficient-funds
  errors for `gas * price + tx.value`; their zero leg actuals are not slippage
  observations.
- Evidence:
  `diagnostics/multileg_post_delay04_positive_target_minus1_quote_vs_actual.json`
  and
  `diagnostics/multileg_post_delay04_positive_target_minus1_quote_vs_actual.csv`.

## 2026-06-18 08:30 +08 - All Local Positive Target-1 Route-Only Quote-vs-Actual Check

- Corrected the previous submit-summary-only scope after user review. New
  scope is every hot-loop log line with
  `native_first_scan_done ... status=positive` after the 2026-06-17 15:20 +08
  `0.4s` OKX post-observed-block delay restart, including candidates that did
  not pass final/strict `eth_call`.
- Parsed `155` local positive scan lines from the active multi-leg OKX hot-loop
  log and net-matched each line to its saved candidate JSONL. No rejected
  candidate files were included after net matching.
- Ran target-1 route-only `debug_traceCall` for all `155`: Native and OKX
  RouteStep calldata was kept unchanged, while `builderPaymentWei` and
  `minProfitDelta` were set to zero so the trace measures route leg output
  instead of bribe/BalanceCheck gate behavior.
- `115/155` route-only target-1 traces completed. In those completed traces,
  Native `USDC -> WETH` actual output matched quoted output exactly in every
  case (`0 bps` deviation).
- OKX `WETH -> USDC` target-1 actual output among the `115` completed traces
  was often below quoted output: median `-2.091834 USDC`
  (`-0.266736 bps`), average `-8.253116 USDC`
  (`-0.644365 bps`), p10 `-25.156171 USDC`
  (`-1.799340 bps`), and worst `-61.496716 USDC`
  (`-6.145666 bps`). `45/115` were exact; `29/115` were in `1-5 bps`
  absolute OKX deviation; `1/115` was above `5 bps`.
- `40/155` route-only target-1 traces still reverted before a completed
  route-level measurement: `35` with selector `0x1abb4fbd` and `5` with
  `StepCallFailed` selector `0xad4a0872`. Their zero actuals are not treated
  as slippage observations.
- Evidence:
  `diagnostics/multileg_post_delay04_log_positive_file_map_netmatched.json`,
  `diagnostics/multileg_post_delay04_all_log_positive_target_minus1_route_only_quote_vs_actual_netmatched.json`,
  and
  `diagnostics/multileg_post_delay04_all_log_positive_target_minus1_route_only_quote_vs_actual_netmatched.csv`.

## 2026-06-18 08:34 +08 - Executor Wallet USDC Converted to ETH

- Paused the two live sessions using executor/profit wallet
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8` to avoid nonce contention:
  `multileg_hot_live_submit` and `multileg_selfdev_router_live`.
- Confirmed `AGG_PRIVATE_KEY` resolves to the executor/profit wallet and there
  was no pending nonce before the operation (`latest=pending=28`).
- Converted the wallet's full `197.250406 USDC` balance to ETH through
  Uniswap V3 USDC/WETH `0.05%` route, then unwrapped received WETH to native
  ETH in the same wallet. Used `0.5%` minimum-output guard from Quoter V2.
- On-chain txs:
  approve `0x138b6db5c6cbfc266972e492cdd231633079ab7e6d39ba07d45a7ff00862046c`;
  swap `0x9845c2a9add1002da6a71d1496b0629f57199fa4b90d79014eaac8fc15f4a954`;
  unwrap `0xe0a317bec17ea05a31ddb1487bacf174f066ba2e7c82aaaab9dfce6ff911fca6`.
- Result: received `0.112754114369267148 WETH` from the swap and unwrapped it.
  Post-check at block `25340699`: executor/profit wallet balance was
  `0.114964205772177101 ETH`, `0 USDC`, `0 WETH`, with
  `latest=pending nonce=31`.
- Restarted both paused live sessions with the same parameters:
  `multileg_hot_live_submit` and `multileg_selfdev_router_live`; verified both
  tmux sessions, `caffeinate`, and Python processes were running again.

## 2026-06-18 09:00 +08 - 6/18 Notion Included Report Refreshed

- Updated the user-facing Notion page
  `https://app.notion.com/p/382901a51658805b8d53e7aeb23acdb6` with five new
  receipt/event-confirmed included txs:
  callback router
  `0x71debdd7c0dcc6d27599fbca898c98182017cbd1a99015f67941e831a5dec616` and
  `0x2d5be4179825ba09e51598c5cb9564db3c5c79067c5a3ee95ab52d64248a8d1e`;
  Morpho + Native + UniV3
  `0x942d1ea133af5a53f62734a6b2c76df68679a7658579629868e9de5000095055`;
  Multi-leg Morpho Native
  `0x0554809a5018ede40b20c165b0a8f1ccd228eec36b73bb0d29319ddcb13da455` and
  `0x13bdc79458d09369466bbe8c39f1dcce8e04f551a438036779e15809e538d123`.
- Re-ran `scripts/audit_included_6_18_report.py` under the same realized-profit
  convention: gross from chain event/swept basket, gas from actual receipt,
  bribe from `tx.value`/`BuilderPayment`, and historical block WETH/USDC price
  for ETH costs. Output files were refreshed:
  `reports/included_6_18_realized_profit_report.{md,csv,json}`.
- New report totals: `36` arbitrages, gross `512.93 USD`, net `123.44 USD`,
  total WETH size `695.50`, Native buy-WETH legs `57`, Native sell-WETH legs
  `0`. Notion display values were rounded to two decimal places to improve
  readability; CSV/JSON preserve high precision for auditability.

## 2026-06-19 08:06 +08 - Router and Morpho UniV3 Stable Balances Converted to Owner ETH

- Per user request, swept USDC/USDT from callback router contract
  `0x5017377b172462c53f135e8A59DF45b19Fc94618` and Morpho + Native + UniV3
  contract `0xffcCBa7649FbAe29C1E1AD3d4d0F3e6C2F75904d` to owner wallet
  `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45`, then converted the received
  stablecoin balances to ETH.
- Confirmed both contracts' `owner()` values matched the target owner wallet
  before sending transactions. Initial swept balances were `60.185169 USDC`
  and `20.923091 USDT` from the router contract plus `35.610784 USDC` from
  the Morpho UniV3 contract.
- Used the router contract's `withdraw(token)` and the Morpho UniV3 contract's
  `rescueToken(token,to,amount)`. Converted only the owner-wallet stablecoin
  delta received from this sweep through Uniswap V3 into WETH using a `0.5%`
  QuoterV2 minimum-output guard, then unwrapped all received WETH to native
  ETH.
- On-chain txs: router USDC withdraw
  `0x3ce4e7e3a35231692a9e408b364841bdbedb4c4904cfbb5c5a984e1bec93db60`;
  router USDT withdraw
  `0xcc729337028caf2f44cd387dc640f7f8dc6008cd8027755edc800c548353dbea`;
  Morpho USDC rescue
  `0x53da457adc33edfc1b1b63fbf246311e82af4ad46483b63b34818a421cf1b07a`;
  USDC approve
  `0x8cb03cd54de5a7dcb97a1b614e1908afc2c01d2f5e2a36d1b8f2ae888fad4ea3`;
  USDC swap
  `0x4d8b592f9903d930daa8bfdc678e2ba9d43bb4add40ea12342a2b5a569a45bc3`;
  USDT approve
  `0xe071805ca9fa7323b9e44bf4ee3c74f920af012004078d71b3836a44ccf8a237`;
  USDT swap
  `0xa25d75597ac763657e8e02a83498c8c25b63aa1e022d234c7ce82749c4549dca`;
  WETH unwrap
  `0xae040107d063aeaf570dbf260a1b97301bb4d95c661f11d92069625afa1fd7b9`.
- Post-check at block `25347924`: owner wallet held
  `0.080636429078427534 ETH`, `0 USDC`, `0 USDT`, and `0 WETH`; router
  contract held `0 USDC`, `0 USDT`, `0 WETH`; Morpho UniV3 contract held
  `0 USDC`, `0 USDT`, and only `0.000000000000003676 WETH` dust.

## 2026-06-22 00:27 +08 - All Live Watchdogs Stopped

- Confirmed the Native orderbook parsing failure was still active across live
  lines immediately before shutdown:
  `AttributeError: 'str' object has no attribute 'get'` in
  `feeds/native_rfq.py::_parse_orderbook`.
- Per user request, stopped all current live tmux/watchdog sessions:
  `callback_router_live_pre55`, `morpho_native_univ3_weth_usdc_live`,
  `multileg_hot_live_submit`, and `multileg_selfdev_router_live`.
- A post-stop check showed no remaining tmux sessions and no matching live
  Python, `caffeinate`, callback router, Morpho UniV3, multi-leg hot, selfdev
  router, callback curve, or aggregator watchdog processes.
- No strategy parameters or code were changed in this stop operation.

## 2026-06-23 11:31 +08 - DEX/AGG Wallet Funded With BSC BNB

- Per user request, used the DEX/AGG wallet
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8` to bridge `0.035 ETH` from
  Ethereum mainnet to native BNB on BSC via LI.FI / Near route. The wallet had
  no BSC BNB/USDT/USDC/WBNB before the operation, so a same-chain BSC swap was
  impossible without first funding gas.
- Source Ethereum tx:
  `0xee35ba39e65da9b6b5c6af6bfe716c1b8456621c09abc78558c13854c138d03f`;
  source receipt status `1`, block `25374397`, gas used `154856`.
- Target BSC receive tx:
  `0x6d1de18c1e4d172d1102ec6776e6caa2780e278c295859968f412c5395164319`.
  Post-check BSC native balance was `0.102176040299817715 BNB`.

## 2026-07-03 17:35 +08 - BSC SPCXB/USDT Native + OKX Feasibility Check

- Researched the proposed BSC `SPCXB/USDT` Native + OKX arbitrage adaptation.
  Morpho is deployed on BSC at
  `0x01b0Bd309AA75547f7a37Ad7B1219A898E67a83a` and its documented
  `flashLoan` has zero `flashFee`, but a public BSC RPC balance check showed
  only about `70.0072208395081 USDT`, `0 SPCXB`, and `0 WBNB` in the Morpho
  contract at checked block `107804376`, so it is not a meaningful flash
  liquidity source for this pair at the checked state.
- Checked BSC private submission research. BNB Chain uses its own PBS/builder
  flow rather than the Ethereum Flashbots/Titan/Beaver setup; relevant public
  paths include PancakeSwap/48Club/Merkle/BlockRazor private RPCs and builders
  such as bloXroute, JetBuilder, NodeReal, BlockRazor, and Puissant. Builder
  payment and inclusion must be validated separately on BSC before live submit.
- Checked SPCXB token and first-layer trading risk. Token contract is
  `0xbe9d156892e55e7154bcd3cb0fea677f9d3103e1`; BscScan shows a BEP-8056
  BeaconProxy backed by `SecuritiesToken` with Compliance and PauseManager
  components. Direct reads showed `mintEnabled=true`, `burnEnabled=true`,
  `uiMultiplier=1e18`, no pending multiplier, and `isTokenPaused=false` at the
  checked state.
- OKX BSC quote checks for sampled `USDT -> SPCXB` and `SPCXB -> USDT` sizes
  returned token tax fields as `0` and honeypot as `false`. Without excluding
  Native, OKX routed sampled `USDT -> SPCXB` quotes through Native itself; for
  Native-vs-OKX comparison the OKX leg must exclude BSC Native liquidity source
  IDs `406` (`Native V3`) and `450` (`Native AMM`). With those exclusions set,
  sampled quotes returned `100 USDT -> 0.621716721771843097 SPCXB` via
  `Wintermute BSC`/`Uniswap V4` with gas estimate `360508`, and
  `1 SPCXB -> 160.488889729008527566 USDT` via `PancakeSwap V3` with gas
  estimate `230400`.
- GoPlus token security for SPCXB returned `buy_tax=0`, `sell_tax=0`,
  `transfer_tax=0`, `cannot_buy=0`, `is_open_source=1`, `is_proxy=1`, and
  `is_in_dex=1`, plus `honeypot_with_same_creator=1`. Several higher-level
  honeypot/blacklist/whitelist fields were not returned, consistent with
  GoPlus notes that proxy contracts may omit other risk items; treat
  Compliance/PauseManager, proxy upgradeability, and the creator-level risk
  flag as remaining token-specific operational risk.

## 2026-07-03 17:50 +08 - BSC SPCXB Flash-Source Depth Follow-Up

- Researched DODO/Pancake/Uni-style flash sources for the proposed BSC
  `SPCXB/USDT` line. Official docs confirm DODO V2 pools expose `flashLoan`
  and charge the pool's preview/equalization fee, Pancake V3 pools expose
  `flash(recipient,amount0,amount1,data)` and require repayment plus fee, and
  Uniswap V2/V3-style flash swaps require repayment plus the relevant LP/pool
  fee. Uniswap V4 and Pancake Infinity use flash-accounting/lock-settle
  mechanics rather than the same per-pool V2/V3 callback shape.
- Current pool data from GeckoTerminal plus direct BSC RPC balance reads showed
  the practical direct `SPCXB/USDT` flash candidates are:
  Pancake V3 `0x977daffc095b33872e2741c19568925015c35b4d`, fee tier `0.25%`,
  with about `331,009.264864 USDT` and `1,871.660301 SPCXB`; and Uniswap V3
  `0x216e3c265cd73965022aff33da6e745836196594`, fee tier `0.30%`, with about
  `87,566.483475 USDT` and `986.717362 SPCXB`, checked around BSC block
  `107806945`.
- Pancake V2 direct depth is not useful for this pair: the visible
  `SPCXB/WBNB` pair `0x7b07ef0c9fc2198de1d20b2828845862179ccf6f` held only
  about `0.151414 SPCXB` and `0.043408 WBNB`.
- Uniswap V4 has larger aggregate manager balances and SPCXB pools, including
  a large `SPCXB/ASTER` pool, but this is not a drop-in V2/V3 flash swap:
  the PoolManager balance check showed about `9,994.385686 SPCXB`,
  `8,485,764.732862 USDT`, `2,614,412.232387 ASTER`, and `24.213535 BTCB` in
  the singleton manager. Any V4 flash-accounting route must be separately
  implemented and simulated with lock/callback/take/settle semantics.
- DODO was not confirmed as a usable SPCXB/USDT funding source. GeckoTerminal's
  checked SPCXB pool set did not show DODO, the documented DODO BSC subgraph
  endpoint was unavailable via DNS from the local environment, and partial
  DODO factory checks over common USDT pairs found many dust-level DVM pools
  before public RPC latency made a full ranking impractical. Treat DODO as a
  follow-up requiring a dedicated pool indexer, not a ready source for this
  pair.

## 2026-07-03 18:01 +08 - BSC SPCXB Timing Budget Conclusion

- BSC timing cannot reuse the Ethereum one-block hot-loop assumptions from the
  existing Native/Morpho lines. Current BNB Chain public material says Fermi
  reduced BSC block time to about `0.45s`; a local public-RPC sample over recent
  blocks saw timestamp gaps averaging about `0.42s` with second-resolution
  timestamps, consistent with sub-second production. The old Ethereum-style
  `pre_target_seconds=5.5` / two-pass-per-candidate loop is too slow as a
  direct template.
- Proposed BSC `SPCXB/USDT` design should use an always-warm pipeline:
  continuously refreshed OKX quote cache across the three project lanes,
  precomputed Pancake V3 flash calldata templates, local Pancake V3 pool-state
  reads, one final hot-path `eth_call` where possible, strict on-chain
  BalanceCheck as the hard loss guard, and immediate parallel private
  submission to validated BSC private RPC/builder paths. Quote requests, route
  discovery, and gas estimates should run outside the critical block window.
- First BSC implementation should run shadow-only until latency telemetry is
  measured: `block_observed_lag_ms`, `okx_quote_age_ms`, calldata build time,
  `eth_call_ms`, signing time, submit fanout time, receipt delay, and
  inclusion block delta. Live gating should not be enabled until the hot path is
  comfortably below the sub-second block budget and BSC builder payment /
  inclusion behavior is validated.

## 2026-07-06 11:22 +08 - BSC SPCXB Flash-Depth Refresh

- Refreshed direct flash-capable depth for `SPCXB/USDT` and `SPCXB/USDC` on
  BSC using GeckoTerminal pool discovery plus public BSC RPC factory and
  `balanceOf(pool)` reads around blocks `108331503` to `108331763`.
- Meaningful drop-in V3 flash depth is concentrated in `SPCXB/USDT`, not
  `SPCXB/USDC`: Pancake V3 `0.25%`
  `0x977daffc095b33872e2741c19568925015c35b4d` held about
  `342,137.5825379302 USDT` and `1,755.456065872963 SPCXB`; Uniswap V3
  `0.30%` `0x216e3c265cd73965022aff33da6e745836196594` held about
  `86,676.49695160319 USDT` and `946.3901504211734 SPCXB`.
- Other direct V3 pools were dust or empty: Pancake V3 `SPCXB/USDT 1%`
  `0x8bd2ac21ce8297628c26d36188866e805684dce4` held only about
  `61.0456251134198 USDT` and `1.8995587248980401 SPCXB`; Pancake V3
  `SPCXB/USDC 1%` `0x366bb6c67fab6eb056c307c51ea2338180bffcb7` held only
  about `10.188631228700988 USDC` and `1.6242553593027245 SPCXB`; Pancake V3
  `SPCXB/USDC 0.05%` and the small Uniswap V3 `SPCXB/USDT` fee-tier pools were
  effectively dust.
- Pancake V2 factory returned no direct `SPCXB/USDT` or `SPCXB/USDC` pair.
  DODO DPP factory returned one `SPCXB/USDT` pool
  `0xc9d5be351dcd364de4e43b22727b0015782a4313`, but direct token balances were
  zero; DODO DVM/DSP returned no direct pools for these pairs. Morpho BSC
  standalone flash liquidity still held only about `70.10722083674499 USDT`,
  `0 SPCXB`, and `0 USDC`.
- GeckoTerminal showed several Uniswap V4 `SPCXB/USDT` pool IDs, including one
  reported around `$101k` reserve, but Uniswap V4 / Pancake Infinity use
  PoolManager flash-accounting rather than drop-in V3 pool `flash`; treat them
  as separate implementation work, not current Pancake V3-flash substitutes.

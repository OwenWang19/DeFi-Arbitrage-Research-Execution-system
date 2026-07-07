# Project State

Last updated: 2026-06-22 Asia/Singapore.

## High-Level Status

This project is focused on Ethereum arbitrage execution around Native, Uniswap
V3 WETH/USDC, and Uniswap V3 WETH/USDT routes.

Current live status:

- As of 2026-06-22 00:27 +08, all live tmux/watchdog sessions were stopped on
  user request after the persistent Native orderbook parsing failure
  (`AttributeError: 'str' object has no attribute 'get'` in
  `feeds/native_rfq.py::_parse_orderbook`) was confirmed still active.
- Stopped sessions: `callback_router_live_pre55`,
  `morpho_native_univ3_weth_usdc_live`, `multileg_hot_live_submit`, and
  `multileg_selfdev_router_live`. A follow-up process check found no matching
  live Python, `caffeinate`, or watchdog processes.

Strategy lines:

1. Callback multi-pool monitoring with single-pool execution.
2. Callback multi-pool router.
3. Native and aggregator arbitrage.

As of 2026-06-17 17:36 +08, a shadow-only self-developed router prototype was
added for the multi-leg Native-first `NU` research line. It replaces the OKX
`WETH -> USDC` pricing leg in diagnostics only with a 6-venue virtual router:
three Uni V3 `USDC/WETH` pools plus three Uni V3 `DAI/WETH -> LitePSM -> USDC`
virtual pools. It writes diagnostics under
`diagnostics/multileg_self_developed_router_shadow_firmquote_*.{json,csv}` and
does not stop, restart, submit through, or modify the active live processes.
The first firm-quote shadow sample was negative before gas/bribe
(`-0.127110 USDC` after repricing actual Native `amountOut`), so it is not a
live-submit candidate.

As of 2026-06-18 02:28 +08, the self-developed router line has an isolated
mainnet contract and independent live-gated loop. The deployed
`MultiLegSelfDevelopedRouterArb` contract is
`0x713710Eca11FBd5a1929AEE579ABcDf7071dcd39`; owner, executor, and profit
receiver are `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`. The deploy tx was
`0x935e4cc3e32cbd106cff8aa85812fdd26628606ebd851f314ba467c7bec8717d`.
`.env.local` records the public self-developed router contract/executor/profit
receiver config and uses `AGG_PRIVATE_KEY` as the private-key env name. Files
for this line are
`contracts/src/MultiLegSelfDevelopedRouterArb.sol`,
`contracts/script/DeployMultiLegSelfDevelopedRouterArb.s.sol`,
`contracts/test/MultiLegSelfDevelopedRouterArb.t.sol`,
`executor/multileg_self_developed_router_executor.py`,
`scripts/multileg_self_developed_router_submit_once.py`, and
`scripts/multileg_self_developed_router_shadow_loop.py`. Targeted Solidity and
Python tests pass. The old `multileg_selfdev_router_shadow` session was stopped
for deployment, and the new independent tmux session
`multileg_selfdev_router_live` is running with `live_submit=True`,
`pre_target_seconds=5.5`, `full_refresh_seconds=120`, `bribe_share=0.80`,
priority fee `1 gwei`, screen gas `800000`, gas multiplier `1.15`, tx gas
limit `1200000`, min live profit `0.5 USDC`, and output slippage buffer
`20 bps` as of 2026-06-18 10:12 +08. As of 2026-06-18 16:03 +08,
`eth_call_1_failed` and `eth_call_2_failed` diagnostics save full
self-developed `executeArb` calldata and full Native firm-quote calldata under
`calldata_diagnostics`. As of 2026-06-18 16:20 +08, the active log is
`logs/multileg_selfdev_router_live_pre55_bribe80_twocall_screen800k_gas101_prio1_outslip20_savecalldata_20260618_162013.log`.
The live path requires:
screen `minProfitDelta = gas + planned bribe + margin`, first `eth_call`,
`estimateGas`, strict `minProfitDelta` rebuild, second `eth_call`, and private
submit gates before any bundle submit. The first patched live check wrote
`status=eth_call_1_failed` without crashing, so the candidate was rejected
before `estimateGas`/submit. It does not stop, restart, or submit through the
existing callback router, Morpho UniV3, or multi-leg OKX live sessions.

Research / gated-live-ready lines (not submitting by default):

4. Multi-leg Morpho + Native arbitrage (`docs/strategies/multileg-morpho-native.md`).
   Added 2026-06-08 as an independent contract/detector/executor/test/doc set.
   Mainnet contract deployed with gated one-block private-submit plumbing; no
   multi-leg live submit is running by default and no existing live process was
   changed. Uses Morpho Blue flash
   liquidity with Native PMM/CreditVault as a required depth leg. It has been
   advanced from Template Families A/B toward a Native-constrained route graph
   foundation with on-chain required-target guard and working-capital baseline
   checks. Uni V3 read-only QuoterV2 live shadow pricing, DexAggregator/1inch/
   OKX exact-swap quote calldata, LitePSM, detector → executor JSONL handoff,
   Native firm-quote calldata, EIP-1559 tx construction, and a one-block
   Flashbots/bloXroute private bundle submit script are now wired. A full
   Family A fork replay has passed for
   `USDT -> OKX -> USDC -> LitePSM -> DAI -> UniV3 -> WETH -> Native -> USDT`
   with Morpho flash liquidity plus a fork-only loss buffer and relaxed balance
   check. Family A has now been upgraded to a strict stable-to-DAI prefix
   planner that compares explicit LitePSM paths with direct DexAggregator-to-DAI
   paths, and a strict DAI-to-WETH planner that compares Uni V3 with
   DexAggregator exact-swap before forcing Native as the final explicit WETH
   outlet; the fork replay harness accepts these strict Family A shapes instead
   of one fixed reference sequence. The detector now records structured
   `shape_id` diagnostics, writes shape summary JSON, and supports
   `shadow` versus `hot` route policy pruning so research scans can be broad
   while hot-path scans can cap aggregator legs and quote calls. LI.FI and Uni
   V4 remain disabled stubs. Live private submission remains disabled unless
   `MULTILEG_HOT_LIVE_SUBMIT=1`, `MULTILEG_I_UNDERSTAND_LIVE=1`, and
   `MULTILEG_ENABLE_PRIVATE_SUBMIT=1` are all explicitly set; the submit path
   still requires a final mainnet `eth_call` and on-chain `minProfitDelta`.
   A multi-leg live shadow tmux loop (`multileg_live_shadow`) was started on
   2026-06-09 and restarted at 12:13 +08 with a larger size grid. It runs
   detector-only Family A shadow scans under `caffeinate` about once per minute
   with `--route-policy shadow`, `USDT,USDC` inputs, and size grid
   `10000,25000,50000,100000,200000`, writing per-run CSV/JSONL/shape-summary
   files under `diagnostics/multileg_live_shadow_large_<timestamp>.*` and logs
   to `logs/multileg_live_shadow.log`. On 2026-06-09 14:07 +08, a separate
   hot-path detector/replay loop (`multileg_hot_shadow_replay`) was started
   without stopping the broad shadow loop. On 2026-06-09 15:03 +08 it was
   changed from fixed post-run sleep to block-timestamp scheduling:
   for each observed latest block it targets the next block, starts the hot
   detector at `target_timestamp - 8s`, and cuts off detector/replay work at
   `target_timestamp - 2s`. It scans only
   `A.USDT.AGG_WETH.NATIVE_USDT` over size grid `10000,25000`,
   `quote_max_age_ms=24000`, `min_net_usdc=0`, and OKX as the only aggregator
   provider. This hot shape is the compressed direct route
   `USDT -> OKX DexAggregator -> WETH -> Native -> USDT`; DAI/PSM paths remain
   research/shadow variants instead of required hot-path legs. Positive hot
   samples trigger fork-only `eth_call` replay against a local
   `multileg_fork_anvil` mainnet fork using the same detector JSONL candidate
   instead of regenerating quotes. First 2-shape / 2-size / multi-provider
   observations exceeded the 6s hot window and were skipped by the timeout
   guard; after compression to OKX-only single-shape, hot detector runs
   completed with roughly 6.8-7.0s remaining before the target block, but no
   positive sample had appeared in the first checked runs. On 2026-06-09 the
   optional Native-anchored Family AN was implemented for the stable-borrow
   direction: WETH size grid semantics, detector-time locked Native
   `WETH -> USDT` firm quote calldata, OKX/DexAggregator acquisition underfill
   rejection, `5 USDT` post-bribe margin, executor consumption of locked Native
   calldata, and hot-loop size rotation support. A 5 WETH live shadow smoke
   rejected correctly because OKX could only acquire about `4.974048 WETH`
   against a locked 5 WETH Native sell; a full 12-size AN grid produced no
   viable candidates and hit OKX HTTP 429 on later sizes, so any AN hot shadow
   run should rotate only a few sizes per block. Later on 2026-06-09, the
   reverse WETH-borrow Family AR was added in shadow/detector/executor form:
   `WETH -> OKX/DexAggregator -> USDT -> Native -> WETH`, with
   `flashToken=WETH`, locked Native `USDT -> WETH` calldata, WETH repayment
   underfill rejection, and executor profit gating from `profit_basket_usdc` so
   USDT surplus can be gated even though the final leg returns WETH. A 5 WETH
   live shadow smoke produced executable OKX and Native calldata but rejected
   because Native bought back about `4.976097 WETH`, below the `5 WETH` repay
   requirement. AR has not been enabled in the running live-submit hot loop. On
   2026-06-09 the one-block
   private submit plumbing was added for positive candidates, but the running
   `multileg_hot_shadow_replay` process was not restarted by this code change
   and no multi-leg live bundle was submitted.
   Later on 2026-06-09, `MultiLegMorphoNativeArb` was deployed on mainnet at
   `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`; `.env` public config now points
   `MULTILEG_CONTRACT_ADDRESS` to that contract and uses
   `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8` as both
   `MULTILEG_EXECUTOR_EOA` and `MULTILEG_PROFIT_RECEIVER`. The AGG executor is
   authorized, the observed Native router target/spender
   `0xa540ec8C73322200d68E1B86c471A5C850854f22` is allowlisted, and the contract
   is not paused. A real `A.USDT.AGG_WETH.NATIVE_USDT` candidate dry-run
   reached mainnet `eth_call` and correctly reverted with
   `BalanceCheckFailed(address,uint256,uint256)` because the sampled candidate
   was net negative; no multi-leg live bundle was submitted.
   At 17:52 +08, the old `multileg_hot_shadow_replay` session was stopped and
   `multileg_hot_live_submit` was started as the first multi-leg live private
   submit hot loop. It runs `A.USDT.AGG_WETH.NATIVE_USDT` only, OKX-only,
   deployed contract taker `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`,
   size grid `2500,5000`, `quote_max_age_ms=24000`, `min_net_usdc=0`, zero
   priority fee, skip bundle simulation, and live gates enabled in the process
   environment. Positive candidates still require final mainnet `eth_call`
   before private bundle submission. First observed live-submit rounds returned
   `status=none` and did not submit.
   At 17:55 +08, `multileg_hot_live_submit` was restarted with the same live
   gates and route shape but a larger size grid `100000,150000`. The first
   observed round with the larger grid returned `status=none` and did not
   submit. At 2026-06-10 00:06:53 +08, `multileg_hot_live_submit` was
   restarted with dual hot scan specs: `A` scans
   `A.USDT.AGG_WETH.NATIVE_USDT` over `100000,150000`, while `AR` scans
   `AR.WETH.AGG_SELL_WETH.NATIVE_BUY_WETH_USDT` over `5,10` WETH. The hot loop
   now compares positive candidates across specs and submits only the single
   best positive candidate after final mainnet `eth_call`; it does not submit
   both directions in the same block. First observed dual rounds produced
   separate A/AR diagnostics, no viable candidates, and no submit. A remained
   net negative; AR had stable surplus but rejected on WETH repayment underfill.
   At 2026-06-10 17:04 +08, `multileg_hot_live_submit` was restarted with
   `OKX_DISABLE_RFQ=false` so OKX RFQ/off-chain maker liquidity is allowed
   while the Native-like `excludePoolAddresses` guard remains active. Early
   RFQ-enabled samples showed `rfq_disabled=false` in JSONL diagnostics and
   broader OKX route sources, with a small A-direction net improvement but no
   positive candidate; AR still rejected on WETH repayment underfill. OKX
   HTTP 429 / code `50011` appeared in early RFQ-enabled scans, so quote
   budgeting remains a live constraint. On 2026-06-11, code support was added
   for Native-first mirror families `NW` and `NU` without restarting the running
   old A/AR watchdog. `NW` borrows WETH, executes locked Native `WETH -> USDC`,
   then uses OKX/DexAggregator `USDC -> WETH` to repay WETH; `NU` borrows
   USDC, executes locked Native `USDC -> WETH`, then uses OKX/DexAggregator
   `WETH -> USDC` to repay USDC. A new gated
   `MULTILEG_NATIVE_FIRST_MODE=1` branch in the block-timed hot loop builds a
   WETH/USDC local prior from Native orderbook plus the two configured Uni V3
   WETH/USDC pools, tests multipliers `1,1.25,1.5,1.75` at one-second cadence.
   On 2026-06-11 the OKX/DexAggregator conservative floor was loosened because
   final mainnet `eth_call` and on-chain BalanceCheck remain the hard gate:
   `MULTILEG_AGG_SLIPPAGE_BPS=0` and `MULTILEG_OKX_FLOOR_BUFFER_BPS=0` by
   default. At 2026-06-11 15:54 +08, `multileg_hot_live_submit` was restarted
   onto the gated Native-first `NW`/`NU` hot loop with OKX-only aggregator
   legs, RFQ enabled, zero priority fee, `MULTILEG_BRIBE_SHARE=0.5`,
   `MULTILEG_ANCHORED_MARGIN_USDC=5`, quote max age `24000ms`,
   `pre_target_s=11`, `stop_before_s=1`, multipliers `1,1.25,1.5,1.75`,
   candidate cadence `1s`, and `MULTILEG_AGG_SLIPPAGE_BPS=0` /
   `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`. Startup required a small hot-loop code
   fix so Native-first async clients reuse one event loop instead of failing
   after the first refresh. The first observed Native-first rounds produced
   `NU` candidates only and returned `status=none`, so no private submit had
   fired in the checked sample. At 2026-06-11 16:22 +08, the hot loop was
   changed and restarted with `MULTILEG_NATIVE_FIRST_FALLBACK_WETH=0.2`, so
   both `NW` and `NU` are generated even when one side's local Uni/Native prior
   has no best candidate. The first full observed round produced eight
   candidates per target block (`NW`/`NU` across multipliers
   `1,1.25,1.5,1.75`) with no positive candidate and no private submit.
   At 2026-06-11 17:00 +08, multi-leg one-candidate private submit accounting
   was improved without restarting the live hot loop: future submit summaries
   now persist configured relay/bloXroute submission metadata, bundle hashes,
   wait results, and included relay(s), instead of only `included`/`missed`.
   The submit path still fans out through `FLASHBOTS_RELAY_URLS` (Flashbots,
   Beaver, Titan by default) plus bloXroute when configured. An explicit
   `--nonce` option was added to the submit script as groundwork for proper
   same-nonce multi-candidate variants; the running hot loop still submits only
   the first positive candidate until that batch path is added.
   At 2026-06-11 20:51 +08, `multileg_hot_live_submit` was restarted with the
   same Native-first `NW`/`NU` live-submit configuration except
   `MULTILEG_ANCHORED_MARGIN_USDC` was lowered from `5` to `0.5` after the
   prior heartbeat observed executable positive `NU` candidates rejected by the
   5 USDC margin. The new log confirmed `anchored_margin_usdc=0.5`; other
   parameters remained unchanged. At 2026-06-12 11:36 +08, the Native-first
   local Uni V3 prior was updated and `multileg_hot_live_submit` was restarted
   with `MULTILEG_NATIVE_FIRST_FULL_REFRESH_SECONDS=120`: each hot window still
   performs the low-latency light slot0/current-tick/liquidity refresh, while
   initialized ticks and liquidityNet are fully refreshed every 120 seconds.
   At 2026-06-12 14:38 +08, the multi-leg hot loop was restarted again as
   Native-first `NU` only (`USDC -> Native -> WETH -> OKX -> USDC`) after
   local submit summaries showed the prior positive set was dominated by OKX
   `EulerSwap` routes reverting with `E_AccountLiquidity()`. The OKX client now
   auto-discovers liquidity sources whose normalized name contains `euler`,
   caches the liquidity-source list, and appends the matched dexIds to
   `excludeDexIds` for both `/quote` and `/swap`. The live restart kept
   `OKX_DISABLE_RFQ=false`, `MULTILEG_BRIBE_SHARE=0.5`,
   `MULTILEG_ANCHORED_MARGIN_USDC=0.5`, zero priority fee,
   `quote_max_age_ms=24000`, multipliers `1,1.25,1.5,1.75`, and full refresh
   `120s`, while adding `MULTILEG_NATIVE_FIRST_DIRECTIONS=NU` and
   Euler route denylist settings. First observed post-restart rounds produced
   four `NU` candidates per target block, no `NW` candidates, and post-exclude
   OKX protocols such as Uniswap forks/DODO/Angstrom rather than Euler.
   At 2026-06-12 16:46 +08, this same NU-only Euler-denied live loop was
   restarted with `MULTILEG_AGG_SLIPPAGE_BPS=50` and
   `MULTILEG_OKX_FLOOR_BUFFER_BPS=0` after a non-Euler NU outlier showed OKX
   exact-quote minReturn could revert before the contract's BalanceCheck profit
   gate. Other live parameters were preserved; the confirmed log label is
   `multileg_hot_live_submit_native_first_nu_eulerdeny_fallback02_margin05_slip50_fullrefresh120`.
   At 2026-06-12 16:59 +08, the same NU-only live loop was restarted again
   with `MULTILEG_PRIORITY_FEE_GWEI=1`,
   `MULTILEG_NATIVE_FIRST_MULTIPLIERS=1,1.25,1.5,1.75,2,2.25`, and
   `MULTILEG_STOP_BEFORE_TARGET_SECONDS=0.5`. Other controls were preserved,
   including `MULTILEG_AGG_SLIPPAGE_BPS=50`, Euler denylist, RFQ enabled,
   `MULTILEG_BRIBE_SHARE=0.5`, margin `0.5 USDC`, quote age `24000ms`, and
   full refresh `120s`. The confirmed log label is
   `multileg_hot_live_submit_native_first_nu_eulerdeny_fallback02_margin05_slip50_prio1_m6_stop05_fullrefresh120`.
   On 2026-06-14, a strict target-block fork replay gate was run on the only
   `3` fully executable non-Euler positive historical multi-leg candidates
   found locally. All three failed at the saved OKX/DexAggregator calldata step
   before BalanceCheck (`SafeERC20: low-level call failed` for the `NU`
   outlier and `Min return not reached` for both `AR` candidates). The current
   high-level conclusion is that post-Euler-deny OKX multi-leg positives have
   not yet shown a proven executable edge; more OKX request capacity should be
   deprioritized until a non-Euler sample survives strict target-block fork
   replay.
   At 2026-06-14 23:15 +08, `multileg_hot_live_submit` was stopped on user
   request. `multileg_live_shadow` and `multileg_fork_anvil` remain running;
   unrelated live strategies were not touched. The last hot-live configuration
   before pause was the NU-only Native-first setup with OKX Euler denylist,
   OKX RFQ enabled, `MULTILEG_AGG_SLIPPAGE_BPS=50`,
   `MULTILEG_PRIORITY_FEE_GWEI=1`, multipliers `1,1.25,1.5,1.75,2,2.25`,
   stop-before `0.5s`, bribe share `0.5`, margin `0.5 USDC`, and full refresh
   `120s`.
   On 2026-06-16, the multi-leg detector diagnostics were changed to default
   `MULTILEG_JSONL_MODE=auto`: ordinary rejected/negative candidates now write
   compact JSONL route summaries with calldata stripped, while executable
   candidates that may enter `eth_call` / private submit still keep full
   calldata for replay and submission handoff. Later the same day this was
   tightened to preserve full calldata for **any detector-positive
   `net_profit_usdc > 0` candidate**, even if it is later rejected by route/gate
   checks, so venue/path failures can still be debugged from saved JSONL. This
   does not change live decision logic or running watchdog parameters; new
   detector subprocesses inherit the lighter output behavior automatically.
   Later on 2026-06-16 the multi-leg private-submit script added asynchronous
   missed-submit `debug_traceCall` diagnostics. Future live private submits
   that pass final `eth_call` but miss inclusion will write an unsigned exact
   `executeArb` call object and launch a background worker that traces both
   `target-1` and `target`, saving per-step ERC20 transfer summaries under
   `diagnostics/multileg_missed_traces/`. No live watchdog was restarted and no
   trading parameter changed.
   At 2026-06-14 17:53 +08, `multileg_hot_live_submit` was restarted as a
   grid-first `NU` experiment that bypasses the local UniV3 prior. A new
   hot-loop option `MULTILEG_NATIVE_FIRST_FIXED_USDC_GRID` drives explicit USDC
   borrow sizes; the live grid is
   `30000,50000,100000,150000,200000,250000,300000`. The restart uses
   `MULTILEG_PRE_TARGET_SECONDS=12`, `MULTILEG_STOP_BEFORE_TARGET_SECONDS=0.5`,
   `1s` candidate cadence, OKX-only RFQ-enabled aggregator legs, Euler
   denylist, `MULTILEG_AGG_SLIPPAGE_BPS=50`, priority fee `1 gwei`, bribe
   share `0.5`, and margin `0.5 USDC`. The Solidity contract was not changed.
   At 2026-06-14 22:00 +08, after user clarification, the fixed-grid watchdog
   was stopped and `multileg_hot_live_submit` was restarted back to the earlier
   local-prior sizing flow. The active multi-leg hot loop is now `NU` only,
   OKX-only RFQ-enabled, Euler-denied, `MULTILEG_AGG_SLIPPAGE_BPS=50`,
   priority fee `1 gwei`, bribe share `0.5`, margin `0.5 USDC`, pre-target
   `12s`, stop-before `0.5s`, full Uni V3 prior refresh `120s`, and local
   Native+UniV3 prior best-size multipliers `1,1.25,1.5,1.75,2,2.25`.
   The confirmed log is
   `logs/multileg_hot_live_submit_native_first_nu_priorbest_eulerdeny_fallback02_margin05_slip50_prio1_m6_stop05_fullrefresh120_20260614_220030.log`.
   At 2026-06-14 23:07 +08, `multileg_live_shadow` was stopped because it is a
   non-submit simulation loop and the live `multileg_hot_live_submit` process is
   already running. `multileg_hot_live_submit`, `multileg_fork_anvil`, callback
   router live, and Morpho Native UniV3 WETH/USDC live were left running at
   that time. At 2026-06-16 22:49 +08, `multileg_fork_anvil` was stopped on
   user request and `logs/multileg_fork_anvil.log` was deleted. The live
   `multileg_hot_live_submit` watchdog was verified still running unchanged.
   At 2026-06-15 10:42 +08, after multiplier trend analysis showed larger NU
   multipliers worsening the full Native+OKX route, `multileg_hot_live_submit`
   was restarted with the contracted prior-based multiplier set
   `1,0.8,0.75,1.25`. Other controls were preserved: NU-only, OKX RFQ enabled,
   Euler denylist, `MULTILEG_AGG_SLIPPAGE_BPS=50`, priority fee `1 gwei`,
   bribe share `0.5`, margin `0.5 USDC`, pre-target `12s`, stop-before
   `0.5s`, and full refresh `120s`. The confirmed log is
   `logs/multileg_hot_live_submit_native_first_nu_priorbest_eulerdeny_fallback02_margin05_slip50_prio1_m4_1_08_075_125_stop05_fullrefresh120_20260615_104153.log`.
   At 2026-06-15 11:36 +08, a read-only LI.FI go/no-go research pass concluded
   **NO-GO** for adding LI.FI to the multi-leg hot path now. The traced winner
   transactions' LI.FI legs were negative versus stable parity, while the edge
   came from large-size PSM/OKX/Native/token-path composition; a forward shadow
   probe on recent NU candidates found `0` LI.FI-exclusive positives and no
   strict fork replay candidate. No live process, live parameter, submit path,
   or deployed contract was changed.
   At 2026-06-15 15:09 +08, `multileg_hot_live_submit` was restarted from the
   contracted prior-best loop to a user-requested large fixed-USDC-grid `NU`
   experiment. The active multi-leg hot loop is now `NU` only,
   Native-first, OKX-only RFQ-enabled, Euler-denied, with
   `MULTILEG_NATIVE_FIRST_FIXED_USDC_GRID=50000,100000,150000,200000,250000,300000,400000,450000,500000`.
   The OKX provider now supports `OKX_KEY_POOL_MODE=project_first` and rotates
   across the first configured key from each of three OKX projects via local
   gitignored `.env.local` credentials. Other live controls: priority fee
   `1 gwei`, `MULTILEG_AGG_SLIPPAGE_BPS=50`,
   `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`, bribe share `0.5`, margin `0.5 USDC`,
   quote age `24000ms`, pre-target `12s`, stop-before `0.5s`, candidate
   cadence `1s`, and final mainnet `eth_call` before any private submit. A
   first short sample saw `0` positive rows and no Euler protocol hits; large
   sizes remained net negative and increasingly timed out near the cutoff.
   At 2026-06-15 15:54 +08, the same large-grid `NU` live loop was restarted
   with bounded parallel detector scheduling:
   `MULTILEG_NATIVE_FIRST_PARALLEL_BATCH_SIZE=3` and
   `MULTILEG_NATIVE_FIRST_PARALLEL_LANES=p1,p2,p3`. The hot loop now launches
   candidate detectors in three-lane batches and explicitly binds each
   subprocess to one OKX project lane. The first sample improved coverage from
   roughly `6.25` completed candidates/block in the prior serial run to about
   `8.25` completed candidates/block, with `0` OKX rate-limit lines and no
   positive candidate yet. Live submit still requires detector-positive status
   followed by final mainnet `eth_call`.
   At 2026-06-15 16:04 +08, the same parallel fixed-grid `NU` live loop was
   briefly restarted with `MULTILEG_AGG_SLIPPAGE_BPS=0` after the user
   clarified that the 50bps haircut was too conservative for detector-stage
   net. That removed the detector haircut but also made OKX executable calldata
   slippage `0`. At 2026-06-15 16:13 +08, code was changed and the loop was
   restarted again to split those concepts: current live uses
   `MULTILEG_AGG_SLIPPAGE_BPS=50` for OKX `/swap` calldata, but
   `MULTILEG_AGG_DETECTOR_FLOOR_SLIPPAGE_BPS=0` for detector amountOut floor
   and net calculation. The large grid, OKX project lanes `p1,p2,p3`, parallel
   batch size `3`, priority fee `1 gwei`, bribe share `0.5`, margin
   `0.5 USDC`, pre-target `12s`, and stop-before `0.5s` were preserved.
   Private submit is still gated by final mainnet `eth_call` and the on-chain
   BalanceCheck. First split-parameter sample: `51` completed scans across
   `7` target plans, `0` positives, `0` OKX rate-limit lines, and best sampled
   detector net `-61.1466 USDC` at `NU_grid_50000`.
   At 2026-06-16 22:25 +08, only `multileg_hot_live_submit` was restarted to
   correct the detector gas model. The prior watchdog inherited detector
   defaults of `MULTILEG_ETH_PRICE=3000`, `MULTILEG_GAS_UNITS=1500000`,
   `MULTILEG_BASE_FEE_GWEI=5`, and detector priority `0`, while live submits
   used `MULTILEG_PRIORITY_FEE_GWEI=1`. The active watchdog now sets
   `MULTILEG_ETH_PRICE=1900`, `MULTILEG_GAS_UNITS=2000000`,
   `MULTILEG_BASE_FEE_GWEI=1.5`, `MULTILEG_PRIORITY_GWEI=1`, and
   `MULTILEG_PRIORITY_FEE_GWEI=1`; all other large-grid NU controls were
   preserved. The confirmed log is
   `logs/multileg_hot_live_submit_native_first_nu_fixedgrid_50k_100k_150k_200k_250k_300k_400k_450k_500k_okx3p_parallel3_okxslip50_detfloor0_gas2m_base15_eth1900_prio1_stop05_20260616_222544.log`.
   At 2026-06-16 22:56 +08, the multi-leg handoff/current conclusions were
   recorded. Since async missed tracing was added, reviewed detector-positive
   submit attempts have either failed/refused final mainnet `eth_call` or passed
   final `eth_call` and missed private inclusion; no included multi-leg tx was
   observed in the reviewed summaries. The main known execution-accounting gap
   is that the current BalanceCheck `minProfitDelta` protects token surplus but
   is not yet strictly set to `gas + planned bribe + margin`. Next planned code
   work is executor/submit-only: build the old params, `eth_call`/estimate gas,
   compute gas and builder payment in USDC, patch/rebuild `minProfitDelta_USDC`
   to `margin + planned_bribe_usdc + estimated_gas_usdc`, then require a final
   mainnet `eth_call` before signing and private submit. The Solidity contract
   should not need a change for this tightening.
   At 2026-06-16 23:18 +08, `multileg_hot_live_submit` was stopped on user
   request. Verification showed the tmux session was gone and no
   `scripts/multileg_block_timed_hot_loop.py` process remained. The callback
   router live process and Morpho Native UniV3 WETH/USDC live process were left
   running. The last multi-leg live configuration before stop was the
   Native-first `NU` fixed-USDC-grid experiment with grid
   `50000,100000,150000,200000,250000,300000,400000,450000,500000`, OKX
   three-project lanes `p1,p2,p3`, parallel batch size `3`, RFQ enabled, Euler
   denylist, OKX `/swap` slippage `50bps`, detector floor slippage `0bps`,
   priority `1 gwei`, gas model `ETH=1900`, `gas_units=2000000`,
   `base_fee=1.5 gwei`, bribe share `0.5`, margin `0.5 USDC`, pre-target
   `12s`, and stop-before `0.5s`.
   At 2026-06-16 23:06 +08, four final-`eth_call`-passed missed `NU` samples
   were decomposed from JSONL and target-1 `debug_traceCall` transfers. Report:
   `diagnostics/multileg_okx_route_flow_top4_20260616.md`. The useful
   conclusion is that OKX's winning WETH->USDC leg is a repeated multi-venue
   subgraph, not one direct pool: Uni V3/V4, LitePSM, WETH/USDT, WETH/DAI,
   WETH/WBTC, Fluid-like wrappers, Curve/Uni/stable conversions, and final
   USDC convergence all appear. A future OKX-bypass router should reproduce a
   bounded dominant subgraph rather than only direct WETH/USDC.
   At 2026-06-16 23:48 +08, code was updated and `multileg_hot_live_submit`
   was restarted as a narrower `NU` coarse/refine live loop. The hot loop now
   runs coarse fixed-USDC sizes `150000,200000,250000`; only if a coarse size is
   detector-positive does it run local refine sizes at `best_size +/- 25000`,
   then it submits only the best positive candidate. The submit path now runs a
   strict two-pass gate: first mainnet `eth_call + estimate_gas`, then
   `minProfitDelta` is raised to cover estimated gas cost + planned builder
   payment + margin, then a second mainnet `eth_call` must pass before signing
   and private submit. The live restart uses bribe share `0.60`, explicit
   margin/min-profit `0.5 USDC`, priority `1 gwei`, gas model `ETH=1900`,
   `gas_units=2000000`, `base_fee=1.5 gwei`, OKX `/swap` slippage `50bps`,
   detector floor slippage `0bps`, OKX lanes `p1,p2,p3`, parallel batch size
   `3`, pre-target `12s`, and stop-before `0.5s`. Confirmed log:
   `logs/multileg_hot_live_submit_native_first_nu_refine_150k_200k_250k_step25k_okx3p_parallel3_strictgate_bribe60_okxslip50_detfloor0_gas2m_base15_eth1900_prio1_stop05_20260616_234711.log`.
   Overnight 2026-06-16 23:00 +08 to 2026-06-17 morning, the previous
   fixed-grid log produced one locally confirmed included multi-leg `NU`
   transaction before the 23:18 stop:
   `0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`
   at target `25330855`, size `100000 USDC`, detector net `9.4859 USDC`. The
   current 23:48 coarse/refine strict-gate loop later produced detector
   positives with max detector net `20.977134 USDC`, but final mainnet
   `eth_call` refused both attempted positives before signing/submission.
   At 2026-06-17 11:50 +08, only `multileg_hot_live_submit` was restarted to
   expand the current coarse grid to `50000,100000,150000,200000,250000` while
   keeping refine `best_size +/- 25000`. Detector gas screening now sets
   `MULTILEG_PRIORITY_GWEI=0`, while real private submit keeps
   `MULTILEG_PRIORITY_FEE_GWEI=1`; the rest of the strict-gate `NU` setup is
   unchanged. Confirmed log:
   `logs/multileg_hot_live_submit_native_first_nu_refine_50k_100k_150k_200k_250k_step25k_okx3p_parallel3_strictgate_bribe60_okxslip50_detfloor0_gas2m_base15_eth1900_detprio0_submitprio1_stop05_20260617_114934.log`.
   At 2026-06-17 11:55 +08, only `multileg_hot_live_submit` was restarted
   again with `MULTILEG_BRIBE_SHARE=0.80`; all other current strict-gate
   `NU` parameters were preserved. Confirmed log:
   `logs/multileg_hot_live_submit_native_first_nu_refine_50k_100k_150k_200k_250k_step25k_okx3p_parallel3_strictgate_bribe80_okxslip50_detfloor0_gas2m_base15_eth1900_detprio0_submitprio1_stop05_20260617_115407.log`.
   At 2026-06-17 15:08 +08, only `multileg_hot_live_submit` was restarted
   again after the detector/executor path gained dynamic OKX-route gas
   accounting and candidate-mode strict profit gating. The active loop still
   scans `NU` only over coarse grid `50000,100000,150000,200000,250000` with
   `best +/-25000` refine, bribe share `0.80`, margin `0.5 USDC`, OKX lanes
   `p1,p2,p3`, and submit priority `1 gwei`; detector gas now uses
   `1.3 * OKX swap gas_estimate`, latest block base fee, and Native WETH/USDC
   mid ETH price when available. `MULTILEG_STRICT_PROFIT_GATE_MODE=candidate`
   now inserts candidate gas + planned builder payment + margin into
   `minProfitDelta` before the single final mainnet `eth_call`, replacing the
   earlier two-pass estimate/rebuild flow for this live run. Confirmed log:
   `logs/multileg_hot_live_submit_native_first_nu_refine_50k_100k_150k_200k_250k_step25k_okx3p_parallel3_candidate1call_bribe80_okxgas13_latestbase_nativeeth_okxslip50_detfloor0_submitprio1_stop05_20260617_150829.log`.
   At 2026-06-17 15:20 +08, only `multileg_hot_live_submit` was restarted
   again after adding an OKX post-block delay. Based on OKX support feedback
   that OKX route data has about `200ms` block-data latency, the active loop
   now sets `MULTILEG_POST_OBSERVED_BLOCK_DELAY_SECONDS=0.4`; after observing
   a new block, it starts detector/candidate work at
   `max(target_ts - pre_target_s, local_seen + 0.4s)`. All other current
   multi-leg controls were preserved. Confirmed log:
   `logs/multileg_hot_live_submit_native_first_nu_refine_50k_100k_150k_200k_250k_step25k_okx3p_parallel3_candidate1call_bribe80_okxgas13_latestbase_nativeeth_okxdelay400ms_okxslip50_detfloor0_submitprio1_stop05_20260617_152040.log`.
   At 2026-06-17 15:28 +08, only `multileg_hot_live_submit` was restarted
   again to correct the 15:08 strict-gate interpretation. The intended live
   submit path remains two mainnet `eth_call` passes: first with candidate
   dynamic-gas/bribe/margin gate, then use the first pass `estimate_gas` to
   rebuild the base params with an `estimateGas + planned builder payment +
   margin` gate and require a second `eth_call` before signing/private submit.
   The active loop now sets
   `MULTILEG_STRICT_PROFIT_GATE_MODE=candidate_then_estimate`; all OKX-delay
   and dynamic-gas controls remain unchanged. Confirmed log:
   `logs/multileg_hot_live_submit_native_first_nu_refine_50k_100k_150k_200k_250k_step25k_okx3p_parallel3_candidatepre_estimate2call_bribe80_okxgas13_latestbase_nativeeth_okxdelay400ms_okxslip50_detfloor0_submitprio1_stop05_20260617_152820.log`.
   At 2026-06-15 19:20 +08, a read-only/local-fork EulerSwap diagnostic
   reached a final deny decision. Local submit summaries contained `404`
   historical `NU` positives failing with `E_AccountLiquidity()`, all through
   the same OKX EulerSwap adapter
   `0x0a2f161922d0d156e0caa6a25eff59a6276c3e3d`; `15/15` successfully traced
   representative forks resolved to the same EulerSwap pool
   `0xc88b618c2c670c2e2a42e06b466b6f0e82a6e8a8` (`3` representative forks
   timed out). Official EulerSwap periphery checks produced no profitable
   executable sample: `44/45` tested sizes reverted with `E_AccountLiquidity()`,
   and the lone successful direct swap realized about `782.232669 USDC` against
   a `6368.286661 USDC` flash repay. Summary:
   `diagnostics/eulerswap_account_liquidity_offline_summary_20260615.json`.
   Keep EulerSwap denied; optionally add the traced pool to OKX
   `excludePoolAddresses` only as a diagnostics/noise-reduction measure. No
   live process, live parameter, submit path, or deployed contract was changed.

5. Dedicated Morpho Native OKX WETH/USDC arbitrage
   (`docs/strategies/morpho-native-okx-weth-usdc.md`).
   Added 2026-06-11 as an independent replacement for the old Aave-style
   flashloan line, then stopped at 17:11 +08 because the intended dedicated
   Morpho WETH/USDC route should execute against direct Uni V3 pools instead
   of OKX/DexAggregator calldata. The historical mainnet contract remains
   deployed at `0x62c35D40F5Dd1150FE2Af3A8bc5EE277698f8d5b`, but the local
   Solidity source `contracts/src/MorphoNativeOkxWethUsdcArb.sol` and its stale
   Foundry artifact were deleted from the active repo on 2026-06-11. The old
   Python OKX monitor/calculator/executor files remain as historical research
   code only. No `morpho_native_okx_weth_usdc_live` watchdog is currently
   running.

6. Dedicated Morpho Native UniV3 WETH/USDC arbitrage
   (`docs/strategies/morpho-native-univ3-weth-usdc.md`).
   Added 2026-06-11 as the corrected independent Morpho WETH/USDC line. It
   uses Morpho Blue flash liquidity, Native firm quotes, and direct Uniswap V3
   WETH/USDC pool swaps instead of OKX/DexAggregator calldata. New files are
   `contracts/src/MorphoNativeUniV3WethUsdcArb.sol`,
   `contracts/script/DeployMorphoNativeUniV3WethUsdc.s.sol`,
   `morpho_native_univ3_weth_usdc_monitor.py`,
   `optimizer/morpho_native_univ3_weth_usdc_calculator.py`, and
   `executor/morpho_native_univ3_weth_usdc_executor.py`. Each multiplier
   (`1,0.9,0.8,0.6`) recomputes its own two-pool Uni V3 split route.
   `screen_gas_units` and `tx_gas_limit` are separate. The new line compiled,
   ran a one-cycle no-submit/no-simulation smoke, and was deployed on mainnet
   at `0xffcCBa7649FbAe29C1E1AD3d4d0F3e6C2F75904d` on 2026-06-11. The deploy
   script allowlisted the two configured Uni V3 WETH/USDC pools, and
   `setNativeRouter(0xa540ec8C73322200d68E1B86c471A5C850854f22,true)` was
   confirmed on-chain. A `morpho_native_univ3_weth_usdc_live` tmux watchdog is
   now running under `caffeinate` with live submit enabled, `simulate=both`,
   pre-block `6s`, priority fee `1 gwei`, bribe share `0.60`, screen gas
   `450000`, tx gas limit `650000`, Uni slippage `1 bps`, multipliers
   `1,0.9,0.8,0.6`, and `--same-nonce-size-variants`. On 2026-06-12, the
   monitor was updated and restarted at 11:36 +08 with
   `--full-refresh-seconds 120`: each
   hot cycle still performs a light slot0/current-tick/liquidity refresh, while
   initialized ticks and liquidityNet are refreshed by a background full-state
   task every 120 seconds. The live run was
   restarted at 19:31 +08 with `--skip-bundle-sim`, so profitable candidates
   now use one mainnet `eth_call` as the execution gate and then submit
   directly to the configured Flashbots-like relays plus bloXroute. Flashbots
   bundle simulation is no longer run for this line. Before this restart, the
   first live run reached 8 private submits, all missed, with no inclusions.
   At 2026-06-12 14:05 +08, this watchdog was restarted from
   `--pre-block-seconds 4` to `--pre-block-seconds 6` after missed-bundle
   diagnostics showed most 4s submissions arrived after the target block
   timestamp; other live parameters were preserved. At 2026-06-14 00:05:47
   +08, the line produced a receipt-confirmed profitable inclusion:
   `0x1b444dbde4b15d535f068f03de7cb75790edd49d9b2bfe194c5dab03a96de1cf`.
   The included `borrow_usdc_buy_native_sell_uni` route left `7.679850 USDC`
   token profit in the contract, paid `0.002386789263256107 ETH` direct bribe,
   and used `422015` gas, for roughly `2.85-2.87 USDC` realized net after
   bribe and gas.

Flashloan development is paused. Do not add new flashloan features unless the
user explicitly asks to reopen that direction. (The multi-leg line uses Morpho
flash *liquidity* as an isolated research line and is distinct from the paused
Aave-style flashloan work.)

## Current Live Processes Are Volatile

Live process parameters change frequently. Treat this section as orientation
only, not as the source of truth.

Before making any operational claim or changing a live process, verify current
parameters from:

```bash
tmux list-sessions
ps aux | rg "callback_router_monitor.py|callback_curve_router_monitor.py|aggregator_monitor.py|caffeinate" | rg -v rg
tail -n 80 logs/callback_router_live_latest.log
```

If the assistant changes live parameters or restarts a watchdog, it must write a
short timestamped entry to `docs/EXPERIMENT_LOG.md`.

Last observed on 2026-06-17:

- `callback_router_live_pre55`
  - Script: `callback_router_monitor.py`
  - Contract: `0x5017377b172462c53f135e8A59DF45b19Fc94618`
  - Mode: submit
  - Current parameters observed:
    - `--pre-block-seconds 5.5`
    - `CALLBACK_BRIBE_SHARE=0.60`
    - `--priority-fee-gwei 1`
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
  - Latest label observed:
    `router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1`
  - Latest active CSV observed:
    `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_154329.csv`
  - The current run is a day-long bribe60 experiment started on 2026-06-11
    10:09 +08. All other router knobs were intentionally held the same as the
    prior bribe80 / priority fee 1 run. It was briefly paused around
    10:39 +08 for owner-wallet fund consolidation, restarted with the same
    parameters, then paused again around 15:39 +08 to convert owner-wallet
    USDC/USDT to ETH and transfer about half the resulting ETH to the
    executor/profit wallet. It was restarted again at 15:43 +08 with the same
    parameters.
  - Owner/executor balances after the 2026-06-11 15:43 +08 stable-to-ETH
    conversion and half-ETH transfer: owner
    `0.046767493362598278 ETH`; executor/profit
    `0.071936939827299613 ETH`; both held zero WETH/USDC/USDT/DAI in the
    checked set. The checked multi-leg contract held zero ETH/WETH/USDC/USDT/
    DAI.
  - Updated 2026-06-16 13:26-13:51 +08 for bribe funding: first `0.04 ETH`
    was transferred from executor/profit
    `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8` to the trading signer / owner
    `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45`
    (`0x9ae9fb477453c057c11b20baf7c0fbb5416dc09e92119f975842513435867504`).
    Then a corrected contract-balance pass found about `50.445011 USDC` +
    `5.202110 USDT` in the callback router and about `58.204919 USDC` in the
    Morpho UniV3 contract. Both related live sessions were paused to avoid
    owner nonce contention, the contract tokens were withdrawn/rescued to the
    owner, swapped through Uniswap V3 to WETH, and unwrapped to ETH. The two
    live sessions were restarted at 13:51 +08 with unchanged parameters.
    Post-operation balances: owner `0.109754624944240776 ETH` and zero
    USDC/USDT/WETH; executor/profit `0.031932748319531613 ETH`; callback
    router and Morpho UniV3 contracts zero ETH/USDC/USDT/WETH.
    At 13:55 +08, `0.05 ETH` was transferred back from owner to
    executor/profit
    (`0x0be5706023821a414b928bfbc9a3918c2533c218f11ba5b6adb83c29313bc652`)
    and the two owner-nonce live sessions were again restarted with unchanged
    parameters. Post-transfer balances: owner `0.059750036934653776 ETH`;
    executor/profit `0.081932748319531613 ETH`.
  - Updated 2026-06-17 22:46 +08 for another contract-balance consolidation.
    Callback router held `55.094346 USDC`; Morpho UniV3 held `10.478745 USDC`.
    The two owner-nonce live sessions were paused, the tokens were withdrawn /
    rescued to owner, and the requested split was executed: `35.070000 USDC`
    was swapped/unwrapped into `0.019963516542949926 ETH` for owner, while the
    remaining callback-router `20.024346 USDC` plus all Morpho
    `10.478745 USDC` were swapped/unwrapped into
    `0.017365675066666678 ETH` and transferred to executor/profit. The sessions
    were restarted at `22:46:38 +08` with unchanged live parameters. Checked
    post-operation balances: owner `0.057115960809366405 ETH`;
    executor/profit `0.090775597636093099 ETH`; callback router and Morpho
    UniV3 USDC balances both `0`.
  - A chain-event lifetime realized-profit report was generated at
    `reports/contract_lifetime_profit_actual_net_v3_20260617.csv`. Using actual
    included events, receipt gas, transaction value as actual bribe for these
    ERC20 Native paths, and per-block Uniswap V3 WETH/USDC ETH pricing, current
    realized stable net totals are about `48.015953 USD` for callback router
    and `25.922106 USD` for Morpho UniV3.
  - Updated 2026-06-18 09:00 +08 for the refreshed user-facing 6/18 Notion
    report. It now covers `36` included arbitrages across five strategies:
    gross `512.93 USD`, net `123.44 USD`, total WETH size `695.50`, Native
    buy-WETH legs `57`, Native sell-WETH legs `0`. Display values in Notion
    were rounded to two decimals; `reports/included_6_18_realized_profit_report`
    CSV/JSON keep full precision.

- `callback_router_v3v4_shadow`
  - Mode: stopped on 2026-06-11 09:21 +08 by user request.
  - Native V4 test/shadow code was removed; callback router live operation
    remains Native firm-quote default/V3.


- `callback_curve_router_live`
  - Script: `callback_curve_router_monitor.py`
  - Contract: `0x799Acc7253537D59B873Bcf3e284236764cD8B1f`
  - Mode: stopped by user request on 2026-06-10 10:25 +08.
  - Last observed live-submit parameters before stop:
  - Latest CSV observed:
    `reports/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260610_092528.csv`
  - Last observed parameters:
    - `--pre-block-seconds 6`
    - `--screen-cost-gas-units 300000`
    - `--tx-gas-limit 1100000`
    - `--priority-fee-gwei 3`
    - `--min-screen-net-quote -10`
    - `--min-submit-net-quote 0.5`
    - `--min-live-profit-quote 0.5`
    - `--skip-bundle-sim`
    - `--same-nonce-size-variants`
    - `--size-variant-multipliers 1,0.8,0.6,0.5`

- `aggregator_live`
  - Script: `aggregator_monitor.py`
  - Mode: live submit
  - Providers observed: `1inch,0x,okx`
  - Current label observed:
    `provider_top_exact_1inch_0x_okx_v2_live_restart_20260607_111909`

Again: this list can go stale. The running process and latest log are the
authoritative source for current parameters.

## Important Historical Checkpoint

- Git tag: `checkpoint/6.4-多池router跑通两笔版本`
  - Meaning: checkpoint around the version that had two included multi-pool
    router callback transactions.

## Key Findings So Far

Included router transactions:

- `0x1e7c35f47eae368f25a5657b7e5510dcb33715d57ea5436c971ab3493cca187b`
- `0xee475e89d7952fd0997b94679173668c48471a3e1fb09c00bce6f134460197c1`
- `0x0f3d69b315524c8bfd112b3d066c53d68a3f66411ef16b3538ac0cd3ccfc7569`
  - Produced by the 2026-06-11 bribe80 / priority fee 1 / pre5.5
    same-nonce size-variant router run.
- `0xa81ba2e38d1cfc6cc80dd22fce52f6473f139264c38d1c2242be07d719d4dba1`
  - Produced by the 2026-06-11 bribe80 / priority fee 1 / pre5.5
    same-nonce size-variant router run.
- `0xe20b18137d6eb2191f2050e6cd3c97dbf0647f99c635f129c436d11bf4c12d44`
  - Produced by the 2026-06-11 bribe80 / priority fee 1 / pre5.5
    same-nonce size-variant router run.
  - Note: the CSV marked all four same-nonce rows for target `25289851` as
    included, but local receipt logs identified this largest-size tx as the
    actual on-chain included transaction.

For these included transactions, local logs show the time from executable
firm-quote/calldata proxy (`ROUTER ETH_CALL OK`) to local target block seen was
about 2-3 seconds.

Included profit reporting:

- Boss-facing realized profit should use receipt/event wallet net, not the
  CSV/log expected-net field when estimated gas is involved.
- Current corrected report:
  `reports/included_all_strategies_actual_wallet_net_20260615.csv`.
- As of 2026-06-15 18:34 SGT, strict receipt/event-confirmed wallet net is
  `23.07994555540522183317424607230618330893` quote-token units, treating
  USDC/USDT as USD. Provisional fallback/log-only included net is
  `1.8038865140143681`, so the fallback-inclusive total is
  `24.88383206941958993317424607230618330893`.
- Overnight 2026-06-15/16 produced six additional receipt/event-reconciled
  included transactions across callback router and Morpho Native UniV3
  WETH/USDC. Report:
  `reports/included_actual_wallet_net_20260615_evening_to_20260616_morning.csv`.
  The strict actual wallet-net total for these six transactions is
  `23.804490537841047243664225956703878025637214603097` USDC-equivalent.
- A further callback router receipt-confirmed inclusion occurred at
  2026-06-16 08:25 +08:
  `0x2cd60f704267b4deb9aeb02d4430b2d8e73999e606e0f9b7980e65f5d77df705`.
  The receipt/event actual wallet-net estimate is about `1.284529 USDC`;
  report:
  `reports/callback_router_recent_included_actual_net_20260616.csv`.

Recent NativeCallFailed-proxy analysis:

- Proxy rule: `simBlock = targetBlock` and `gasUsed < 350k`.
- Recent sample: 53 submit groups, 193 variant failures.
- Median `last ETH_CALL OK -> target block seen`: about 10.8 seconds.
- Median `submit -> target block seen`: about 10.5 seconds.

Current working hypothesis:

- Many router misses are not primarily bribe visibility failures.
- The Native firm quote calldata often becomes stale before target block
  execution.
- Reducing quote-to-target-block time is a key lever.

## Current Open Questions

- What pre-block timing best balances quote freshness and builder visibility?
- Does same-nonce size-variant submission improve inclusion enough to justify
  extra quote/build time?
- Are smaller size variants meaningfully more robust against Native quote stale
  failures?
- Should Native quote requests pass extra params such as `expiry_time`,
  `slippage`, or multihop constraints?
- Can diagnostics expose the underlying Native router revert reason instead of
  only the wrapper `NativeCallFailed`?

## Documentation Discipline

For any material change, update:

- `docs/EXPERIMENT_LOG.md` with a timestamped entry.
- The relevant strategy file under `docs/strategies/`.
- This file if the high-level state changes.
- `docs/INCLUDED_TX_LOG.md` whenever any live method produces an on-chain
  included transaction.

# Strategy: Multi-Leg Morpho + Native Arbitrage

Status: **mainnet contract deployed with gated one-block private-submit
plumbing. `multileg_hot_live_submit` was restarted on 2026-06-15 15:09 +08 as
a Native-first fixed-USDC-grid `NU` hot loop using large borrow sizes
`50000,100000,150000,200000,250000,300000,400000,450000,500000` and a
project-first OKX lane pool over the first configured key from each of three
OKX projects. At 15:54 +08 the same loop was restarted with bounded parallel
detector batches (`batch_size=3`, lanes `p1,p2,p3`) so each batch explicitly
fans out across the three OKX project lanes. At 16:13 +08 executable OKX
slippage and detector amountOut floor were split: the current live loop uses
`MULTILEG_AGG_SLIPPAGE_BPS=50` for OKX `/swap` calldata but
`MULTILEG_AGG_DETECTOR_FLOOR_SLIPPAGE_BPS=0` for detector net, while final
mainnet `eth_call` plus on-chain BalanceCheck remain mandatory before private
submit. On 2026-06-16 22:25 +08 the live watchdog was restarted to correct the
detector gas model to `ETH=1900`, `gas_units=2000000`, `base_fee=1.5 gwei`,
and detector/submit priority `1 gwei`. The broad
`multileg_live_shadow` simulation loop was stopped on 2026-06-14 23:07 +08.
On 2026-06-16 22:49 +08, `multileg_fork_anvil` was stopped on user request and
its explicit log `logs/multileg_fork_anvil.log` was deleted. On
2026-06-16 23:18 +08, `multileg_hot_live_submit` was stopped on user request.
On 2026-06-16 23:48 +08 it was restarted with a narrower `NU`
coarse/refine grid (`150k,200k,250k`, then `best +/-25k` only after a
detector-positive coarse sample), bribe share `60%`, explicit
margin/min-profit `0.5 USDC`, and an executor/submit-only strict two-pass
BalanceCheck gate: first `eth_call + estimate_gas`, then raise
`minProfitDelta` to gas + planned builder payment + margin, then require a
second `eth_call` before signing/private submit. Every private submit still
requires explicit live gates. Overnight result check on 2026-06-17 found one
included pre-strict fixed-grid multi-leg `NU` transaction at 23:03 +08
(`0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`,
target `25330855`, size `100000 USDC`, detector net `9.4859 USDC`), while the
new 23:48 coarse/refine strict-gate run produced detector positives at 03:00
and 03:02 but refused both before signing because final mainnet `eth_call`
failed with BalanceCheck-style revert payload `0x1abb4fbd`. On 2026-06-17
11:50 +08 the active coarse grid was expanded to
`50k,100k,150k,200k,250k`, refine remained `best +/-25k`, detector priority
was set to `0 gwei`, and submit priority remained `1 gwei`. On 2026-06-17
11:55 +08 bribe share was raised to `80%` with the rest of the live setup
unchanged. On 2026-06-17 15:08 +08, the detector gained a dynamic OKX-route
gas screen: detector gas units now use `1.3 * OKX swap gas_estimate`, latest
block base fee, `1 gwei` priority fee, and Native WETH/USDC mid ETH price when
available. On 2026-06-17 15:20 +08, after OKX support indicated about
`200ms` block-data latency, the hot loop was restarted with
`MULTILEG_POST_OBSERVED_BLOCK_DELAY_SECONDS=0.4`, so OKX candidate detectors
start about `400ms` after the local process observes a new block. On
2026-06-17 15:28 +08, the submit path was corrected to the intended two-pass
strict gate: first mainnet `eth_call` uses the candidate dynamic-gas/bribe/
margin gate, then the first pass `estimate_gas` is used to rebuild base params
with an `estimateGas + planned builder payment + margin` gate for a second
required `eth_call` before signing/private submit
(`MULTILEG_STRICT_PROFIT_GATE_MODE=candidate_then_estimate`).**
Owner line: independent. Does not touch the callback router, curve router, or
aggregator live strategies.

## 0A. Self-Developed Router

Added 2026-06-17 17:36 +08 as a shadow-only OKX-replacement research path. It
does not modify or restart the active `multileg_hot_live_submit` watchdog and
does not modify or restart the active `multileg_hot_live_submit` watchdog.
As of 2026-06-18 02:28 +08, this line also has its own isolated mainnet
contract and independent `multileg_selfdev_router_live` session; it remains
separate from the OKX multi-leg live process.

Files:

- `optimizer/multileg_self_developed_router.py`
- `scripts/multileg_self_developed_router_shadow.py`
- `scripts/multileg_self_developed_router_submit_once.py`
- `scripts/multileg_self_developed_router_shadow_loop.py`
- `executor/multileg_self_developed_router_executor.py`
- `contracts/src/MultiLegSelfDevelopedRouterArb.sol`
- `contracts/script/DeployMultiLegSelfDevelopedRouterArb.s.sol`
- `contracts/test/MultiLegSelfDevelopedRouterArb.t.sol`
- `tests/test_multileg_self_developed_router.py`
- `tests/test_multileg_self_developed_router_executor.py`

Scope:

- Direction is Native-first `NU`: Native firm quote `USDC -> WETH`, then a
  self-developed `WETH -> USDC` router.
- Router v1 treats three Uni V3 `USDC/WETH` pools and three Uni V3
  `DAI/WETH -> LitePSM -> USDC` paths as six virtual `WETH -> USDC` venues.
  The DAI/LitePSM path is normalized into USDC units, with LitePSM `tout` and
  USDC pocket capacity read from chain.
- Sizing uses WETH target grid
  `0.2,1,5,10,15,20,25,30,40,50,60,70,80,90,100`, then refines the more
  promising side of the coarse best with `REFINE_MAX_POINTS=20`.
- The first profit model is intentionally `router_usdc_out - native_usdc_in`,
  no gas and no bribe. Best point confirmation fetches a Native exact-in firm
  quote and reprices the self-developed router using the actual
  `firm_quote.amountOut`.
- Execution v1 is intentionally isolated from the existing OKX aggregator
  contract. `MultiLegSelfDevelopedRouterArb` only supports the current `NU`
  shape: Morpho borrows USDC, Native firm quote turns USDC into WETH, Uni V3
  pool callbacks sell WETH into direct USDC and DAI outputs, LitePSM converts
  DAI to USDC, Morpho is repaid, and surplus USDC is swept to the configured
  profit receiver.
- On-chain loss protection is the final USDC balance check:
  `USDC balance >= startUsdc + flashAmount + minProfitDelta`. The Python
  executor sets `minProfitDelta` to `estimated gas cost + planned coinbase
  bribe + live margin`, so a token-level profit that cannot cover gas/bribe
  should fail before signing or in final `eth_call`.
- Gas/bribe defaults for this line are separate from the OKX live process:
  screen gas price is `latest_base_fee * 1.01 + 1 gwei`, bribe share is `70%`,
  default screen gas units are `900000`, default tx gas limit is `1200000`,
  default live margin falls back to `MULTILEG_ANCHORED_MARGIN_USDC` or
  `0.5 USDC`.

First run:

- Command:
  `/Users/wangjiashu/quant_env/bin/python -u scripts/multileg_self_developed_router_shadow.py --firm-quote --label self_developed_router_shadow_firmquote`
- Diagnostics:
  `diagnostics/multileg_self_developed_router_shadow_firmquote_20260617_173539.json`
  and
  `diagnostics/multileg_self_developed_router_shadow_firmquote_20260617_173539.csv`.
- Result: best scanned point was `0.2 WETH`; Native firm quote confirmed
  `354.466112 USDC -> 0.200033514 WETH`; router repricing returned
  `354.339002 USDC`, so `profit_no_gas=-0.127110 USDC`. The allocation was
  mostly direct Uni V3 `USDC/WETH 0.01%` with a small marginal tail through
  `DAI/WETH 0.05% -> LitePSM`.
- Test: `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_self_developed_router` passed `3/3`.

2026-06-18 execution update:

- Contract compilation and targeted tests passed:
  `forge test --match-contract MultiLegSelfDevelopedRouterArbTest -vv`
  passed `5/5`.
- Python targeted tests passed:
  `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_self_developed_router
  tests.test_multileg_self_developed_router_executor` passed `5/5`.
- One-shot gate script
  `scripts/multileg_self_developed_router_submit_once.py` ran shadow-only and
  wrote
  `diagnostics/multileg_selfdev_submit_once_shadow_20260618_000506.json`.
  The sampled market was negative after screen gas/bribe/margin:
  `status=not_profitable_after_screen_gas_bribe_margin`, gross
  `-0.335496 USDC`, planned gas `2.427119 USDC`, bribe `0`, min delta
  `2.927119 USDC`.
- Earlier independent tmux session `multileg_selfdev_router_shadow` ran
  `scripts/multileg_self_developed_router_shadow_loop.py --no-live-submit`.
  It started about `7s` before the target block, light-refreshed pool state
  each round, full-refreshed every `120s`, and fetched Native firm quotes only
  when the no-gas scan was positive. It was shadow-only before contract
  deployment. First checked firm-quote-positive round (`target=25338364`) was
  correctly filtered before eth_call/submit: no-gas best `+0.116446 USDC`,
  firm-quote gross `+0.058850 USDC`, screen gas `2.306694 USDC`, min delta
  `2.806695 USDC`.
- At 2026-06-18 02:28 +08, stopped only
  `multileg_selfdev_router_shadow`, verified the deploy wallet as
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`, and deployed
  `MultiLegSelfDevelopedRouterArb` on mainnet at
  `0x713710Eca11FBd5a1929AEE579ABcDf7071dcd39`. Deploy tx:
  `0x935e4cc3e32cbd106cff8aa85812fdd26628606ebd851f314ba467c7bec8717d`.
  Post-deploy checks confirmed owner/executor/profit receiver
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`, observed Native router
  `0xa540ec8C73322200d68E1B86c471A5C850854f22`, and the six v1 Uni V3 pools are
  allowlisted; contract is unpaused.
- `.env.local` now carries the public self-developed router contract address,
  executor EOA, profit receiver, and `SELF_DEVELOPED_ROUTER_PRIVATE_KEY_ENV`.
  No secret values are recorded in docs.
- New independent live session `multileg_selfdev_router_live` runs
  `scripts/multileg_self_developed_router_shadow_loop.py --live-submit` with
  contract `0x713710Eca11FBd5a1929AEE579ABcDf7071dcd39`, from/profit receiver
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`, `AGG_PRIVATE_KEY`,
  `pre_target_seconds=7`, `full_refresh_seconds=120`, bribe share `0.70`,
  priority fee `1 gwei`, screen gas `900000`, gas multiplier `1.15`, tx gas
  limit `1200000`, min live profit `0.5 USDC`, output slippage buffer
  `20 bps` as of 2026-06-18 10:12 +08, and live/private submit gates.
  The required live path is first `eth_call`, `estimateGas`, rebuild
  `minProfitDelta = estimated gas + planned bribe + margin`, second
  `eth_call`, then private submit only.
- First live run exposed an executor error-handling bug: a custom-error revert
  from the first `eth_call` raised a Python traceback. The executor, live loop,
  and one-shot submit script were patched so `eth_call`/`estimateGas` failures
  become diagnostic statuses and cannot proceed to submit. After restarting
  only `multileg_selfdev_router_live`, target `25339059` wrote
  `diagnostics/multileg_selfdev_shadow_loop_20260618_022742_target25339059.json`
  with `status=eth_call_1_failed` and no crash. That candidate had gross
  `5.445723 USDC`; screen min delta was `4.917315 USDC`, composed of planned
  gas `2.017695`, planned bribe `2.399620`, and margin `0.5`, but it was
  rejected before `estimateGas`/submit because the first `eth_call` failed.
- At 2026-06-18 10:12 +08, the running self-developed router was restarted
  with `SELF_DEVELOPED_ROUTER_OUTPUT_SLIPPAGE_BPS=20` after post-deploy
  diagnostics showed positive-gross samples failing on too-strict per-leg
  `minAmountOut`. This loosens per-leg and aggregate router-output guards only;
  final BalanceCheck `minProfitDelta = gas + planned bribe + margin` remains
  strict. The restarted log is
  `logs/multileg_selfdev_router_live_pre7_bribe70_twocall_gas101_prio1_outslip20_20260618_101126.log`.
- Target `25342408` decoded an `InsufficientLegOutput` on
  `0xC2e9F25Be6257c210d7Adf0D4Cd6E3E881ba25f8`
  (`DAI/WETH 0.01% -> LitePSM` virtual route). This error comes from the Uni V3
  `WETH -> DAI` leg before LitePSM is called, not from the `DAI -> USDC`
  LitePSM conversion. The observed DAI output was `2753.603811627077` versus
  minimum `2756.084514692347`, short `2.4807030652702458 DAI`; exact
  historical `debug_traceCall` cannot be replayed from that saved diagnostic
  because the self-developed loop did not persist the full `executeArb` call
  object or full Native firm-quote calldata for the failed `eth_call`.
- At 2026-06-18 16:03 +08, the self-developed executor and loop were patched so
  future `eth_call_1_failed` and `eth_call_2_failed` diagnostics persist the
  full self-developed `executeArb` call object and full Native firm-quote
  calldata under `calldata_diagnostics`. The independent live session was
  restarted only for this line; current log:
  `logs/multileg_selfdev_router_live_pre7_bribe70_twocall_gas101_prio1_outslip20_savecalldata_20260618_160245.log`.
  Current bribe share remains `0.70`; planned bribe is `70%` of post-screen-gas
  profit and is included in `minProfitDelta = gas + planned bribe + margin`.
  Recent ordinary first-eth-call failure rounds completed in about `0.8-1.5s`,
  while the target `25342522` two-eth-call private-submit path passed both
  `eth_call`s, submitted, missed inclusion, and wrote summary elapsed
  `13057ms` including target-block wait.
- At 2026-06-18 16:09 +08, the self-developed live loop was restarted with
  `pre_target_seconds=5.5` and bribe share `0.80`. Current log:
  `logs/multileg_selfdev_router_live_pre55_bribe80_twocall_gas101_prio1_outslip20_savecalldata_20260618_160855.log`.
  First observed post-restart round confirmed `pre_target=5.50s` and completed
  target `25343159` in `894ms` with no firm quote. All other strict protections
  remained unchanged, including output slippage `20 bps`, failed-eth-call
  calldata persistence, first `eth_call`, `estimateGas`, strict
  `minProfitDelta = gas + planned bribe + margin`, second `eth_call`, and
  private-submit gates.
- Current screen gas evidence is thin but not arbitrary: the only
  self-developed sample that reached `estimateGas` so far is target `25342522`
  with raw `estimate_gas=788785`; applying the configured strict multiplier
  `1.15` gives `907103`, close to the live screen value `900000`. If screen gas
  is lowered, `800k-850k` is the evidence-backed range for a less conservative
  first screen, while the second strict gate should continue to use live
  estimateGas plus multiplier before submit.
- At 2026-06-18 16:20 +08, the self-developed live loop was restarted with
  `SELF_DEVELOPED_ROUTER_SCREEN_GAS_UNITS=800000`, keeping
  `pre_target_seconds=5.5`, bribe share `0.80`, output slippage `20 bps`, and
  all strict gates. Current log:
  `logs/multileg_selfdev_router_live_pre55_bribe80_twocall_screen800k_gas101_prio1_outslip20_savecalldata_20260618_162013.log`.
- The target `25342522` submitted/missed sample's router allocation was
  `39.006702123821 WETH` total: `36.9 WETH` (`94.60%`) through direct
  `USDC/WETH 0.05%` at `0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640`,
  `1.906702123821 WETH` (`4.89%`) through direct `USDC/WETH 0.01%` at
  `0xE0554a476A092703abdB3Ef35c80e0D76d32939F`, and `0.2 WETH` (`0.51%`)
  through `DAI/WETH 0.05% -> LitePSM` at
  `0x60594a405d53811d3BC4766596EFD80fd545A270`. This sample was dominated by
  direct USDC pools, not the DAI/PSM route.

2026-06-18 reporting update:

- The refreshed cross-strategy included report now includes three
  `MultiLegMorphoNativeArb` txs for contract
  `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`:
  `0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`,
  `0x0554809a5018ede40b20c165b0a8f1ccd228eec36b73bb0d29319ddcb13da455`,
  and
  `0x13bdc79458d09369466bbe8c39f1dcce8e04f551a438036779e15809e538d123`.
  Under the report's realized-profit convention, this line totals gross
  `197.25 USD`, net `27.41 USD`, total Native-buy WETH size `156.14`, and
  three Native-buy legs. The Notion-facing report rounds display values to two
  decimals while the CSV/JSON outputs preserve full precision.

## 0. Data Locations And Query Hygiene

The multi-leg hot loop writes a lot of per-candidate diagnostics. Do not
full-scan `diagnostics/` by default when answering routine status questions.
On 2026-06-16, simple `find` / `ls` scans over `diagnostics/` were slow enough
to hang interactive responses, which confirms the directory has become the
main local data-volume bottleneck.

Current live data locations:

- Hot-loop log:
  `logs/multileg_hot_live_submit_native_first_nu_fixedgrid_50k_100k_150k_200k_250k_300k_400k_450k_500k_okx3p_parallel3_okxslip50_detfloor0_gas2m_base15_eth1900_prio1_stop05_<timestamp>.log`
- Per candidate detector CSV:
  `diagnostics/multileg_hot_block_<YYYYMMDD_HHMMSS>_<label>.csv`
- Per candidate detector JSONL. Default mode is `MULTILEG_JSONL_MODE=auto`:
  ordinary non-positive candidates keep only a compact route summary with
  calldata stripped, while any detector-positive `net_profit_usdc > 0`
  candidate keeps the full calldata payload, even if it is later rejected by a
  route/gate reason:
  `diagnostics/multileg_hot_block_<YYYYMMDD_HHMMSS>_<label>.jsonl`
- Per candidate summary:
  `diagnostics/multileg_hot_block_<YYYYMMDD_HHMMSS>_<label>_summary.json`
- Positive candidate private-submit summary:
  `diagnostics/multileg_hot_block_submit_<YYYYMMDD_HHMMSS>_<label>_summary.json`
- Async missed-submit `debug_traceCall` diagnostics, generated only after a
  live private submit misses. The submit script saves an unsigned exact
  `executeArb` call object and a background worker traces both `target-1` and
  `target`, summarizing ERC20 transfers by route step:
  `diagnostics/multileg_missed_traces/multileg_missed_trace_input_*.json` and
  `diagnostics/multileg_missed_traces/multileg_missed_trace_result_*.json`.
- Fork replay summary when used:
  `diagnostics/multileg_hot_block_replay_<YYYYMMDD_HHMMSS>_<label>_summary.json`

Query discipline:

- For current state, first read `tmux list-sessions`, `ps aux`, and the latest
  hot-loop log tail. This answers whether the loop is alive, whether OKX
  rate-limit appears, whether positives/submits happened, and whether bundles
  were included/missed.
- For profit/submit status, prefer `*_summary.json` files and CSV rows. Avoid
  reading JSONL unless calldata, OKX route protocols, or per-leg executable
  metadata is specifically needed.
- For historical summaries, filter by the active log timestamp or an explicit
  time window. Avoid `find diagnostics` or `ls -lt diagnostics` over the whole
  directory during normal Q&A.
- For data-size questions, use bounded top-level directory stats or targeted
  log/report sizes. A full `diagnostics/` size/count scan is allowed only when
  the user explicitly asks for storage maintenance or archival work.
- Historical top-level `diagnostics/*.jsonl` files older than 10 minutes were
  deleted on 2026-06-16 to remove old calldata-heavy candidate payloads. CSV,
  `*_summary.json`, submit summaries, logs, reports, and traces were left in
  place. From 2026-06-16 onward, detector JSONL defaults to auto-compaction:
  full calldata is saved for every detector-positive `net_profit_usdc > 0`
  candidate so route/path failures such as Euler-style venue issues remain
  debuggable; ordinary non-positive samples should be analyzed from CSV plus
  compact route summaries.

## 1. Strategy Thesis

The existing lines look for a single pool that is obviously mispriced (Native vs
one Uniswap pool). This line targets the opposite shape: **several small edges
that are individually too thin to trade, but profitable when chained inside one
atomic transaction** funded by a free Morpho Blue flash loan.

A typical chain stacks:

- a cheap stablecoin conversion (aggregator / LI.FI),
- a low-slippage USDC/DAI conversion through the Maker/Sky **LitePSM** (1:1, no
  slippage, fee commonly zero),
- buying WETH cheaply (Uniswap V3/V4 or aggregator),
- selling WETH into **Native PMM / CreditVault** depth, which is the deepest,
  best-priced outlet in the reference transactions.

Because Morpho flash loans are free and the contract can also be pre-funded with
working capital, the whole basket is repaid and swept home at the end. Profit is
accounted as a **multi-token basket**, not a single token.

## 2. Reference Transaction Findings

Evidence priority follows `AGENTS.md`: local logs/diagnostics, then chain/trace,
then docs. The following were analyzed previously (see
`docs/EXPERIMENT_LOG.md` and `docs/strategies/native-aggregator.md`) and drive
this design.

Primary reference — `0x4c86576fd753ec546f8a185c1e417754e5fe42eafae199331653315da694a751`:

- Morpho Blue flash liquidity, custom bot proxy, selector `0x601881f3`.
- Legs include LI.FI / DexAggregator, LitePSM / Sky PSM, DAI/WETH, and the
  Native path `WETH -> NativePmmAdapterV3 -> Native CreditVault -> USDT`
  (`118.41897422 WETH -> 179,005.588946 USDT`).
- Paid **zero priority fee** but made a **direct `0.081815492829 ETH` payment to
  Titan Builder** — so the economic model is *direct builder payment*, not
  "no builder incentive".

Reverse-direction reference — `0xb5ae8be5c941a65fa84d04c1b6769c3b78125bd1333b08580225057395e67167`:

- `USDC -> Native CreditVault -> WETH -> Uniswap V3 USDC/WETH 0.05% -> USDC`
  (`287,869.289034 USDC` buys `142.77602080 WETH`, sold for `287,854.607743 USDC`).
- Confirms Native can be the **WETH acquisition** leg with Uniswap as the exit.
- Zero priority fee, direct `0.010288510195 ETH` payment to BuilderNet.

Other references (same family): `0x36f8a3...`, `0xb30b96...`, `0x51ebbc...`.

Lessons encoded into this line:

1. One Morpho flash callback can host many heterogeneous legs.
2. Native PMM/CreditVault is the key depth/pricing leg, not routing noise.
3. Builder incentive is a **direct coinbase/builder payment**, sized from net
   edge, with zero priority fee — both must be modeled in profit.
4. Profit can land across multiple tokens; accounting must value a basket.

## 3. Template Families (bounded "Template-Family Search")

This line deliberately avoids an unconstrained graph search. The detector starts
from two finite families with controlled variants, then applies
Native-constrained graph rules. **Native is a required major leg in every
candidate**, and candidates with a missing, dust-sized, or too-small Native share
are rejected before execution planning.

**Family A — Native is the final WETH outlet**

```
stable in (USDT / USDC)
  -> hot path:
       USDT -> DexAggregator -> WETH
  -> research/shadow stable-to-DAI prefixes:
       USDC -> LitePSM -> DAI
       USDT -> DexAggregator -> USDC -> LitePSM -> DAI
       USDT/USDC -> DexAggregator -> DAI
  -> optional DAI/WETH via Uni V3 / V4 / aggregator
  -> Native WETH -> USDT/USDC                    [required]
```

Allowed variants: USDC/USDT input switch via `--family-a-input-tokens`; direct
aggregator-to-WETH is the compressed hot path; direct aggregator-to-DAI and
explicit LitePSM prefixes compete as research/shadow peers; DAI/WETH venue
choice is modeled as a bounded peer set (currently Uni V3 fee tiers and
DexAggregator exact-swap; Uni V4 remains a stub until fork-verified);
WETH-sell size variants; partial split across V3/V4/Native (Native must remain
the major/necessary leg); multi-token leftovers counted in the profit basket. In
strict mode, aggregator prefixes and DAI/WETH aggregator routes that appear to
contain Native are rejected so the final Native outlet stays explicit and
controllable.

**Family B — Native acquires WETH, Uni exits**

```
stable in
  -> Native / CreditVault buys WETH             [required]
  -> Uni V3 / V4 / aggregator sells WETH
  -> stable out
```

Allowed variants: Uni V3 fee tiers; Uni V4 pool variants; USDC/USDT final
choice; size grid; optional small working-capital top-up.

**Family AN — Native-anchored stable borrow hot path**

```
lock Native firm quote first:
  N WETH -> M USDT
then acquire WETH:
  borrow/spend <= M - gas - planned bribe - margin USDT
  -> OKX/DexAggregator -> at least N WETH
then execute locked Native calldata:
  N WETH -> M USDT
```

Current implementation uses the WETH grid
`5,10,15,20,25,30,40,50,60,80,100,150`, locks Native `WETH -> USDT` firm quote
inside the detector, and writes the locked Native target/calldata/value into
JSONL for fork replay/executor consumption. `margin` is set to `5 USDT` by
default and is treated as post-bribe safety profit. Because bribe is a share of
post-gas edge, the detector reserves `margin / (1 - bribe_share)` before sizing
the OKX acquisition budget.

**Family AR — reverse WETH-borrow hot path**

```
borrow N WETH from Morpho
  -> OKX/DexAggregator sells N WETH -> USDT
  -> Native / CreditVault buys back at least N WETH
  -> repay WETH; keep USDT/WETH surplus
```

Current implementation scans WETH sizes, sets `flashToken=WETH`, uses an
executable OKX/DexAggregator exact-in `WETH -> USDT` quote, then locks Native
`USDT -> WETH` calldata for the conservative post-gas/post-margin budget. The
candidate is rejected if Native buys back less WETH than the Morpho repayment
amount. Unlike Family A/AN, the final route token is WETH but the primary profit
token is usually USDT, so executor profit gates read `profit_basket_usdc` and
gate the best positive profit token rather than blindly gating the final leg's
token.

**Family NW — Native-first WETH-borrow mirror**

```
borrow N WETH from Morpho
  -> lock + execute Native firm quote: N WETH -> M USDC
  -> OKX/DexAggregator exact-in: M USDC -> WETH
  -> repay N WETH; keep WETH surplus
```

This path is designed for the new Native firm-quote assumption: Native is no
longer the stale/uncertain final leg. The detector locks Native first, then
uses the OKX/DexAggregator executable swap output floor as the conservative
repayment source. The candidate is rejected if the final WETH floor is below
the Morpho WETH repayment amount, and the on-chain balance gate still requires
`flashAmount + minProfitDelta` in WETH before Morpho pulls repayment.

**Family NU — Native-first USDC-borrow mirror**

```
borrow N USDC from Morpho
  -> lock + execute Native firm quote: N USDC -> WETH
  -> OKX/DexAggregator exact-in: all WETH -> USDC
  -> repay N USDC; keep USDC surplus
```

This is the opposite inventory direction. The detector borrows/states size in
USDC, executes Native as the explicit WETH source, then uses OKX/DexAggregator
as the final USDC repayment leg. The OKX output floor must exceed the USDC
flash repayment plus the configured profit/margin delta.

## 4. Native's Role

Native is treated as the inventory source/sink, consistent with its credit-based
PMM model (`native.docs`): the Credit Pool supplies inventory and PMMs settle
atomically through the Swap Engine. In Family A and AN Native is the WETH
**sell** outlet; in Family B Native is the WETH **buy** source. In `NW` and
`NU`, Native is intentionally the first locked route step, and OKX/DexAggregator
is the final mutable leg. Older Family A/B shadow paths may still price Native
from the read-only `feeds/native_rfq.py` orderbook and build `/firm-quote`
calldata in the executor. The Native-first paths lock the Native firm quote in
the detector and carry the exact router calldata through JSONL so fork replay/
executor uses the same signed Native order instead of refreshing it later.

## 5. Contract Architecture

`contracts/src/MultiLegMorphoNativeArb.sol` — a **venue-agnostic** executor.
Adding a venue means adding an off-chain calldata builder and allowlisting an
address; the contract does not change.

Core flow:

- `executeArb(ExecuteParams)` (owner or authorized executor only):
  - if `flashAmount > 0`: `morpho.flashLoan(flashToken, flashAmount, …)` →
    `onMorphoFlashLoan` runs the steps, approves repayment, runs the balance
    check; Morpho pulls the repayment after the callback returns.
  - if `flashAmount == 0`: working-capital-only mode (no flash, no repay).
  - after settlement: pay the builder, then sweep the basket to the receiver.
- `RouteStep { target, value, callData, approveToken, approveSpender,
  approveAmount, descriptionHash }` — generic CALL with an exact, auto-reset
  approval.
- `BalanceCheck { tokens[], minFinalBalance[], profitReceiver, sweepTokens[] }`
  — multi-token profit gate + sweep list (`address(0)` represents native ETH).
- `BalanceCheck` can now snapshot execution-start balances and require
  `final >= start + minProfitDelta + flashRepayIfSameToken`. This is the
  baseline protection for pre-funded working capital.
- `ExecuteParams.requiredTarget` is an optional on-chain guard used by the
  executor to require that a Native firm-quote/router target appears in the
  route steps.
- Direct builder payment: `builderRecipient` (0 ⇒ `block.coinbase`),
  `builderPaymentWei`, hard-capped by `maxBuilderPaymentWei`.
- The executor includes `USDC/USDT/DAI/WETH/address(0)` in generated balance
  checks and sweeps. ETH is not an ERC20 allowlist item; the contract treats
  `address(0)` specially for native ETH balances.

Events: `RouteExecuted`, `StepExecuted`, `ProfitChecked`, `Swept`,
`BuilderPayment` (+ admin events).

Confirmed mainnet addresses seeded by
`contracts/script/DeployMultiLegMorphoNativeArb.s.sol`:

| Role | Address | Source |
|---|---|---|
| Morpho Blue | `0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb` | Morpho docs / Etherscan |
| LI.FI Diamond | `0x1231DEB6f5749EF6cE6943a275A1D3E7486F4EaE` | Etherscan |
| LitePSM USDC | `0xf6e72Db5454dd049d0788e411b06CfAF16853042` | Sky docs / Etherscan |
| Uni V3 SwapRouter | `0xE592427A0AEce92De3Edee1F18E0157C05861564` | Uniswap |
| Uni V4 PoolManager | `0x000000000004444c5dc75cB358380D2e3dE08A90` | Uniswap deployments |
| 1inch v6 | `0x111111125421cA6dc452d289314280a0f8842A65` | repo / Etherscan |
| 0x AllowanceHolder | `0x0000000000001fF3684f28c67538d4D072C22734` | repo / Etherscan |
| OKX router / DexRouter / approve | `0x5E1f…48cC` / `0x28b1…a183` / `0x40aA…cD7f` | repo / live quote |
| NativeRouter V4 | `0x8a2ddc0461Fcf96F81a05529Bed540d4f1eb2a00` | user-confirmed Native mainnet address |
| NativeRouter V3 | `0xa540ec8C73322200d68E1B86c471A5C850854f22` | user-confirmed Native mainnet address / live firm quote |
| Native CreditVault | `0xe3D41d19564922C9952f692C5Dd0563030f5f2EF` | user-confirmed Native mainnet address |

OKX DEX Aggregator EVM swaps can return a swap call target different from the
ERC-20 approval spender. This is expected per OKX's approve/swap API shape. The
multi-leg `RouteStep` supports separate `target` and `approve_spender`, so this
does not block multi-leg execution, although it was unsupported by the older
single-aggregator contract path.

The OKX/aggregator route guard excludes the known Native mainnet addresses above
so Native cannot be hidden inside an aggregator leg. Native must appear as an
explicit `RouteStep` and the executor sets `requiredTarget` to the Native router
used by that step.

The Native router target is added via `setAllowedTarget`/`setAllowedSpender`
once confirmed from a firm-quote `txRequest.target` (not hard-coded).

Current mainnet deployment:

- `MultiLegMorphoNativeArb`:
  `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`
- Owner: `0xD5AD1C2584800BF2a1b4415C1e49F53A37823E45`
- Authorized executor / `.env` `MULTILEG_EXECUTOR_EOA`:
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`
- Profit receiver / `.env` `MULTILEG_PROFIT_RECEIVER`:
  `0xaaF5fb7D2C82A3371395eB2367A33a143aBBd8a8`
- Observed Native firm-quote router target/spender allowlisted:
  `0xa540ec8C73322200d68E1B86c471A5C850854f22`
- Live private submit remains disabled unless the explicit gates
  `MULTILEG_HOT_LIVE_SUBMIT=1`, `MULTILEG_I_UNDERSTAND_LIVE=1`, and
  `MULTILEG_ENABLE_PRIVATE_SUBMIT=1` are set.
- First live hot-loop session: `multileg_hot_live_submit`, started
  2026-06-09 17:52 +08 after stopping the old
  `multileg_hot_shadow_replay` session. It runs only
  `A.USDT.AGG_WETH.NATIVE_USDT`, OKX-only, deployed contract taker
  `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`, size grid `2500,5000`,
  `quote_max_age_ms=24000`, `min_net_usdc=0`, zero priority fee, skip bundle
  simulation, and process-local live gates enabled. A positive detector result
  must still pass final mainnet `eth_call` before a private bundle is sent.
- At 2026-06-09 17:55 +08, the same `multileg_hot_live_submit` session was
  restarted with the size grid changed to `100000,150000`; other live gates and
  route controls remained the same.
- At 2026-06-10 00:06:53 +08, `multileg_hot_live_submit` was restarted with
  dual block-timed hot scan specs. It scans:
  - `A`: `A.USDT.AGG_WETH.NATIVE_USDT`, size grid `100000,150000`.
  - `AR`: `AR.WETH.AGG_SELL_WETH.NATIVE_BUY_WETH_USDT`, size grid `5,10`.
  The loop runs both specs inside the same target-block window, compares
  positive candidates by `best_net_profit_usdc`, and sends only the single best
  positive candidate through final mainnet `eth_call` / private submit. It does
  not yet build a two-transaction bundle or submit both directions
  simultaneously.
- At 2026-06-10 17:04 +08, the hot loop was restarted with
  `OKX_DISABLE_RFQ=false`, enabling OKX RFQ/off-chain maker routes for the
  same A/AR specs. The OKX Native-like address exclusion remains enabled, so
  Native should still be an explicit route step rather than hidden inside OKX.
  Early samples show broader OKX route sources and slightly better A-direction
  net, but no positive candidate yet; AR remains blocked by WETH repayment
  underfill. OKX 429s appeared in early RFQ-enabled scans.
- At 2026-06-11 15:54 +08, the hot loop was restarted onto
  `MULTILEG_NATIVE_FIRST_MODE=1` after fixing the hot-loop async client
  lifecycle. It scans Native-first `NW`/`NU` with OKX-only aggregator legs, RFQ
  enabled, zero priority fee, `MULTILEG_BRIBE_SHARE=0.5`,
  `MULTILEG_ANCHORED_MARGIN_USDC=5`, `quote_max_age_ms=24000`,
  `pre_target_s=11`, `stop_before_s=1`, multipliers `1,1.25,1.5,1.75`,
  candidate cadence `1s`, and `MULTILEG_AGG_SLIPPAGE_BPS=0` /
  `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`. First observed rounds produced `NU`
  candidates only with `status=none`; no private submit had fired in the
  checked sample.
- At 2026-06-11 16:22 +08, Native-first hot planning was changed to use
  `MULTILEG_NATIVE_FIRST_FALLBACK_WETH` (`0.2 WETH` in the live restart) when
  either side's local Uni/Native prior has no best candidate. This makes both
  `NW` and `NU` enter Native firm-quote + OKX executable validation instead of
  dropping a direction before the real aggregator leg is checked. The first
  full observed round produced eight candidates per target block and no
  positive candidate / private submit.
- At 2026-06-11 17:00 +08, the one-candidate multi-leg private submit script
  was changed to persist detailed one-block relay results instead of only an
  included/missed boolean. Future submit summaries include the configured
  Flashbots-like relay submissions, bundle hashes, bloXroute submission state,
  per-relay wait results, and included relay(s). The underlying submit path
  already fans out to `FLASHBOTS_RELAY_URLS` (defaulting to Flashbots, Beaver,
  and Titan via `TITAN_RELAY`) plus bloXroute when configured. The script also
  accepts an explicit `--nonce` so a later hot-loop batch submitter can build
  same-nonce size variants without relying on pending-nonce coincidence.
- At 2026-06-11 20:51 +08, the running `multileg_hot_live_submit` watchdog was
  restarted after executable positive `NU` candidates were observed but rejected
  by the previous `5 USDC` margin. The live margin is now
  `MULTILEG_ANCHORED_MARGIN_USDC=0.5`; the new log confirmed
  `anchored_margin_usdc=0.5`. Other Native-first parameters were intentionally
  left unchanged.
- At 2026-06-12 11:36 +08, the Native-first local prior was changed to mirror
  the callback router's pool-state hygiene: startup still performs a full
  `uni.initialize()`, each hot window still performs a light
  slot0/current-tick/active-liquidity refresh, and a periodic full refresh now
  reloads initialized ticks plus liquidityNet every
  `MULTILEG_NATIVE_FIRST_FULL_REFRESH_SECONDS` seconds, default `120`. The
  running `multileg_hot_live_submit` watchdog was restarted with
  `MULTILEG_NATIVE_FIRST_FULL_REFRESH_SECONDS=120`; the new log label includes
  `fullrefresh120`.
- At 2026-06-12 14:38 +08, the running `multileg_hot_live_submit` watchdog was
  restarted as **Native-first NU only** after the EulerSwap failure diagnosis.
  `MULTILEG_NATIVE_FIRST_DIRECTIONS=NU` now suppresses the WETH-borrow `NW`
  side in live hot mode while keeping the code path available for later. The
  OKX client now calls `get-liquidity` when needed, caches the result, matches
  denied dex names by normalized substring (`euler` by default), and appends
  the matched ids to `excludeDexIds` for every OKX `/quote` and `/swap`
  request. A detector-side route denylist also rejects any returned aggregator
  protocols containing denied names, so `excludeDexIds` and JSON route
  inspection act as two layers of protection.
- At 2026-06-12 16:59 +08, the current NU-only live watchdog was restarted with
  `MULTILEG_PRIORITY_FEE_GWEI=1`, multipliers
  `1,1.25,1.5,1.75,2,2.25`, and
  `MULTILEG_STOP_BEFORE_TARGET_SECONDS=0.5`. It continues to use OKX RFQ,
  Euler denied dex ids, `MULTILEG_AGG_SLIPPAGE_BPS=50`,
  `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`, bribe share `0.5`, margin `0.5 USDC`,
  fallback `0.2 WETH`, and full refresh `120s`.
- At 2026-06-16 22:25 +08, only the running `multileg_hot_live_submit`
  watchdog was restarted to replace the stale detector gas defaults. Current
  live detector/submit gas env is `MULTILEG_ETH_PRICE=1900`,
  `MULTILEG_GAS_UNITS=2000000`, `MULTILEG_BASE_FEE_GWEI=1.5`,
  `MULTILEG_PRIORITY_GWEI=1`, and `MULTILEG_PRIORITY_FEE_GWEI=1`. This models
  roughly `9.5 USDC` gas cost before bribe/margin for detector net. The
  fixed-grid `NU` setup, OKX three-project lanes, parallel batch size `3`,
  RFQ enabled, Euler denylist, OKX `/swap` slippage `50bps`, detector floor
  slippage `0bps`, bribe share `0.5`, margin `0.5 USDC`, pre-target `12s`,
  stop-before `0.5s`, and final mainnet `eth_call` gate were preserved.
- As of the 2026-06-16 22:56 +08 handoff, the active live line is still
  Native-first `NU` only:
  `USDC flash borrow -> Native firm quote USDC/WETH -> OKX WETH/USDC -> repay
  Morpho USDC -> keep USDC surplus`. Reviewed detector-positive summaries since
  async missed tracing was added show refused final calls and missed private
  submits, but no included multi-leg transaction. Representative examples:
  the `20260616_223149` `NU_grid_50000/100000/150000` summaries are refused by
  final `eth_call`, while
  `diagnostics/multileg_hot_block_submit_20260616_124825_NU_grid_200000_summary.json`
  passed final `eth_call` and missed at target `25327790`; its missed trace
  shows target-1 execution succeeded but target post-state reverted with a
  USDC BalanceCheck shortfall. Treat target post-state trace failures as
  evidence the opportunity was gone by the end of the target block, not proof
  that top-of-block ordering would have failed.
- At 2026-06-16 23:18 +08, `multileg_hot_live_submit` was stopped on user
  request. The tmux session and `scripts/multileg_block_timed_hot_loop.py`
  process were verified stopped. The callback router and Morpho Native UniV3
  WETH/USDC live processes were left running. Last multi-leg hot-live log:
  `logs/multileg_hot_live_submit_native_first_nu_fixedgrid_50k_100k_150k_200k_250k_300k_400k_450k_500k_okx3p_parallel3_okxslip50_detfloor0_gas2m_base15_eth1900_prio1_stop05_20260616_222544.log`.
- At 2026-06-16 23:48 +08, `multileg_hot_live_submit` was restarted with the
  new coarse/refine and strict-gate implementation. Current hot loop:
  Native-first `NU` only, coarse fixed-USDC grid `150000,200000,250000`,
  `MULTILEG_NATIVE_FIRST_REFINE_ENABLED=1`,
  `MULTILEG_NATIVE_FIRST_REFINE_STEP_USDC=25000`, OKX project lanes
  `p1,p2,p3`, parallel batch size `3`, RFQ enabled, Euler denied, OKX `/swap`
  slippage `50bps`, detector floor slippage `0bps`,
  `MULTILEG_ETH_PRICE=1900`, `MULTILEG_GAS_UNITS=2000000`,
  `MULTILEG_BASE_FEE_GWEI=1.5`, priority `1 gwei`,
  `MULTILEG_BRIBE_SHARE=0.60`, `MULTILEG_ANCHORED_MARGIN_USDC=0.5`,
  `MULTILEG_MIN_PROFIT_USDC=0.5`, and
  `MULTILEG_STRICT_PROFIT_GATE=1`. The submit script's strict gate now raises
  the primary profit token `minProfitDelta` to
  `estimated_gas_usdc + planned_builder_payment_usdc + margin_usdc`, then
  reruns mainnet `eth_call`; a failure in this second call refuses submit. The
  confirmed log is
  `logs/multileg_hot_live_submit_native_first_nu_refine_150k_200k_250k_step25k_okx3p_parallel3_strictgate_bribe60_okxslip50_detfloor0_gas2m_base15_eth1900_prio1_stop05_20260616_234711.log`.
- Overnight 2026-06-16 23:00 +08 to 2026-06-17 morning:
  - The stopped 22:25 fixed-grid run had `6` detector-positive rows after
    22:25; the 23:03 `NU_grid_100000` sample at target `25330855` passed final
    `eth_call`, submitted to bloXroute/Titan/Beaver/Flashbots, and local log
    plus summary marked it included. Tx:
    `0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`.
  - The active 23:47 coarse/refine strict-gate log had `7` detector-positive
    rows, max detector net `20.977134 USDC`, and two attempted positives. Both
    were refused before signing/submission by final mainnet `eth_call`; no
    strict-gate bundle was submitted.
- At 2026-06-17 11:50 +08, `multileg_hot_live_submit` was restarted with the
  current live grid expanded to `50000,100000,150000,200000,250000`. Refine
  remains enabled and still runs only after a coarse positive, at
  `best_size +/- 25000`. Detector gas screening now uses
  `MULTILEG_PRIORITY_GWEI=0`, while actual private-submit gas parameters still
  use `MULTILEG_PRIORITY_FEE_GWEI=1`. Other live controls were preserved:
  `MULTILEG_ETH_PRICE=1900`, `MULTILEG_GAS_UNITS=2000000`,
  `MULTILEG_BASE_FEE_GWEI=1.5`, `MULTILEG_BRIBE_SHARE=0.60`,
  margin/min-profit `0.5 USDC`, OKX `/swap` slippage `50bps`, detector floor
  slippage `0bps`, pre-target `12s`, stop-before `0.5s`, and strict two-pass
  profit gate. Confirmed log:
  `logs/multileg_hot_live_submit_native_first_nu_refine_50k_100k_150k_200k_250k_step25k_okx3p_parallel3_strictgate_bribe60_okxslip50_detfloor0_gas2m_base15_eth1900_detprio0_submitprio1_stop05_20260617_114934.log`.
- At 2026-06-17 11:55 +08, the same live setup was restarted with
  `MULTILEG_BRIBE_SHARE=0.80`; all other current parameters were preserved.
  Confirmed log:
  `logs/multileg_hot_live_submit_native_first_nu_refine_50k_100k_150k_200k_250k_step25k_okx3p_parallel3_strictgate_bribe80_okxslip50_detfloor0_gas2m_base15_eth1900_detprio0_submitprio1_stop05_20260617_115407.log`.
- At 2026-06-16 23:06 +08, four final-`eth_call`-passed missed `NU` samples
  were decomposed into JSONL protocol weights and target-1 trace ERC20 transfer
  flows. Diagnostic report:
  `diagnostics/multileg_okx_route_flow_top4_20260616.md`. The current OKX
  WETH->USDC route is a multi-venue subgraph: repeated direct Uni V3/V4
  WETH->USDC, WETH->USDT, WETH->DAI, WETH->WBTC / wstETH-like branches, plus
  LitePSM, Curve/stable conversions, Fluid wrapper-token flows, and final USDC
  convergence. This supports researching an OKX-bypass router, but the first
  version should be a bounded split-router over the dominant observed subgraph
  rather than a single direct WETH/USDC swap.

## 6. Detector Architecture

`optimizer/multileg_morpho_native_detector.py` — shadow only; self-contained
(no secrets/RPC needed to enumerate candidates).

- `QuoteAdapter` per venue role; `OfflineModel` gives deterministic synthetic
  pricing so the whole pipeline runs with no network.
- `NativeQuoteAdapter` wraps the read-only RFQ client (live mode).
- `_LivePsmAdapter` prices LitePSM USDC/DAI and, when a read-only RPC is
  supplied, reads `tin()`/`tout()` once; without RPC it keeps an explicitly
  labeled zero-fee assumption.
- Native buy-side pricing now consumes the exact stable budget across orderbook
  levels, records used/unused budget, VWAP, and levels consumed, and no longer
  estimates WETH output from best price alone.
- Family AN implements the Native-anchored stable-borrow direction. It locks a
  Native `WETH -> USDT` firm quote for each WETH size, then gives OKX/
  DexAggregator a stable budget equal to locked Native output minus gas and the
  post-bribe margin requirement. The candidate is rejected unless the
  slippage-adjusted aggregator output is at least the locked WETH amount.
- Candidates record `native_leg_role`, `native_notional_usdc`,
  `native_share_bps`, and `graph_shape`; missing/dust Native legs are rejected.
- Candidates now also record stable shape, DAI/WETH buy shape, final Native
  outlet shape, `shape_id`, aggregator-leg count, estimated quote-call count,
  and venue booleans (`uses_psm`, `uses_univ3_buy`, `uses_aggregator_buy`).
  These fields are preserved in JSONL so later fork replay can trace exactly
  which route family won.
- Family A now uses a bounded `StableToDaiPlan` prefix generator instead of one
  hard-coded reference path. It emits direct `USDT/USDC -> DexAggregator -> DAI`
  candidates alongside explicit `USDT -> DexAggregator -> USDC -> LitePSM ->
  DAI` and `USDC -> LitePSM -> DAI` candidates.
- Family A now also uses a bounded `DaiToWethPlan` middle-leg generator. Each
  stable-to-DAI prefix is paired with both `DAI -> UniV3 -> WETH` and
  `DAI -> DexAggregator -> WETH` candidates, then forced through
  `Native -> USDT/USDC` as the explicit final outlet.
- Uni V3 live shadow quoting uses QuoterV2 `quoteExactInputSingle` over
  configured fee tiers (`500,3000,10000` by default), selects the best
  `amountOut`, and records the chosen fee for the executor's `exactInputSingle`
  calldata builder.
- DexAggregator live shadow can now use vetted exact-swap endpoints from
  1inch/0x/OKX for bounded legs. The adapter requires a taker address, rejects
  any aggregator route that appears to contain Native, preserves exact calldata,
  target, approval spender, and ETH value, and supports OKX's separate
  `DexRouter` call target + `DexAggregatorCore` approval spender shape.
- OKX RFQ is currently enabled by default (`OKX_DISABLE_RFQ=false`) for the
  multi-leg experiment so OKX can use RFQ/off-chain maker liquidity. This is a
  route-policy experiment, not a removal of the Native guard: known
  NativeRouter V3/V4 and CreditVault addresses are still passed through
  `excludePoolAddresses` and checked again by local route scanning.
- Native-first `NW`/`NU` families were added on 2026-06-11. They use locked
  Native firm-quote calldata as the first explicit route step, then route the
  resulting inventory through OKX/DexAggregator as the only aggregator leg.
  Native-first hot mode uses the WETH/USDC callback-router local prior
  (Native orderbook + the two configured Uni V3 WETH/USDC pools) only for size
  selection; execution still comes from Native firm quote + OKX calldata.
- The Native-inside-aggregator guard has a local fallback scanner for known
  Native labels/addresses when optional aggregator client dependencies are not
  importable.
- For executable chaining, DexAggregator `amount_out_raw` is now the
  slippage-adjusted minimum output, not the optimistic provider quote. The raw
  quote is preserved in `extra["quoted_amount_out_raw"]`. This prevents the
  next exact-input leg (LitePSM) from reverting when the aggregator fills below
  the displayed quote but above its min-out.
- Native-first mode briefly ran with `MULTILEG_AGG_SLIPPAGE_BPS=0` and
  `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`, but a non-Euler NU outlier showed this
  makes OKX calldata require exact quoted output and can revert with
  `Error("Min return not reached")` before the contract's BalanceCheck can
  apply the wider economic profit gate. The current live NU experiment uses
  `MULTILEG_AGG_SLIPPAGE_BPS=50` and `MULTILEG_OKX_FLOOR_BUFFER_BPS=0`.
  BalanceCheck still protects token principal/profit, but an included
  target-block revert can still lose gas.
- Native-first hot planning also supports
  `MULTILEG_NATIVE_FIRST_FALLBACK_WETH` for direction coverage. If a local
  Uni/Native prior cannot produce `NW` or `NU`, the fallback WETH size is still
  passed to Native firm quote + OKX executable validation, while repayment,
  profit, and final `eth_call` gates remain unchanged.
- LI.FI and Uni V4 adapters remain **disabled stubs** with explicit reasons
  until their quote+calldata builders are fork-verified.
- `--route-policy shadow` keeps the wider research set. `--route-policy hot`
  prunes before quote construction using `--hot-shapes`,
  `--max-aggregator-legs`, and `--max-quote-calls`; when hot mode has no
  explicit allowlist, it defaults to at most one aggregator leg and three
  latency-sensitive quote calls per shape.
- `MultiLegDetector.scan()` builds Family A/B/AN candidates across a size grid
  (A/B default to stable notionals; AN treats the grid as WETH amounts) and
  reports per candidate: route family, leg-level in/out, gross edge,
  gas/priority/bribe, margin, quote age, working capital, net profit, profit
  basket, and a reject reason.
- `Valuation` values the basket in USDC (USDC 1:1, stables ~1:1 with recorded
  deviation, WETH at a fresh ETH price).
- Output: ranked table + CSV + JSONL under `diagnostics/`, plus optional
  `--out-summary-json` shape aggregation with best candidate index and a fork
  replay command hint.

## 7. Executor / Dry-Run Simulator

`executor/multileg_morpho_native_executor.py` — converts a candidate to
`ExecuteParams`, ABI-encodes the `executeArb` calldata, simulates it, and can
construct an EIP-1559 transaction for a private bundle submitter.

- Per-venue `CalldataBuilder`s: LitePSM (`sellGem`/`buyGem`), Uni V3
  (`exactInputSingle`), and DexAggregator exact-swap passthrough are
  implemented. DexAggregator does **not** synthesize calldata; it only consumes
  calldata/target/spender/value already returned by the detector's exact swap
  adapter. Native uses detector-supplied locked firm-quote calldata when a
  candidate leg already contains `call_target` + `calldata`; otherwise it uses
  firm-quote at submit/simulation time when `--native-mode live` is set, or a
  clearly-marked placeholder offline.
  LI.FI and Uni V4 are stub builders that raise `NotExecutable` rather than
  guessing calldata.
- The executor can now load detector JSONL directly via `--candidate-jsonl` /
  `--candidate-index`; diagnostics preserve raw amounts and executable
  metadata so detector output can be ABI-encoded without rebuilding the route.
- `executor/multileg_morpho_native_fork_replay.py` is a fork-only harness for
  the first full complex path. It deploys or uses a fork contract, can either
  generate a replayable Family A/AN candidate or consume a detector JSONL
  candidate directly, uses locked Native calldata when present, allowlists exact
  step targets/spenders, funds a small fork-only USDT loss buffer, relaxes the
  balance check by default, and runs `eth_call + estimate_gas`.
- `simulate()` runs `eth_call` + `estimate_gas` against an RPC/fork.
- `build_params()` sizes `minFinalBalance` to include the flash repay held during
  the in-callback check, protects the full core inventory baseline
  (`USDC/USDT/DAI/WETH`) through `minProfitDelta`, emits a required Native
  target, and bounds the builder payment by the post-gas edge.
- `scripts/multileg_private_submit_once.py` is the reviewed live-submit entry
  point. It consumes one detector JSONL candidate/index, builds `executeArb`,
  requires a final mainnet `eth_call`, signs with `AGG_PRIVATE_KEY` by default,
  and submits a one-block private bundle only when `--live-submit`,
  `MULTILEG_I_UNDERSTAND_LIVE=1`, and `MULTILEG_ENABLE_PRIVATE_SUBMIT=1` are
  all present. It never sends to the public mempool and does not retry stale
  quotes across later blocks.
- Planned tightening: keep the Solidity contract unchanged, but change the
  executor/submit flow so USDC `minProfitDelta` is no longer just the token
  profit floor/margin. The intended construction is:
  `minProfitDelta_USDC = margin + planned_bribe_usdc + estimated_gas_usdc`.
  Build current params first, run `eth_call` and gas estimation, compute gas
  from the estimated gas units, effective gas price, and configured ETH/USD,
  compute planned builder payment in USDC, patch/rebuild the BalanceCheck with
  the stricter USDC delta, and only then run the final mainnet `eth_call` used
  for signing and private submit.
- `scripts/multileg_block_timed_hot_loop.py` remains shadow/fork-only by
  default. If `MULTILEG_HOT_LIVE_SUBMIT=1` is set, a positive hot candidate
  calls the private submit script instead of fork replay. The submit script's
  final `eth_call` and on-chain `minProfitDelta` gate still apply.
- A post-deploy real candidate dry-run on `A.USDT.AGG_WETH.NATIVE_USDT`
  reached mainnet `eth_call` and reverted with
  `BalanceCheckFailed(address,uint256,uint256)`, as expected for the sampled
  net-negative candidate. This confirms the deployed contract/auth/allowlist
  path is reachable and that the on-chain profit gate blocks unprofitable
  execution before any private submit.
- **Default is dry-run / no submit.** The old `submit()` method remains a
  defensive stub; live private submission goes through the one-block script.

## 8. Risk Controls

- Owner/authorized-executor only; allowlisted targets, tokens, spenders, and
  optional selectors.
- Exact approvals reset to zero after each step; never unbounded to unknown
  targets; non-standard tokens (USDT) handled via zero-then-set.
- No `delegatecall` anywhere; only plain CALL.
- Flash loan must be repaid (Morpho pulls it) or the tx reverts.
- Multi-token balance/profit gate must pass or the tx reverts.
- Builder payment hard-capped per execution.
- `paused` switch and owner `rescueToken`/`rescueETH`.

## 9. Shadow / Fork Testing Instructions

Shadow detector (no network, safe to run anywhere):

```bash
python3 -m optimizer.multileg_morpho_native_detector --offline \
  --size-grid 5000,10000,25000,50000,100000,200000 \
  --out-csv diagnostics/multileg_candidates.csv \
  --out-jsonl diagnostics/multileg_candidates.jsonl
```

Live-priced Family A shadow (Native orderbook + PSM + Uni V3 QuoterV2 +
DexAggregator exact swap; no submit):

```bash
python3 -m optimizer.multileg_morpho_native_detector --live \
  --enable-native --enable-psm --enable-univ3 --enable-aggregator \
  --families A \
  --route-policy shadow \
  --family-a-input-tokens USDT,USDC \
  --size-grid 10000,25000,50000,100000,200000 \
  --taker 0xYourDeployedContract \
  --rpc "$ETH_RPC_HTTP" \
  --out-jsonl diagnostics/multileg_live_family_a.jsonl \
  --out-summary-json diagnostics/multileg_live_family_a_summary.json
```

Hot-mode detector shape pruning (no submit; use after shadow statistics identify
the best structures):

```bash
python3 -m optimizer.multileg_morpho_native_detector --live \
  --enable-native --enable-psm --enable-univ3 --enable-aggregator \
  --families A \
  --route-policy hot \
  --hot-shapes A.USDT.AGG_WETH.NATIVE_USDT \
  --max-aggregator-legs 1 \
  --max-quote-calls 2 \
  --family-a-input-tokens USDT \
  --size-grid 10000,25000 \
  --quote-max-age-ms 24000 \
  --min-net-usdc 0 \
  --taker 0xYourDeployedContract \
  --rpc "$ETH_RPC_HTTP" \
  --agg-providers okx \
  --out-jsonl diagnostics/multileg_hot_family_a.jsonl \
  --out-summary-json diagnostics/multileg_hot_family_a_summary.json
```

Block-timed hot-mode detector + automatic fork replay (no submit; positive
shadow samples only trigger local fork `eth_call` replay):

```bash
bash scripts/multileg_hot_shadow_replay_loop.sh
```

One-block private submit from an already-produced candidate JSONL row
(mainnet `eth_call` is mandatory; no public mempool; live send requires the env
gates below):

```bash
MULTILEG_I_UNDERSTAND_LIVE=1 \
MULTILEG_ENABLE_PRIVATE_SUBMIT=1 \
python3 scripts/multileg_private_submit_once.py \
  --candidate-jsonl diagnostics/multileg_hot_family_a.jsonl \
  --candidate-index 0 \
  --target-block 25280000 \
  --priority-fee-gwei 0 \
  --skip-bundle-sim \
  --summary-json diagnostics/multileg_submit_once_summary.json \
  --live-submit
```

Enable live submit from the block-timed hot loop only after contract allowlists,
executor authorization, wallet funding, and dry-run candidate construction have
been checked:

```bash
MULTILEG_HOT_LIVE_SUBMIT=1
MULTILEG_I_UNDERSTAND_LIVE=1
MULTILEG_ENABLE_PRIVATE_SUBMIT=1
MULTILEG_PRIVATE_KEY_ENV=AGG_PRIVATE_KEY
MULTILEG_PRIORITY_FEE_GWEI=0
MULTILEG_TX_GAS_LIMIT=0
MULTILEG_HOT_SKIP_BUNDLE_SIM=1
```

Current defaults:

- Uses the latest block's on-chain timestamp to target the next block.
- Starts the hot detector at `target_timestamp - 8s`.
- Stops detector/replay work at `target_timestamp - 2s`; late work is timed out
  and skipped.
- Scans the current compressed hot shape
  `A.USDT.AGG_WETH.NATIVE_USDT` over size grid `10000,25000` with
  `quote_max_age_ms=24000` and OKX as the only aggregator provider.
- DAI/PSM shapes remain in shadow/research as control paths. They are not the
  default hot path because the real objective is simply `stable -> WETH` before
  the explicit Native outlet, and OKX can internally choose DAI/PSM only when
  that helps.
- If a positive candidate appears, fork replay consumes the same detector JSONL
  candidate/index and does **not** regenerate the aggregator route. In the
  current implementation, Native firm quote calldata is still fetched once when
  building executable calldata, because the detector only prices Native from the
  orderbook. This is now considered an intermediate implementation, not the
  target hot-path design.

Native-anchored hot-path target:

- With the newer Native API/key context, Native firm quotes are assumed holdable
  over the hot window. That flips the risk model: Native should become the
  locked anchor leg, while OKX/Uni/aggregator acquisition remains the moving
  leg.
- Stable-borrow direction:
  `lock Native sell N WETH -> M USDT`, then shop for the cheapest way to buy at
  least `N WETH` with stable via OKX/Uni/aggregator. The contract route spends
  stable, requires acquisition `minOut >= N WETH`, executes the locked Native
  calldata, repays the stable flash amount, pays any planned builder bribe, and
  gates token profit.
- WETH-borrow direction:
  `lock Native buy S USDT -> N WETH`, then shop for the cheapest amount of WETH
  that can sell into at least `S USDT` via OKX/Uni/aggregator. The contract
  route sells WETH to stable, executes the locked Native buy calldata, repays
  WETH, and gates WETH-denominated profit valued back to USDC.
- The hot detector should eventually compare both directions in the same block
  window and choose the best positive normalized net edge after gas, planned
  bribe, and margin.

Useful environment overrides:

```bash
MULTILEG_PRE_TARGET_SECONDS=8
MULTILEG_STOP_BEFORE_TARGET_SECONDS=2
MULTILEG_HOT_SIZE_GRID=10000,25000
MULTILEG_HOT_QUOTE_MAX_AGE_MS=24000
MULTILEG_HOT_SHAPES=A.USDT.AGG_WETH.NATIVE_USDT
MULTILEG_AGG_PROVIDERS=okx
```

Native-anchored hot-mode override set (shadow/fork only unless a reviewed submit
path is explicitly enabled with the live-submit env gates):

```bash
MULTILEG_HOT_FAMILIES=AN
MULTILEG_HOT_SHAPES=AN.USDT.NATIVE_LOCK_SELL_WETH.AGG_BUY_WETH
MULTILEG_HOT_SIZE_GRID=5,10,15,20,25,30,40,50,60,80,100,150
MULTILEG_HOT_SIZE_ROTATE_COUNT=3
MULTILEG_ANCHORED_MARGIN_USDC=5
MULTILEG_AGG_PROVIDERS=okx
```

`MULTILEG_HOT_SIZE_ROTATE_COUNT` lets the full WETH grid rotate across blocks
without sending all OKX swap-calldata requests in one hot loop. This is needed
because a full 12-size AN live shadow scan hit OKX HTTP 429 rate limits.

Executor dry-run / encode self-check (no RPC, no send):

```bash
python3 -m executor.multileg_morpho_native_executor --encode-only \
  --family A --size 50000 \
  --contract 0xYourDeployedContract --profit-receiver 0xYourReceiver
```

Executor encode from detector JSONL (no RPC, no send; Native leg remains an
offline placeholder unless `--native-mode live` is supplied):

```bash
python3 -m executor.multileg_morpho_native_executor --encode-only \
  --candidate-jsonl diagnostics/multileg_live_family_a.jsonl \
  --candidate-index 0 \
  --contract 0xYourDeployedContract \
  --profit-receiver 0xYourReceiver
```

Foundry unit tests (mocks, no RPC):

```bash
forge test --match-contract MultiLegMorphoNativeArbTest -vv
```

Fork simulation (when RPC available):

```bash
# 1) start a fork
anvil --fork-url "$ETH_RPC_HTTP" --fork-block-number <ref_block>
# 2) deploy + allowlist on the fork
forge script contracts/script/DeployMultiLegMorphoNativeArb.s.sol --rpc-url http://127.0.0.1:8545 --broadcast
# 3) executor simulation against the fork
python3 -m executor.multileg_morpho_native_executor --simulate \
  --rpc http://127.0.0.1:8545 --native-mode live \
  --contract 0xForkDeployed --from 0xExecutorEOA --profit-receiver 0xReceiver
```

Fork replay harness for strict Family A shapes (fork-only, no live submit):

```bash
python3 -m executor.multileg_morpho_native_fork_replay \
  --rpc http://127.0.0.1:8545 \
  --size-grid 1000 \
  --family-a-input-tokens USDT,USDC \
  --summary-json diagnostics/multileg_fork_replay_summary.json
```

The default harness mode keeps the Morpho flash loan but relaxes the contract's
profit/baseline check and funds a small USDT buffer on the fork. This is
intentional: current shadow markets can be negative, and the purpose of this
replay is to prove calldata compatibility, approvals, Native firm quote
execution, and flash repayment mechanics. Use `--strict-balance-check` only
when testing a genuinely profitable candidate or a larger pre-funded baseline.

## 10. Current Limitations / Next Steps

- **No live submit.** The relay/bundle path is intentionally unwired.
- **Next target shape:** evolve from A/B template-family scaffolding into a
  Native-constrained aggregator route graph: aggregators/PSM/Uniswap may create
  multi-hop, split, and merge paths, but each executable candidate must contain
  Native as a required major pricing/depth leg and must fork-simulate before any
  live consideration.
- **Current progress on that target:** Native-required target guard,
  start-balance baseline checks, Native notional/share diagnostics,
  budget-based Native buy-side VWAP, Uni V3 QuoterV2 live shadow quoting, and
  Family A direct stable-to-WETH plus optional stable-to-DAI / DAI-to-WETH peer
  expansion are implemented and tested.
- **Uni V3, DexAggregator exact-swap, LitePSM, Morpho flash, and Native firm
  quote** have now passed one full Family A mainnet-fork `eth_call` replay.
  This is not live-ready proof because the replay used relaxed profit/baseline
  checks and a fork-only USDT loss buffer for a negative market sample.
- **Python bootstrap** needs tightening: the executor imports `eth_abi`,
  `eth_utils`, and `web3`; the current default local Python environment may not
  have them installed even though `requirements.txt` includes `web3`.
- **LI.FI and Uni V4** are disabled stubs (quote + calldata builders not yet
  fork-verified) — by design, to avoid unsafe guessed calldata.
- **LitePSM fees** are read from `tin()`/`tout()` when RPC is available; if RPC
  or `web3` is missing, diagnostics explicitly label the zero-fee fallback.
- **Strict profitability / baseline mode** remains the main blocker. The full
  route can execute on a fork, but a candidate must be profitable enough to pass
  the normal balance check and repay flash without a fork-only loss buffer
  before any submit path is considered.
- **Graph expansion remains bounded:** Family A now expands the compressed
  direct stable-to-WETH hot path plus multiple stable-to-DAI prefixes and
  DAI-to-WETH buy venues for shadow comparison, but split/merge route planning,
  LI.FI, Uni V4, and broader arbitrary route search remain future work.
- **Hot mode is detector-only pruning:** it reduces quote latency by limiting
  shape generation, but does not submit and does not select live parameters
  automatically. Use accumulated shape summary data before choosing hot shapes.
- **Native-first / reverse progress:** Family AN implements the stable-borrow
  Native-anchored path with locked Native firm quote calldata, WETH size grid
  semantics, `5 USDT` post-bribe margin, and OKX acquisition underfill
  rejection. Family AR now implements the reverse WETH-borrow shadow path:
  WETH flash amount semantics, OKX/DexAggregator `WETH -> USDT`, locked Native
  `USDT -> WETH`, WETH repayment underfill rejection, and stable-token profit
  basket gating in the executor. AR is not enabled in the running live-submit
  hot loop until a strict fork replay passes.
- **Current AR live observation:** one 5 WETH live shadow smoke produced
  executable OKX and Native calldata for
  `WETH -> OKX -> USDT -> Native -> WETH`, with about `25 USDT` gross stable
  surplus before gas/bribe assumptions, but correctly rejected because Native
  bought back only about `4.976097 WETH` for the reserved USDT budget, below
  the `5 WETH` Morpho repayment requirement.
- **Current AN live observation:** one 5 WETH smoke locked Native
  `5 WETH -> 8385.072286 USDT`, gave OKX `8352.572286 USDT` acquisition budget,
  and rejected because OKX's slippage-adjusted output was only
  `4.974048 WETH`. A full 12-size grid scan produced no viable candidate and
  hit OKX HTTP 429 on later sizes, so hot mode should rotate a few sizes per
  block.
- **Current Native-first NU live observation:** after lowering live margin to
  `0.5 USDC`, the 2026-06-12 02:45 +08 window produced sustained apparent
  positive `NU_1x` candidates, including detector nets above `+100 USDC`.
  Every attempted private-submit path was refused by the final mainnet
  `eth_call` before any relay submission. The revert decoded to
  `StepCallFailed(index=1, ...)`, pointing to the second route step
  (`OKX/DexAggregator WETH -> USDC`) failing inside the deployed
  `MultiLegMorphoNativeArb` route execution. Re-decoding all available submit
  summaries showed the dominant inner selector is `0x34373fbc`, externally
  identified as `E_AccountLiquidity()`, and the corresponding saved OKX
  protocols are `EulerSwap V1` at `100%`. The max-net Fluid/Uniswap V3 sample
  separately decoded to `Error("Min return not reached")`. Treat the current
  positive NU set as rejected pre-submit positives until OKX routes that require
  non-generic taker/account contexts, starting with Euler/EulerSwap, are denied
  or explicitly proven executable in fork replay.
- **Post-Euler-deny observation:** OKX liquidity discovery on Ethereum matched
  `EulerSwap V2` and `EulerSwap V1` with dexIds `6623,6621`. A detector-only
  smoke with `excludeDexIds=6623,6621` returned non-Euler OKX protocols
  (`Uniswap V4 - Angstrom Hook`) and no denied-dex hits; it was economically
  rejected by USDC repayment underfill rather than by an Euler execution-context
  revert. The first restarted live rounds similarly produced only four NU
  candidates per block and showed post-exclude protocols such as Uniswap forks,
  DODO, and Angstrom, with no Euler protocols in sampled JSONL files.
- **EulerSwap adapter pre-scope:** a zero-code-change historical trace on the
  representative 100% EulerSwap candidate
  `multileg_hot_block_20260612_032600_NU_1.25x` decoded OKX's
  `dagSwapByOrderId` payload and identified EulerSwap pool
  `0xC88b618C2c670c2e2a42e06B466B6F0e82A6E8A8`. At block `25296297`, the pool's
  `computeQuote(WETH,USDC,0.250025579,true)` returned `645.962458 USDC`, but
  both the OKX leg trace and a direct EulerSwap V1 periphery `swapExactIn`
  trace reverted with `E_AccountLiquidity()`. A smaller direct periphery sweep
  from `0.001` to `0.25 WETH` also reverted with the same selector despite
  nonzero quotes. This points to the EulerSwap LP/Euler account failing its own
  account health check, not merely our taker contract lacking an EVC wrapper.
  Do not open a medium/large Euler EVC adapter project unless a fresh sample can
  pass direct EulerSwap-periphery fork execution.
- **EulerSwap final offline diagnostic (2026-06-15): keep deny.** A bounded
  read-only/local-fork diagnostic over the saved `E_AccountLiquidity()` positives
  found `404/404` samples were `NU` / OKX `WETH -> USDC` / `EulerSwap V1` and
  all used the same OKX EulerSwap adapter
  `0x0a2f161922d0d156e0caa6a25eff59a6276c3e3d`. Representative target-block
  callTracer checks resolved `15/15` successfully traced samples to the same
  EulerSwap pool `0xc88b618c2c670c2e2a42e06b466b6f0e82a6e8a8` (`3` selected
  forks timed out, with no contrary pool evidence). Official EulerSwap
  periphery `swapExactIn` checks tried `0.001 WETH`, `original_size / 10`, and
  `original_size`; `44/45` size tests failed with `E_AccountLiquidity()`. The
  single successful direct periphery swap was not profitable: at target block
  `25296236`, `3.799686240763831 WETH` only quoted about `782.232669 USDC`
  realized versus a `6368.286661 USDC` flash repay and OKX's saved
  `6644.931839 USDC` quote. This confirms the historical Euler edge is a
  concentrated bad-pool / bad-account quote artifact, not executable edge.
  Keep Euler denied unless a future fresh sample both passes direct EulerSwap
  periphery fork execution and remains profitable after realized output, gas,
  bribe, and margin. Summary:
  `diagnostics/eulerswap_account_liquidity_offline_summary_20260615.json`.
- **Non-Euler apparent-positive gate:** a 2026-06-14 strict replay pass found
  only `3` fully executable, non-Euler, positive historical candidates; the
  other `19,509` non-Euler positive rows were already detector-rejected AR
  repayment-underfill cases. All `3/3` replayed positives failed at their saved
  OKX/DexAggregator calldata step when forked to their own target blocks:
  the `NU` outlier (`+150.5997 USDC`, target block `25296493`) failed
  `StepCallFailed(index=1)` / `SafeERC20: low-level call failed`, and the two
  `AR` candidates (`+11.3942`, `+18.7418 USDC`, target block `25292752`) failed
  `StepCallFailed(index=0)` / `Min return not reached`. Treat increased OKX
  request capacity as lower priority until at least one non-Euler positive
  survives strict target-block fork replay.
- **No-Native OKX calldata slippage probe (2026-06-17):** a one-off diagnostic
  collected `15` OKX executable calldata samples after filtering out all Native
  markers. Under the RFQ-enabled live setting, `80/80` attempted samples were
  rejected before calldata because OKX internally routed through Native, so the
  qualifying no-Native set was collected with diagnostic-only
  `OKX_DISABLE_RFQ=true`. The no-Native routes included Uniswap V3/V4,
  PancakeSwap V3, Curve V2, Fluid, Maverick V2, DODO/DODO V2, Cypher V4, and
  LitePSM. All were economically negative and reverted at USDC repay/balance
  check, but the balance-check revert payload exposed final USDC balance:
  `14/15` matched OKX quoted output exactly and one differed by only
  `-0.090600 USDC` (`-0.004535 bps`). Median quoted-vs-actual difference was
  `0 bps`. This sample did not show meaningful OKX quoted/calldata slippage;
  the observed failures were underfill versus flash repay, not quote drift.
- **Fixed USDC grid NU experiment:** on 2026-06-14, the hot loop gained
  `MULTILEG_NATIVE_FIRST_FIXED_USDC_GRID` so `NU` can bypass the local UniV3
  prior and scan explicit USDC borrow sizes. The live restart scans
  `30000,50000,100000,150000,200000,250000,300000` USDC from block start until
  the target block `0.5s` cutoff, using OKX RFQ-enabled calldata, the existing
  Euler denylist, `50 bps` OKX slippage, priority fee `1 gwei`, bribe share
  `0.5`, and margin `0.5 USDC`. Solidity was not changed.
- **LI.FI go/no-go result (2026-06-15): NO-GO for hot-path integration.**
  A read-only pass traced two Native-arbitrage winners that visibly used
  LI.FI:
  `0xaa01fa4842abafc68614a1366edb46fd40c2b8c7705e2c8577a0c5499594270e`
  and
  `0x6900e811bfa4212a330e1c85254a763823ff5296fbc89f324c58ed9cc2ecf25d`.
  LI.FI was confirmed to be an independent Diamond/router wrapper, but the
  traced LI.FI legs themselves were not the edge source: tx A's LI.FI
  `USDT -> USDC` leg lost about `69.187` stable (`-3.46 bps`) while the
  subsequent PSM/OKX/Native route generated about `611.536` stable gross; tx
  B's LI.FI `USDT -> DAI` leg lost about `92.671` (`-1.93 bps`) while the
  later route generated about `351.371` stable gross. Current-state
  OKX-vs-LI.FI comparisons were small and mixed (`OKX +0.6867 bps` on tx A's
  stable leg, `LI.FI +0.8795 bps` on tx B's stable leg) and cannot prove a
  target-block LI.FI-only fill. A forward shadow probe on `16` recent saved
  `NU` candidates produced `0` LI.FI-exclusive positives under both LI.FI
  default routing and `denyExchanges=okx`; best LI.FI net was still about
  `-20.915 USDC`, so there was no strict fork replay candidate. Do not spend
  hot-path engineering on LI.FI until a future shadow run first shows
  LI.FI-exclusive positives that survive strict target-block fork replay.
  Diagnostics:
  `diagnostics/lifi_go_nogo_winner_trace_okx_current_20260615.json` and
  `diagnostics/lifi_shadow_probe_recent_nu_20260615.json`.
- The next concrete milestone is a strict fork replay on a viable AN candidate,
  followed by wiring richer diagnostics for exact per-leg realized balances.

### Verification performed

- `solc 0.8.20` compiles the contract (15.7 KB), tests, and deploy script with
  no errors.
- `forge test --match-contract MultiLegMorphoNativeArbTest -vv`: 19/19 tests
  passed after the detector/executor integration updates.
- `python3 -m unittest tests.test_multileg_morpho_native_detector`: 15/15 tests
  passed, covering Native VWAP, Native required constraints, PSM fee labeling,
  Uni V3 fee-tier selection, DexAggregator selection, Native-inside-aggregator
  rejection, executable Family A chaining, strict stable-to-DAI variant
  expansion, DAI-to-WETH aggregator route rejection, shape diagnostics,
  hot-shape quote pruning, shape summary output, and Template B token closure.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_executor`: 3/3 tests passed, covering
  DexAggregator calldata passthrough with separate spender, detector JSONL
  metadata loading, and strict Family A fork replay shape filtering.
- Offline and failure-mode live shadow scans complete without submission; bad
  or missing RPC is reported as adapter-level reject reasons instead of guessed
  quotes.
- `/Users/wangjiashu/quant_env/bin/python -m unittest
  tests.test_multileg_morpho_native_detector
  tests.test_multileg_morpho_native_executor`: 18/18 tests passed.
- Offline Family A strict scan with `--family-a-input-tokens USDT,USDC` produced
  eight executable variants when gas/native gates were relaxed:
  `USDT -> agg -> USDC -> PSM -> DAI`, `USDT -> agg -> DAI`,
  `USDC -> PSM -> DAI`, and `USDC -> agg -> DAI`, each followed by either
  `UniV3 -> WETH -> Native` or `DexAggregator -> WETH -> Native`.
- Live shadow with real Native orderbook + PSM + Uni V3 QuoterV2 has produced
  executable Family B quote chains (`USDT -> Native -> WETH -> UniV3 -> USDT`);
  the sampled market was negative net after gas/bribe assumptions, so no action
  should be taken from those candidates.
- Live Family A shadow with aggregator enabled produced executable chains
  `USDT -> DexAggregator(OKX) -> USDC -> LitePSM -> DAI -> UniV3 -> WETH -> Native -> USDT`.
  The sampled market was negative net, but the important integration result is
  that OKX returned exact calldata with target `0x28b1…a183` and separate
  spender `0x40aA…cD7f`, and executor encode-only round-tripped the resulting
  `executeArb` calldata.
- Full fork replay for that Family A shape passed via
  `executor.multileg_morpho_native_fork_replay`: Morpho flash amount
  `1000 USDT`, OKX target `0x28b1…a183`, Native firm-quote target
  `0xa540…4f22`, `eth_call ok=true`, `estimate_gas=1,355,408`, calldata
  size `5700` bytes. Replay summary:
  `diagnostics/multileg_fork_replay_summary_20260608_173224.json`.
- The live Family A shadow loop was restarted on 2026-06-09 with size grid
  `10000,25000,50000,100000,200000` under `caffeinate`. The first large-grid
  sample wrote
  `diagnostics/multileg_live_shadow_large_20260609_121344_summary.json` with
  40 candidates, 8 shapes, 6 viable candidates, and best shape
  `A.USDT.AGG_USDC_PSM_DAI.AGG_WETH.NATIVE_USDT`; net was still negative at
  about `-49.21 USDC`, and leading-shape quote age was about 16-17 seconds.
- A local anvil mainnet fork deploy sanity check passed: deploy script ran,
  key allowlist entries were readable, LitePSM `tin()/tout()` returned zero, and
  Uni V3 QuoterV2 returned a WETH->USDT quote on the fork.
- The mock test logic was additionally executed on an in-process EVM (`py-evm`):
  9/9 checks (auth, allowlist, flash repay, profit-basket revert, bounded +
  paid builder payment, multi-token sweep, working-capital mode).
- The executor's `executeArb` calldata decodes cleanly against the **compiled
  contract ABI** (detector → executor → ABI round-trip), confirming
  executor/contract agreement.

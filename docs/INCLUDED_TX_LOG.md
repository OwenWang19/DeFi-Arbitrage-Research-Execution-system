# Included Transaction Log

This file is the single project-wide ledger for any live transaction that was
included on-chain, regardless of strategy.

Append here whenever local logs, CSVs, receipts, or chain data confirm
`included=True` or an on-chain successful receipt for any method:

- callback single execution
- callback router
- callback router with Curve
- native / aggregator
- any future live strategy

Do not record private keys, RPC URLs, auth headers, or raw secret-bearing
payloads here.

Preferred fields for each entry:

- Timestamp and timezone.
- Strategy / method.
- Transaction hash.
- Block number.
- Route summary.
- Size.
- Profit token and token-level profit.
- Gas used, gas fee, explicit bribe, and estimated wallet-level net if known.
- Submit timing if known.
- Evidence files: local log, CSV, diagnostics, receipt, or Etherscan.
- Notes on whether the route actually used the named strategy component.

Structured workbook:

- `reports/router_included_ledger.xlsx` is the project-local spreadsheet view
  of included transactions. As of 2026-06-12 09:11 +08 it contains one row per
  locally confirmed on-chain included tx across single-pool callback,
  multi-pool router callback, and Curve-router callback strategies. Use the
  workbook for sortable columns such as tx hash, strategy, priority fee, bribe
  share, size, route, profit, gas, evidence, and status.

## 2026-06-16 23:03 +08 - Multi-Leg Native-First NU Included Transaction

### Multi-Leg Morpho + Native + OKX Aggregator - NU

- Strategy / method: multi-leg Morpho + Native arbitrage, Native-first `NU`
  direction.
- Tx:
  `0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`
- Included at: local submit summary timestamp `2026-06-16 23:03:14 +08`.
- Block / target: `25330855`.
- Contract:
  `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`.
- Route summary:
  `USDC -> Native -> WETH -> DexAggregator/OKX -> USDC`.
- Size:
  `100000 USDC`.
- Detector net:
  `9.4859 USDC`.
- Final pre-submit check:
  `eth_call ok=true`, `gas_estimate=3,002,147`, calldata bytes `12,132`.
- Tx gas limit:
  `3,752,683`.
- Explicit builder payment / tx value:
  `0.004992578947368422 ETH`.
- Max priority fee:
  `1 gwei`.
- Receipt reconciliation:
  public RPC receipt shows status `1`, gas used `2,343,274`, effective gas
  price `1.506544605 gwei`, and wallet USDC transfer net
  `+6.278888 USDC`.
- Actual ETH costs:
  gas `0.00353024680273677 ETH` plus direct builder payment / tx value
  `0.004992578947368422 ETH`, total `0.008522825750105192 ETH`.
- Actual economic net:
  token-positive but USD-negative after ETH costs. At about `1792.59 USDC/ETH`,
  realized net is approximately `-8.9990 USDC`; at the internal
  `ETH=1900` model, approximately `-9.9145 USDC`.
- Relay / builder evidence:
  submitted to bloXroute, Titan, Beaver, and Flashbots; local wait result marked
  the bloXroute path included in block `25330855`.
- Evidence:
  - `logs/multileg_hot_live_submit_native_first_nu_fixedgrid_50k_100k_150k_200k_250k_300k_400k_450k_500k_okx3p_parallel3_okxslip50_detfloor0_gas2m_base15_eth1900_prio1_stop05_20260616_222544.log`
  - `diagnostics/multileg_hot_block_submit_20260616_230312_NU_grid_100000_summary.json`
  - Etherscan:
    `https://etherscan.io/tx/0x369f8d2cdd0879f6e88450b0c88d6bb23e44711a9270413671fa2bcb98cabfa6`

## 2026-06-16 08:25 +08 - Callback Router Bribe60 / Priority Fee 1 Included Transaction

### Callback Router - WETH/USDC Same-Nonce Variant

- Strategy / method: callback multi-pool router.
- Tx:
  `0x2cd60f704267b4deb9aeb02d4430b2d8e73999e606e0f9b7980e65f5d77df705`
- Included at: `2026-06-16 08:25:53 +08`.
- Block / target: `25326479`.
- Contract: `0x5017377b172462c53f135e8A59DF45b19Fc94618`.
- Pair: `WETH/USDC`.
- Exact size: `17.749980527636623 WETH`.
- On-chain token profit:
  `3.831126 USDC` from `RouterCallbackArbExecuted`.
- Gas:
  - `gasUsed = 427,575`.
  - `effectiveGasPrice = 1.058498139 gwei`.
  - gas fee about `0.000452590994822925 ETH`, valued at about
    `0.811833 USDC` using the monitor's contemporaneous ETH/USDC conversion.
- Explicit builder bribe:
  `0.000967110010865098 ETH`, about `1.734763 USDC`.
- Approx wallet-level net:
  about `1.284529 USDC` after actual gas and explicit bribe.
- Evidence:
  - `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260615_205215.csv`
  - `diagnostics/router_bundles/router_bundle_25326479_0x2cd60f704267b4deb9aeb02d4430b2d8e73999e606e0f9b7980e65f5d77df705_same_nonce_size_variants_WETH_USDC.json`
  - `reports/callback_router_recent_included_actual_net_20260616.csv`
  - Etherscan:
    `https://etherscan.io/tx/0x2cd60f704267b4deb9aeb02d4430b2d8e73999e606e0f9b7980e65f5d77df705`

## 2026-06-12 08:02 +08 - Callback Router Bribe60 / Priority Fee 1 Included Transactions

### Callback Router - WETH/USDC Same-Nonce Variant

- Strategy / method: callback multi-pool router.
- Tx:
  `0x5d3c76b6d8e75bf86740a3fb1efcf22d7422adf8c79ef8344df2b7152c84d6e4`
- Included at: `2026-06-12 01:15:47 +08`.
- Block / target: `25295649`.
- Contract: `0x5017377b172462c53f135e8A59DF45b19Fc94618`.
- Route summary:
  `USDC 0.05%:7.3000W(68.9%) + USDC 0.01%:3.3000W(31.1%)`.
- Exact size: `10.600747059811269 WETH`.
- Size variant: `0.8x` same-nonce variant. The submitted target had variants
  `13.249960W`, `10.600747W`, `7.950560W`, and `6.625467W`; this included tx
  was the second variant, not the maximum/best size candidate.
- CSV expected token net:
  `2.102258543743077 USDC`.
- On-chain token profit:
  `6.450335 USDC` from `RouterCallbackArbExecuted`.
- Gas / bribe:
  - `gasUsed = 475,859`.
  - `effectiveGasPrice = 1.367771766 gwei`.
  - gas fee `0.000650866504796994 ETH`, about `1.066764 USDC` using the
    monitor's contemporaneous bribe conversion.
  - explicit builder bribe `0.001923981903734577 ETH`, about
    `3.153388 USDC`.
- Approx wallet-level net:
  about `2.230183 USDC` after actual gas and explicit bribe.
- Submit timing:
  - Submit was about `3288ms` before target.
  - Firm quote timing was about `4140-4252ms` before target for the included
    variant.
- Evidence:
  - `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_232124.csv`
  - `logs/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_232124.log`
  - `diagnostics/router_bundles/router_bundle_25295649_0x0ae2cfa4ff332a5dc72564f7972557f86c4de0fc0b5c55ab77e130a0a4e33964_same_nonce_size_variants_WETH_USDC.json`

### Callback Router - WETH/USDT Same-Nonce Variant

- Strategy / method: callback multi-pool router.
- Tx:
  `0x4b3815a0f84ac7cb077a67dc75978cffbeedb89cd4093c131e11874ac7e1a12e`
- Included at: `2026-06-12 01:20:23 +08`.
- Block / target: `25295672`.
- Contract: `0x5017377b172462c53f135e8A59DF45b19Fc94618`.
- Route summary:
  `USDT 0.3%:12.0600W(92.8%) + USDT 0.05%:0.9100W(7.0%) + USDT 0.01%:0.0300W(0.2%)`.
- Exact size: `13.001112184478988 WETH`.
- Size variant: `1.0x` same-nonce variant. The submitted target had variants
  `13.001112W` and `10.400890W`; this included tx was the maximum/best size
  candidate.
- CSV expected token net:
  `0.5775769574185443 USDT`.
- On-chain token profit:
  `2.995513 USDT` from `RouterCallbackArbExecuted`.
- Gas / bribe:
  - `gasUsed = 623,729`.
  - `effectiveGasPrice = 1.309895914 gwei`.
  - gas fee `0.000817020068543306 ETH`, about `1.339038 USDT` using the
    monitor's contemporaneous bribe conversion.
  - explicit builder bribe `0.000528616786176495 ETH`, about
    `0.866365 USDT`.
- Approx wallet-level net:
  about `0.790110 USDT` after actual gas and explicit bribe.
- Submit timing:
  - Submit was about `3238ms` before target.
  - Firm quote timing was about `4074-4291ms` before target for the included
    variant.
- Variant notes:
  - The other same-nonce CSV-included row
    `0xee38fa06ecb8034ed9530c2dce87afad07e6b7e7a48e7316ae59436c0761c6e2`
    had no receipt when checked and is treated as a CSV row-level false
    positive.
- Evidence:
  - `reports/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_232124.csv`
  - `logs/callback_router_live_router_live_pre55_bribe60_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_232124.log`
  - `diagnostics/router_bundles/router_bundle_25295672_0x4b3815a0f84ac7cb077a67dc75978cffbeedb89cd4093c131e11874ac7e1a12e_same_nonce_size_variants_WETH_USDT.json`

## 2026-06-11 09:20 +08 - Spreadsheet Ledger Backfill

- The project workbook `reports/router_included_ledger.xlsx` was rebuilt as a
  cross-strategy included ledger and backfilled with 9 locally confirmed
  included tx hashes found in docs/logs/CSVs:
  - single-pool callback:
    `0x3da72d62cb25b6d2e3d90c1b27b78187622769ed6cf9921243ab99e1168f59dd`,
    `0x6039d8efe37d3c3bc5c13d38dcd3598400aad0c884cd0caff30bddf26db2d64e`
  - multi-pool router callback:
    `0x1e7c35f47eae368f25a5657b7e5510dcb33715d57ea5436c971ab3493cca187b`,
    `0xee475e89d7952fd0997b94679173668c48471a3e1fb09c00bce6f134460197c1`,
    `0xb6cbf748e424eeba1087cc73a0e049b0c7caba6fc07912bd1bde8a4b204125e5`,
    `0x0f3d69b315524c8bfd112b3d066c53d68a3f66411ef16b3538ac0cd3ccfc7569`,
    `0xa81ba2e38d1cfc6cc80dd22fce52f6473f139264c38d1c2242be07d719d4dba1`,
    `0xe20b18137d6eb2191f2050e6cd3c97dbf0647f99c635f129c436d11bf4c12d44`
  - Curve-router callback:
    `0xeaba07b6169f94e63f354fb19c1de6b6099bd80b23b56b2ed14ea14875467207`
- No multi-leg aggregator included tx was found in local logs/CSVs during this
  backfill.

## 2026-06-11 06:08 +08 - Callback Router Bribe80 / Priority Fee 1 Included Transaction

### Callback Router - WETH/USDC Same-Nonce Variant

- Strategy / method: callback multi-pool router.
- Tx:
  `0xe20b18137d6eb2191f2050e6cd3c97dbf0647f99c635f129c436d11bf4c12d44`
- Block / target: `25289851`.
- Contract: `0x5017377b172462c53f135e8A59DF45b19Fc94618`.
- Route summary: WETH/USDC callback router, same-nonce size-variant group.
- Exact size: about `11.7532 WETH`.
- CSV expected token net:
  `1.422623270115543 USDC`.
- On-chain token profit:
  `8.144097 USDC` from `RouterCallbackArbExecuted`.
- Gas / bribe:
  - `gasUsed = 430,963`.
  - `effectiveGasPrice = 1.329226547 gwei`.
  - gas fee about `0.000572847460374761 ETH`, about `0.923909 USDC` using
    the monitor's contemporaneous ETH/USDC conversion.
  - explicit builder bribe `0.003528253069593952 ETH`, about
    `5.690493 USDC`.
- Approx wallet-level net:
  about `1.529695 USDC` after actual gas and explicit bribe.
- Submit timing:
  - Submit was about `3901ms` before target.
  - Firm quote timing was about `4661-4754ms` before target for the included
    variant.
- Variant notes:
  - Same-nonce group had 4 tx hashes in the saved raw bundle.
  - The included variant was the largest submitted size in the group.
  - CSV marked all four same-nonce rows as `included=True`; local log receipt
    evidence identified only this tx hash as the actual included transaction,
    while smaller variants returned receipt-not-found warnings.
- Evidence:
  - `reports/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_021023.csv`
  - `logs/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_021023.log`
  - `diagnostics/router_bundles/router_bundle_25289851_0xe20b18137d6eb2191f2050e6cd3c97dbf0647f99c635f129c436d11bf4c12d44_same_nonce_size_variants_WETH_USDC.json`
  - Etherscan:
    `https://etherscan.io/tx/0xe20b18137d6eb2191f2050e6cd3c97dbf0647f99c635f129c436d11bf4c12d44`

## 2026-06-11 04:35 +08 - Callback Router Bribe80 / Priority Fee 1 Included Transactions

### Callback Router - WETH/USDC Same-Nonce Variant

- Strategy / method: callback multi-pool router.
- Tx:
  `0x0f3d69b315524c8bfd112b3d066c53d68a3f66411ef16b3538ac0cd3ccfc7569`
- Block / target: `25289319`.
- Contract: `0x5017377b172462c53f135e8A59DF45b19Fc94618`.
- Route summary: WETH/USDC callback router, same-nonce size-variant group.
- Exact size: about `20.0 WETH`.
- CSV expected token net:
  `1.6482017116850898 USDC`.
- On-chain token profit:
  `9.209108 USDC` from `RouterCallbackArbExecuted`.
- Gas / bribe:
  - `gasUsed = 430,216`.
  - `effectiveGasPrice = 1.201921309 gwei`.
  - gas fee about `0.000517085777872744 ETH`, about `0.841861 USDC` using
    the monitor's contemporaneous ETH/USDC conversion.
  - explicit builder bribe `0.004049416980047939 ETH`, about
    `6.592807 USDC`.
- Approx wallet-level net:
  about `1.774440 USDC` after actual gas and explicit bribe.
- Submit timing:
  - Submit was about `3116ms` before target.
  - Firm quote timing was about `4296-4681ms` before target.
- Variant notes:
  - Same-nonce group had 4 tx hashes in the saved raw bundle.
  - The included variant was the largest submitted size in the group.
- Evidence:
  - `reports/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_021023.csv`
  - `logs/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_021023.log`
  - `diagnostics/router_bundles/router_bundle_25289319_0x0f3d69b315524c8bfd112b3d066c53d68a3f66411ef16b3538ac0cd3ccfc7569_same_nonce_size_variants_WETH_USDC.json`
  - Etherscan:
    `https://etherscan.io/tx/0x0f3d69b315524c8bfd112b3d066c53d68a3f66411ef16b3538ac0cd3ccfc7569`

### Callback Router - WETH/USDC Same-Nonce Variant

- Strategy / method: callback multi-pool router.
- Tx:
  `0xa81ba2e38d1cfc6cc80dd22fce52f6473f139264c38d1c2242be07d719d4dba1`
- Block / target: `25289379`.
- Contract: `0x5017377b172462c53f135e8A59DF45b19Fc94618`.
- Route summary: WETH/USDC callback router, same-nonce size-variant group.
- Exact size: about `19.0 WETH`.
- CSV expected token net:
  `1.3755068341577896 USDC`.
- On-chain token profit:
  `7.879077 USDC` from `RouterCallbackArbExecuted`.
- Gas / bribe:
  - `gasUsed = 460,352`.
  - `effectiveGasPrice = 1.178198352 gwei`.
  - gas fee about `0.000542385967739904 ETH`, about `0.883053 USDC` using
    the monitor's contemporaneous ETH/USDC conversion.
  - explicit builder bribe `0.003379437590029867 ETH`, about
    `5.502027 USDC`.
- Approx wallet-level net:
  about `1.493997 USDC` after actual gas and explicit bribe.
- Submit timing:
  - Submit was about `3367ms` before target.
  - Firm quote timing was about `4441-4539ms` before target.
- Variant notes:
  - Same-nonce group had 4 tx hashes in the saved raw bundle.
  - The included variant was the largest submitted size in the group.
- Evidence:
  - `reports/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_021023.csv`
  - `logs/callback_router_live_router_live_pre55_bribe80_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screen450k_prio1_20260611_021023.log`
  - `diagnostics/router_bundles/router_bundle_25289379_0xa81ba2e38d1cfc6cc80dd22fce52f6473f139264c38d1c2242be07d719d4dba1_same_nonce_size_variants_WETH_USDC.json`
  - Etherscan:
    `https://etherscan.io/tx/0xa81ba2e38d1cfc6cc80dd22fce52f6473f139264c38d1c2242be07d719d4dba1`

## 2026-06-09 06:11:49 +08 - Curve Router Contract, Same-Quote USDC Route

- Strategy / method: callback router with Curve contract.
- Tx:
  `0xeaba07b6169f94e63f354fb19c1de6b6099bd80b23b56b2ed14ea14875467207`
- Block: `25275604`.
- Contract: `0x799Acc7253537D59B873Bcf3e284236764cD8B1f`.
- Final quote token: `USDC`.
- Route:
  `USDC 0.01%:3.3000 WETH (100.0%)`.
- Exact size: `3.3002725007610176 WETH`.
- Important note: this transaction ran through the Curve router contract but
  did not actually use Curve conversion. `opposite_quote_out = 0` and
  `curve_converted_out = 0`.
- CSV token gross / expected token profit:
  `6.237677999999505 USDC`.
- On-chain token profit:
  `6.237509 USDC`.
- Gas:
  - `gasUsed = 374,510`.
  - `effectiveGasPrice = 3.967167489 gwei`.
  - gas fee about `0.00148574389630539 ETH`.
- Explicit builder bribe:
  `0.001761703817445815 ETH`.
- Approx wallet-level net:
  about `0.7 USDC` profit, depending on ETH/USDC conversion used.
- Submit timing:
  - `06:11:47.179` same-nonce variant submit.
  - `06:11:49.334` local process observed block `25275604`.
  - Submit to local block-seen delta: about `2.15s`.
- Variant notes:
  - `--pre-block-seconds 6` was configured.
  - Only one variant was submitted.
  - The included variant was the `0.6x` size candidate, not the initial best
    screen size.
- Evidence:
  - `logs/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260608_211804.log`
  - `reports/callback_curve_router_live_curve_live_pre6_bribe85_sizevariants_1_08_06_05_costgas101_rawstats_conflict_bloxtrace_screenneg10_20260608_211804.csv`
  - `diagnostics/curve_router_bundles/curve_bundle_25275604_0xeaba07b6169f94e63f354fb19c1de6b6099bd80b23b56b2ed14ea14875467207_USDC_variant_3_300273.json`
  - Etherscan:
    `https://etherscan.io/tx/0xeaba07b6169f94e63f354fb19c1de6b6099bd80b23b56b2ed14ea14875467207`

## Earlier Known Included Router Transactions

These were known included callback router transactions before this ledger was
created. Add more detail if they are re-analyzed later.

### Callback Router - Historical Included Tx

- Tx:
  `0x1e7c35f47eae368f25a5657b7e5510dcb33715d57ea5436c971ab3493cca187b`
- Strategy / method: callback multi-pool router.
- Evidence note: listed in `docs/PROJECT_STATE.md` as an included router
  transaction.

### Callback Router - Historical Included Tx

- Tx:
  `0xee475e89d7952fd0997b94679173668c48471a3e1fb09c00bce6f134460197c1`
- Strategy / method: callback multi-pool router.
- Evidence note: listed in `docs/PROJECT_STATE.md` as an included router
  transaction.

## 2026-06-17 23:44 +08 - 6/18 Cross-Strategy Realized-Profit Report

- Scope: user-supplied included tx hash list across five strategies:
  single-pool callback, callback router with Curve contract, callback router,
  Morpho + Native + UniV3, and Multi-leg Morpho Native.
- Output files:
  - `reports/included_6_18_realized_profit_report.md`
  - `reports/included_6_18_realized_profit_report.csv`
  - `reports/included_6_18_realized_profit_report.json`
- Notion page:
  `https://app.notion.com/p/382901a51658805b8d53e7aeb23acdb6`
- Uniform realized-profit convention:
  gross = successful contract event profit or swept basket; net = gross minus
  actual receipt gas and actual direct bribe (`tx.value` / `BuilderPayment`),
  with ETH costs converted by the historical WETH/USDC price at the tx block.
  USDC, USDT, and DAI are treated as USD.
- Totals:
  - Arbitrages: `31`
  - Gross: `272.345085 USD`
  - Net: `68.214284 USD`
  - Total WETH size: `529.815074 WETH`
  - Native buy-WETH legs: `49`
  - Native sell-WETH legs: `0`
- Strategy net totals:
  - Single-pool callback: `-8.881138 USD`
  - Curve-router callback: `0.728120 USD`
  - Callback router: `59.335334 USD`
  - Morpho + Native + UniV3: `25.922106 USD`
  - Multi-leg Morpho Native: `-8.890138 USD`

## 2026-06-18 07:35 +08 - Multi-leg Morpho Native Included Tx

- Contract:
  `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`
- Tx:
  `0x13bdc79458d09369466bbe8c39f1dcce8e04f551a438036779e15809e538d123`
- Block / time:
  block `25339450`, UTC `2026-06-17T19:46:11`, Singapore
  `2026-06-18 03:46:11`.
- Receipt:
  status `1`, `gasUsed = 1,907,389`,
  `effectiveGasPrice = 1.302301074 gwei`.
- Realized gross:
  `19.970768 USDC` swept to the profit wallet.
- Costs:
  direct builder payment `0.007253127213805997 ETH`; receipt gas
  `0.002483994743235786 ETH`; total ETH cost
  `0.009737121957041783 ETH`.
- Approx wallet-level net:
  `+3.033229 USDC` using ETH/USD `1739.481`; about `+2.93` to
  `+3.03 USDC` for ETH/USD `1750-1739`.
- Note:
  strict Singapore-day `2026-06-17` scan found no successful logs for this
  contract; this included tx is UTC `2026-06-17` but Singapore
  `2026-06-18`.
- Evidence:
  `diagnostics/multileg_included_tx_0x13bd_profit_analysis.json`.

## 2026-06-18 07:45 +08 - Multi-leg Morpho Native Included Tx

- Contract:
  `0x52497244d29803F72853FF5Bc5d9017514aA3f7E`
- Tx:
  `0x0554809a5018ede40b20c165b0a8f1ccd228eec36b73bb0d29319ddcb13da455`
- Block / time:
  block `25338926`, UTC `2026-06-17T18:01:11`, Singapore
  `2026-06-18 02:01:11`.
- Local submit summary:
  target `25338926`, `NU_grid_100000`, detector net `+33.0582 USDC`,
  included after private bundle submit with bloXroute, Flashbots, Beaver, and
  Titan relay reporting.
- Receipt:
  status `1`, `gasUsed = 2,488,235`,
  `effectiveGasPrice = 1.158273129 gwei`.
- Realized gross:
  `171.000750 USDC` swept to the profit wallet.
- Costs:
  direct builder payment `0.074964082546179296 ETH`; receipt gas
  `0.002882055739137315 ETH`; total ETH cost
  `0.077846138285316611 ETH`.
- Approx wallet-level net:
  `+33.684255 USDC` using recorded executor ETH/USD `1763.94742`; about
  `+33.111885 USDC` using ETH/USD `1771.3`.
- Evidence:
  `diagnostics/multileg_included_tx_0x0554_profit_analysis.json`.

## 2026-06-18 09:00 +08 - 6/18 Cross-Strategy Report Refresh

- Scope: refreshed the same user-facing 6/18 cross-strategy report with five
  additional included txs supplied by the user.
- Added txs:
  - Callback router:
    `0x71debdd7c0dcc6d27599fbca898c98182017cbd1a99015f67941e831a5dec616`
    and
    `0x2d5be4179825ba09e51598c5cb9564db3c5c79067c5a3ee95ab52d64248a8d1e`.
  - Morpho + Native + UniV3:
    `0x942d1ea133af5a53f62734a6b2c76df68679a7658579629868e9de5000095055`.
  - Multi-leg Morpho Native:
    `0x0554809a5018ede40b20c165b0a8f1ccd228eec36b73bb0d29319ddcb13da455`
    and
    `0x13bdc79458d09369466bbe8c39f1dcce8e04f551a438036779e15809e538d123`.
- Updated output files:
  `reports/included_6_18_realized_profit_report.md`,
  `reports/included_6_18_realized_profit_report.csv`, and
  `reports/included_6_18_realized_profit_report.json`.
- Notion page updated:
  `https://app.notion.com/p/382901a51658805b8d53e7aeb23acdb6`.
- Rounded Notion-facing display values to two decimal places. The refreshed
  totals are: `36` arbitrages, gross `512.93 USD`, net `123.44 USD`, total WETH
  size `695.50`, Native buy-WETH legs `57`, Native sell-WETH legs `0`.

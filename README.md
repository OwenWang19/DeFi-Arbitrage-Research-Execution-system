# DeFi Arbitrage Research & Execution System

Research and execution stack for on-chain arbitrage across Ethereum DeFi
liquidity sources. The project combines Python market monitors, route
optimizers, Solidity executors, fork/mainnet simulations, and private relay
submission logic.

The repo is organized around real execution constraints: firm quote freshness,
Uniswap V3 callback repayment, Morpho flash liquidity, gas and builder-payment
profit gates, same-nonce size variants, and receipt-level profit accounting.

## What It Builds

- Python monitors that watch Native RFQ/CreditVault quotes, Uniswap V3 pools,
  and aggregator quotes from OKX, 1inch, and 0x.
- Solidity executors for Uniswap V3 callback arbitrage, callback routing,
  Morpho flash-liquidity routes, and multi-leg Native/aggregator routes.
- Route detectors that compare single-pool, multi-pool, aggregator, and
  Native-first paths under real quote-age and gas constraints.
- Mainnet/fork validation that gates submissions through `eth_call`,
  `estimateGas`, on-chain balance/profit checks, and private relay submission.
- Post-trade ledgers that reconcile event-level gross profit, receipt gas,
  direct builder payments, and realized wallet-level net.

## Strategy Families

- **Callback router**: Uniswap V3 callback execution for WETH/USDC and
  WETH/USDT routes, with Native firm quotes and same-nonce size variants.
- **Curve quote-token router**: Extension path for quote-token conversion and
  same-quote routing experiments.
- **Morpho + Native + UniV3**: Morpho Blue flash liquidity with Native and
  Uniswap V3 legs, including final `eth_call` and bribe-aware profit gates.
- **Multi-leg Morpho Native**: Native-first and aggregator-backed route
  families using Morpho flash liquidity, multi-token profit baskets, and
  dynamic `minProfitDelta = gas + builder payment + margin` checks.
- **Aggregator research**: OKX/1inch/0x exact-swap quote integration,
  route-source filtering, and calldata construction for fork/live validation.

## Ethereum Mainnet Results

The 2026-06-18 realized-profit report reconciled receipt-confirmed Ethereum
mainnet arbitrages using successful contract events or swept token baskets as
gross profit, then subtracting actual receipt gas and direct builder payments.
ETH costs were converted with historical WETH/USDC pricing at the transaction
block.

- **36 included arbitrages** across five Ethereum strategy lines.
- **512.93 USD gross profit** and **123.44 USD realized net profit**.
- **695.50 WETH** routed through the included opportunities.
- Callback router: **21 included txs**, **199.68 USD gross**, **68.52 USD net**.
- Morpho + Native + UniV3: **9 included txs**, **93.67 USD gross**,
  **35.67 USD net**.
- Multi-leg Morpho Native: **3 included txs**, **197.25 USD gross**,
  **27.41 USD net**.

See `docs/INCLUDED_TX_LOG.md`, `docs/PROJECT_STATE.md`, and
`docs/strategies/` for strategy notes and local evidence references. Raw logs,
diagnostics, calldata dumps, reports, environment files, and local tool state
are intentionally excluded from the public snapshot.

## Security And Secrets

This repository is designed to be configured by environment variables. Private
keys, API keys, RPC URLs, auth headers, raw bundle diagnostics, and generated
live logs are excluded from version control.

Before publishing this public snapshot, the repository was checked for common
secret patterns and literal credential values. The committed code should contain
only environment variable names, placeholders, public contract addresses, and
public transaction hashes.

## Repository Map

- `contracts/` - Foundry Solidity contracts, deployment scripts, and tests.
- `feeds/` - Native, OKX, 1inch, 0x, Curve, and Uniswap V3 data clients.
- `optimizer/` - Route detectors and profit calculators.
- `executor/` - Transaction builders, simulation helpers, and private relay
  clients.
- `scripts/` - Replay, audit, trace, and one-off operational tools.
- `docs/` - Project state, runbooks, experiment notes, and strategy writeups.
- `tests/` - Python regression tests for detector/executor behavior.

## Local Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Solidity tests use Foundry:

```bash
forge test
```

Python tests can be run with:

```bash
pytest
```

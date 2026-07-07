# Live Runbook

This file is the operational checklist for live processes. Always re-check the
current state before acting.

## Check Running Processes

Use:

```bash
tmux list-sessions
ps aux | rg "callback_router_monitor.py|callback_curve_router_monitor.py|aggregator_monitor.py|caffeinate" | rg -v rg
```

Look for:

- Session name.
- Script name.
- Contract address.
- `--pre-block-seconds`.
- Bribe env such as `CALLBACK_BRIBE_SHARE`.
- Size variant settings.
- Log label and CSV path.

The process list and latest log are the source of truth for current parameters.
`docs/PROJECT_STATE.md` can contain stale last-observed values.

## Check Recent Logs

Router latest log may be linked:

```bash
tail -n 80 logs/callback_router_live_latest.log
```

If the symlink is missing or stale:

```bash
ls -lt logs/*callback_router* | head -20
tail -n 80 "$(ls -t logs/*callback_router*.log | head -1)"
```

Curve router:

```bash
tail -n 80 logs/callback_curve_router_live_latest.log
```

Aggregator:

```bash
ls -lt logs/*aggregator* | head -10
tail -n 80 "$(ls -t logs/*aggregator*.log | head -1)"
```

## Check Recent CSV Results

```bash
ls -lt reports | head -30
```

Quick router summary:

```bash
python3 - <<'PY'
from pathlib import Path
import csv
p = sorted(Path("reports").glob("*callback_router*pre*.csv"), key=lambda x: x.stat().st_mtime)[-1]
rows = list(csv.DictReader(p.open()))
print("csv", p)
print("rows", len(rows))
for key in ["submitted", "included", "missed", "stale"]:
    if rows and key in rows[0]:
        print(key, sum(str(r.get(key, "")).lower() == "true" for r in rows))
PY
```

Adjust field names as needed; CSV schemas have changed across experiments.

## Data Scope Before Analysis

Before answering live-result questions, first decide which data is actually
needed. Do not default to broad scans over `logs/`, `reports/`, and
`diagnostics/` together unless the user asks for a cross-strategy historical
audit.

Recommended order:

1. Current running process and its explicit `--csv-path`.
2. The matching latest strategy log, usually via a `latest` symlink or the
   process command.
3. Submit rows only, identified by non-empty `tx_hash`,
   `submit_status in (included, missed)`, or strategy-specific submit markers.
4. Chain receipt checks for submitted tx hashes when inclusion/profit matters.
5. Full logs or diagnostics only when debugging timing, reverts, traces, or
   missed-submit causes.

This keeps routine status checks fast and avoids expensive full-directory
searches across large historical diagnostics.

For the Morpho Native UniV3 WETH/USDC line, the current primary files are:

- CSV: `reports/morpho_native_univ3_weth_usdc_live_pre6_bribe60_skipsim_variants_1_09_08_06_fullrefresh120_20260612_140509.csv`
- Log: `logs/morpho_native_univ3_weth_usdc_live_pre6_bribe60_skipsim_variants_1_09_08_06_fullrefresh120_20260612_140509.log`
- Latest monitor symlink:
  `logs/morpho_native_univ3_weth_usdc_monitor_latest.log`

For quick Morpho profit/inclusion checks, read the CSV first and filter to
submit rows. The routine CSV is small compared with the live log; the log
contains every `[BASE]`, `[EXACT]`, and `[NO EXACT]` cycle and should be opened
only when those details matter.

## Restart Callback Router Safely

1. Inspect the current process and watchdog command.
2. Decide whether to kill the existing tmux session or create a new session.
3. Make sure the old watchdog cannot restart stale parameters.
4. Start the new process with a unique label and CSV path.
5. Confirm the new log prints the intended parameters.
6. Update `docs/PROJECT_STATE.md` and `docs/EXPERIMENT_LOG.md`.

Example checks after restart:

```bash
ps aux | rg "callback_router_monitor.py|caffeinate" | rg -v rg
tail -n 50 "$(ls -t logs/*callback_router*.log | head -1)"
```

## Included/Missed Interpretation

Do not infer inclusion from submit logs alone.

Useful log lines:

- `[ROUTER SAME NONCE VARIANTS SUBMIT]`
- `Submitting router one-block bundle`
- `Bundle INCLUDED`
- `Bundle missed`
- `[ROUTER MISSED DIAG OK]`
- `[ROUTER TRACE COINBASE]`
- `[ROUTER BLOXROUTE TRACE ...]`

For target-block diagnostics:

- `traceValueWei > 0` and `matched=True` means the bribe call path executed in
  that simulated state.
- `traceValueWei = 0`, `callCount = 0`, and low gas can mean the transaction
  reverted before the bribe path.
- `gasUsed < 350k` is currently used as a NativeCallFailed proxy for the router
  callback path.
- `350k-450k` can indicate mid-execution revert, depending on route shape.
- Higher gas with low/no bribe may need case-specific analysis.

## Wallet and Balance Checks

Do not print private keys or secrets.

Use normal RPC or existing scripts to check balances. If an operation fails with
insufficient funds:

1. Record the failing log line.
2. Identify whether it blocks eth_call, tx build, or live submit.
3. Do not assume smaller size variants fix ETH balance needs; tx value and gas
   assumptions can still require wallet ETH.
4. Update `docs/EXPERIMENT_LOG.md` if the balance issue affects live behavior.

## Relay and DNS Checks

Flashbots HTTP `405` on a plain GET/HEAD can be normal. DNS failure is not.

Basic checks:

```bash
dig relay.flashbots.net
curl -I https://relay.flashbots.net/
```

Relay APIs such as `getBundleStatsV2` or conflicting bundle endpoints may return
403 depending on auth/access. Treat 403 as an access limitation, not proof of
builder behavior.

## Documentation After Live Changes

After any live restart, parameter change, code change, or material result:

1. Add an entry to `docs/EXPERIMENT_LOG.md`.
2. Update `docs/PROJECT_STATE.md` if current live state changed.
3. Update the relevant strategy doc if the finding is durable.

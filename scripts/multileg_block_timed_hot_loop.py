#!/usr/bin/env python3
"""
Block-timed hot shadow loop for the multi-leg Morpho + Native line.

This is shadow / fork-only by default: each new Ethereum block opens one target
window, starts hot detection at target_timestamp - pre_target_s, and triggers
fork replay only if the detector finds a positive candidate before the stop
cutoff. Optional live private submit is available behind explicit environment
gates and still requires the submit script's final eth_call.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from web3 import Web3

ROOT = Path(__file__).resolve().parents[1]

NATIVE_FIRST_NW_SHAPE = "NW.WETH.NATIVE_SELL_WETH.AGG_BUY_WETH_USDC"
NATIVE_FIRST_NU_SHAPE = "NU.USDC.NATIVE_BUY_WETH.AGG_SELL_WETH_USDC"


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def env_str(name: str, default: str) -> str:
    return os.environ.get(name, default)


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def latest_block(w3: Web3) -> tuple[int, int]:
    block = w3.eth.get_block("latest", full_transactions=False)
    if not block:
        raise RuntimeError("empty latest block")
    return int(block["number"]), int(block["timestamp"])


def sleep_until(deadline: float, stop_file: Path) -> bool:
    while True:
        if stop_file.exists():
            return False
        remaining = deadline - time.time()
        if remaining <= 0:
            return True
        time.sleep(min(remaining, 0.2))


def run_command(args: list[str], env: dict[str, str], timeout_s: float | None = None) -> int:
    try:
        return subprocess.run(args, cwd=ROOT, env=env, timeout=timeout_s).returncode
    except subprocess.TimeoutExpired:
        return 124


def start_command(args: list[str], env: dict[str, str]) -> subprocess.Popen:
    return subprocess.Popen(args, cwd=ROOT, env=env)


def wait_for_processes(
    items: list[dict[str, Any]],
    *,
    deadline: float,
    stop_file: Path,
) -> list[dict[str, Any]]:
    pending = list(items)
    done: list[dict[str, Any]] = []
    while pending:
        if stop_file.exists() or time.time() >= deadline:
            break
        for item in list(pending):
            proc = item["proc"]
            rc = proc.poll()
            if rc is None:
                continue
            item["rc"] = rc
            done.append(item)
            pending.remove(item)
        if pending:
            time.sleep(0.05)

    for item in pending:
        proc = item["proc"]
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=0.5)
        item["rc"] = 124
        done.append(item)
    return done


def load_summary(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text()) if path.exists() else {}


def rotated_csv_values(csv_values: str, cursor: int, count: int) -> str:
    values = [x.strip() for x in (csv_values or "").split(",") if x.strip()]
    if count <= 0 or count >= len(values):
        return ",".join(values)
    start = cursor % len(values)
    return ",".join(values[(start + i) % len(values)] for i in range(count))


def parse_float_csv(csv_values: str, default: list[float]) -> list[float]:
    values: list[float] = []
    for raw in (csv_values or "").split(","):
        raw = raw.strip()
        if not raw:
            continue
        try:
            val = float(raw)
        except ValueError:
            continue
        if val > 0:
            values.append(val)
    return values or list(default)


def parse_direction_csv(csv_values: str, default: set[str]) -> set[str]:
    values = {x.strip().upper() for x in (csv_values or "").split(",") if x.strip()}
    values = {x for x in values if x in {"NW", "NU"}}
    return values or set(default)


def parse_str_csv(csv_values: str) -> list[str]:
    return [x.strip() for x in (csv_values or "").split(",") if x.strip()]


def fmt_size(value: float) -> str:
    text = f"{value:.10f}".rstrip("0").rstrip(".")
    return text if text else "0"


def build_fixed_nu_usdc_plan(size: float, *, source: str = "fixed_usdc_grid") -> dict[str, str]:
    label_size = fmt_size(size).replace(".", "p")
    return {
        "label": f"NU_grid_{label_size}",
        "families": "NU",
        "hot_shapes": NATIVE_FIRST_NU_SHAPE,
        "size_grid": fmt_size(size),
        "prior_size_weth": "",
        "prior_profit_usdc": source,
        "prior_source": source,
    }


def build_fixed_nu_usdc_plans(size_grid_usdc: list[float]) -> list[dict[str, str]]:
    plans: list[dict[str, str]] = []
    for size in size_grid_usdc:
        if size <= 0:
            continue
        plans.append(build_fixed_nu_usdc_plan(size))
    return plans


def best_decision(summary: dict[str, Any]) -> tuple[str, int, float, str]:
    net = summary.get("best_net_profit_usdc")
    idx = summary.get("best_candidate_index")
    shape = summary.get("best_shape_id") or ""
    if net is not None and idx is not None and float(net) > 0:
        return "positive", int(idx), float(net), shape
    return "none", -1, float(net or 0.0), shape


def parse_scan_specs(raw: str, *, families: str, shapes: str, size_grid: str) -> list[dict[str, str]]:
    """
    Parse semicolon-separated hot scan specs.

    Format:
      label|families|hot_shapes|size_grid

    Example:
      A|A|A.USDT.AGG_WETH.NATIVE_USDT|100000,150000;
      AR|AR|AR.WETH.AGG_SELL_WETH.NATIVE_BUY_WETH_USDT|5,10
    """
    specs: list[dict[str, str]] = []
    for raw_spec in (raw or "").split(";"):
        raw_spec = raw_spec.strip()
        if not raw_spec:
            continue
        parts = [p.strip() for p in raw_spec.split("|")]
        if len(parts) != 4:
            raise ValueError(f"bad MULTILEG_HOT_SCAN_SPECS entry: {raw_spec!r}")
        label, spec_families, spec_shapes, spec_size_grid = parts
        specs.append({
            "label": label or f"scan{len(specs)}",
            "families": spec_families,
            "hot_shapes": spec_shapes,
            "size_grid": spec_size_grid,
        })
    if specs:
        return specs
    return [{
        "label": "main",
        "families": families,
        "hot_shapes": shapes,
        "size_grid": size_grid,
    }]


class NativeFirstSizer:
    """Local USDC-pair prior for Native-first OKX hot scans."""

    def __init__(self, native, uni, detector, full_refresh_seconds: float):
        self.native = native
        self.uni = uni
        self.detector = detector
        self.full_refresh_seconds = max(0.0, float(full_refresh_seconds))
        self._last_full_refresh = time.time()

    @classmethod
    async def create(cls, full_refresh_seconds: float):
        from config.settings import CALLBACK_PAIR_CONFIGS, ETH_RPC_HTTP, ETH_RPC_WS
        from feeds.native_rfq import NativeRFQClient
        from feeds.uniswap_v3_pool import UniswapV3Monitor
        from optimizer.callback_router_detector import CallbackRouterDetector

        cfg = next(c for c in CALLBACK_PAIR_CONFIGS if c["quote_symbol"] == "USDC")
        native = NativeRFQClient(
            quote_address=cfg["quote_address"],
            quote_symbol=cfg["quote_symbol"],
            quote_decimals=cfg["quote_decimals"],
        )
        uni = UniswapV3Monitor(
            ETH_RPC_HTTP,
            ETH_RPC_WS,
            pools=cfg["pools"],
            quote_address=cfg["quote_address"],
            quote_symbol=cfg["quote_symbol"],
            quote_decimals=cfg["quote_decimals"],
        )
        await native.update_orderbook()
        await uni.initialize()
        return cls(native, uni, CallbackRouterDetector(native, uni), full_refresh_seconds)

    async def refresh(self) -> None:
        await self.native.update_orderbook()
        now = time.time()
        if self.uni.is_ready() and (
            self.full_refresh_seconds <= 0
            or now - self._last_full_refresh < self.full_refresh_seconds
        ):
            await self.uni.refresh_light_state()
        else:
            await self.uni.refresh_full_state(reason="multileg-native-first-periodic")
            self._last_full_refresh = time.time()

    async def close(self) -> None:
        close = getattr(self.native, "close", None)
        if close is not None:
            await close()

    def build_scan_plan(
        self,
        multipliers: list[float],
        fallback_weth: float,
        directions: set[str],
    ) -> list[dict[str, str]]:
        # NW local analogue: buy WETH on Uni, sell WETH to Native.
        nw_best = self.detector.find_best_candidate(
            gas_cost_quote=0.0,
            directions=("buy_uni_split_sell_native",),
        ) if "NW" in directions else None
        # NU local analogue: buy WETH from Native, sell WETH on Uni.
        nu_best = self.detector.find_best_candidate(
            gas_cost_quote=0.0,
            directions=("buy_native_sell_uni_split",),
        ) if "NU" in directions else None

        plans: list[dict[str, str]] = []
        for multiplier in multipliers:
            nw_size_weth = nw_best.size_weth if nw_best is not None else fallback_weth
            if "NW" in directions and nw_size_weth > 0:
                plans.append({
                    "label": f"NW_{fmt_size(multiplier)}x",
                    "families": "NW",
                    "hot_shapes": NATIVE_FIRST_NW_SHAPE,
                    "size_grid": fmt_size(nw_size_weth * multiplier),
                    "prior_size_weth": fmt_size(nw_size_weth),
                    "prior_profit_usdc": fmt_size(nw_best.estimated_profit_quote) if nw_best is not None else "fallback",
                    "prior_source": "best" if nw_best is not None else "fallback",
                })

            nu_size_weth = nu_best.size_weth if nu_best is not None else fallback_weth
            if "NU" in directions and nu_size_weth > 0:
                size_weth = nu_size_weth * multiplier
                native_cost = self.native.get_vwap(size_weth, "ask")
                if native_cost is not None:
                    plans.append({
                        "label": f"NU_{fmt_size(multiplier)}x",
                        "families": "NU",
                        "hot_shapes": NATIVE_FIRST_NU_SHAPE,
                        "size_grid": fmt_size(float(native_cost["total_usdt"])),
                        "prior_size_weth": fmt_size(nu_size_weth),
                        "prior_profit_usdc": fmt_size(nu_best.estimated_profit_quote) if nu_best is not None else "fallback",
                        "prior_source": "best" if nu_best is not None else "fallback",
                    })
        return plans


def main() -> int:
    os.chdir(ROOT)
    load_dotenv(ROOT / ".env")
    Path("diagnostics").mkdir(exist_ok=True)
    Path("logs").mkdir(exist_ok=True)

    python = env_str("MULTILEG_PYTHON", "/Users/wangjiashu/quant_env/bin/python")
    rpc_url = env_str("ETH_RPC_HTTP", "")
    if not rpc_url:
        print("[MULTILEG HOT BLOCK] missing ETH_RPC_HTTP", flush=True)
        return 2
    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 5}))

    fork_rpc = env_str("MULTILEG_FORK_RPC", "http://127.0.0.1:8545")
    hot_shapes = env_str(
        "MULTILEG_HOT_SHAPES",
        "A.USDT.AGG_WETH.NATIVE_USDT",
    )
    families = env_str("MULTILEG_HOT_FAMILIES", "A")
    size_grid = env_str("MULTILEG_HOT_SIZE_GRID", "10000,25000")
    scan_specs_raw = env_str("MULTILEG_HOT_SCAN_SPECS", "")
    try:
        scan_specs = parse_scan_specs(scan_specs_raw, families=families, shapes=hot_shapes, size_grid=size_grid)
    except ValueError as exc:
        print(f"[MULTILEG HOT BLOCK] bad_scan_specs={exc}", flush=True)
        return 2
    size_rotate_count = int(env_str("MULTILEG_HOT_SIZE_ROTATE_COUNT", "0") or "0")
    quote_max_age_ms = env_str("MULTILEG_HOT_QUOTE_MAX_AGE_MS", "24000")
    anchored_margin_usdc = env_str("MULTILEG_ANCHORED_MARGIN_USDC", "5")
    taker = env_str("MULTILEG_HOT_TAKER", env_str("MULTILEG_TAKER", "0x5017377b172462c53f135e8A59DF45b19Fc94618"))
    agg_providers = env_str("MULTILEG_AGG_PROVIDERS", "okx")
    native_first_mode = env_str("MULTILEG_NATIVE_FIRST_MODE", "0") == "1"

    block_seconds = env_float("MULTILEG_BLOCK_SECONDS", 12.0)
    pre_target_default = 11.0 if native_first_mode else 8.0
    stop_before_default = 1.0 if native_first_mode else 2.0
    pre_target_s = env_float("MULTILEG_PRE_TARGET_SECONDS", pre_target_default)
    stop_before_s = env_float("MULTILEG_STOP_BEFORE_TARGET_SECONDS", stop_before_default)
    post_observed_block_delay_s = max(0.0, env_float("MULTILEG_POST_OBSERVED_BLOCK_DELAY_SECONDS", 0.0))
    poll_s = env_float("MULTILEG_BLOCK_POLL_SECONDS", 0.2)
    min_net_usdc = env_str("MULTILEG_HOT_MIN_NET_USDC", "0")
    max_agg_legs = env_str("MULTILEG_HOT_MAX_AGGREGATOR_LEGS", "2")
    max_quote_calls = env_str("MULTILEG_HOT_MAX_QUOTE_CALLS", "3")
    prefund_usdt = env_str("MULTILEG_HOT_REPLAY_PREFUND_USDT", "250")
    live_submit = env_str("MULTILEG_HOT_LIVE_SUBMIT", "0") == "1"
    skip_bundle_sim = env_str("MULTILEG_HOT_SKIP_BUNDLE_SIM", "1") == "1"
    priority_fee_gwei = env_str("MULTILEG_PRIORITY_FEE_GWEI", "0")
    tx_gas_limit = env_str("MULTILEG_TX_GAS_LIMIT", "0")
    submit_timeout_s = env_float("MULTILEG_HOT_SUBMIT_TIMEOUT_SECONDS", 18.0)
    stop_file = Path(env_str("MULTILEG_HOT_STOP_FILE", "diagnostics/STOP_MULTILEG_HOT"))
    native_first_multipliers = parse_float_csv(
        env_str("MULTILEG_NATIVE_FIRST_MULTIPLIERS", "1,0.8,0.75,1.25"),
        [1.0, 0.8, 0.75, 1.25],
    )
    native_first_directions = parse_direction_csv(
        env_str("MULTILEG_NATIVE_FIRST_DIRECTIONS", "NU"),
        {"NU"},
    )
    native_first_interval_s = env_float("MULTILEG_NATIVE_FIRST_CANDIDATE_INTERVAL_SECONDS", 1.0)
    native_first_fallback_weth = env_float("MULTILEG_NATIVE_FIRST_FALLBACK_WETH", 0.2)
    native_first_full_refresh_s = env_float("MULTILEG_NATIVE_FIRST_FULL_REFRESH_SECONDS", 120.0)
    native_first_agg_slippage_bps = env_str("MULTILEG_NATIVE_FIRST_AGG_SLIPPAGE_BPS", env_str("MULTILEG_AGG_SLIPPAGE_BPS", "0"))
    native_first_detector_floor_slippage_bps = env_str(
        "MULTILEG_NATIVE_FIRST_AGG_DETECTOR_FLOOR_SLIPPAGE_BPS",
        env_str("MULTILEG_AGG_DETECTOR_FLOOR_SLIPPAGE_BPS", native_first_agg_slippage_bps),
    )
    native_first_floor_buffer_bps = env_str("MULTILEG_OKX_FLOOR_BUFFER_BPS", "0")
    native_first_min_native_notional_usdc = env_str("MULTILEG_NATIVE_FIRST_MIN_NATIVE_NOTIONAL_USDC", "0")
    native_first_parallel_batch_size = max(1, env_int("MULTILEG_NATIVE_FIRST_PARALLEL_BATCH_SIZE", 1))
    native_first_parallel_lanes = parse_str_csv(env_str("MULTILEG_NATIVE_FIRST_PARALLEL_LANES", ""))
    native_first_fixed_usdc_grid = parse_float_csv(
        env_str("MULTILEG_NATIVE_FIRST_FIXED_USDC_GRID", ""),
        [],
    )
    native_first_refine_enabled = env_bool("MULTILEG_NATIVE_FIRST_REFINE_ENABLED", False)
    native_first_refine_step_usdc = env_float("MULTILEG_NATIVE_FIRST_REFINE_STEP_USDC", 25_000.0)

    print(
        "[MULTILEG HOT BLOCK] loop starting "
        f"families={families} hot_shapes={hot_shapes} size={size_grid} "
        f"scan_specs={scan_specs} "
        f"quote_max_age_ms={quote_max_age_ms} anchored_margin_usdc={anchored_margin_usdc} "
        f"agg_providers={agg_providers} "
        f"pre_target_s={pre_target_s:.2f} stop_before_s={stop_before_s:.2f} block_seconds={block_seconds:.2f} "
        f"post_observed_block_delay_s={post_observed_block_delay_s:.3f} "
        f"live_submit={live_submit} skip_bundle_sim={skip_bundle_sim} "
        f"native_first_mode={native_first_mode} native_first_multipliers={native_first_multipliers} "
        f"native_first_directions={','.join(sorted(native_first_directions))} "
        f"native_first_interval_s={native_first_interval_s:.2f} "
        f"native_first_fallback_weth={native_first_fallback_weth:.6f} "
        f"native_first_full_refresh_s={native_first_full_refresh_s:.2f} "
        f"native_first_agg_slippage_bps={native_first_agg_slippage_bps} "
        f"native_first_detector_floor_slippage_bps={native_first_detector_floor_slippage_bps} "
        f"native_first_parallel_batch_size={native_first_parallel_batch_size} "
        f"native_first_parallel_lanes={','.join(native_first_parallel_lanes)} "
        f"native_first_fixed_usdc_grid={','.join(fmt_size(x) for x in native_first_fixed_usdc_grid)} "
        f"native_first_refine_enabled={native_first_refine_enabled} "
        f"native_first_refine_step_usdc={native_first_refine_step_usdc:.2f}",
        flush=True,
    )

    env = os.environ.copy()
    env["MULTILEG_FORK_RPC"] = fork_rpc
    native_first_sizer: NativeFirstSizer | None = None
    native_first_loop: asyncio.AbstractEventLoop | None = None
    if native_first_mode and not native_first_fixed_usdc_grid:
        try:
            native_first_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(native_first_loop)
            native_first_sizer = native_first_loop.run_until_complete(
                NativeFirstSizer.create(native_first_full_refresh_s)
            )
            print("[MULTILEG HOT BLOCK] native_first_sizer_ready pair=WETH/USDC", flush=True)
        except Exception as exc:
            if native_first_loop is not None:
                native_first_loop.close()
            print(f"[MULTILEG HOT BLOCK] native_first_sizer_init_failed={type(exc).__name__}:{exc}", flush=True)
            return 2

    last_block = -1
    while not stop_file.exists():
        try:
            observed_block, block_ts = latest_block(w3)
        except (TimeoutError, RuntimeError, KeyError, ValueError, OSError) as exc:
            print(f"[MULTILEG HOT BLOCK] block_poll_error={type(exc).__name__}:{exc}", flush=True)
            time.sleep(max(poll_s, 0.2))
            continue

        if observed_block <= last_block:
            time.sleep(poll_s)
            continue
        last_block = observed_block

        local_seen = time.time()
        target_block = observed_block + 1
        target_ts = float(block_ts) + block_seconds
        start_at = target_ts - pre_target_s
        effective_start_at = max(start_at, local_seen + post_observed_block_delay_s)
        stop_at = target_ts - stop_before_s
        seen_delay_ms = (local_seen - float(block_ts)) * 1000.0
        print(
            "[MULTILEG HOT BLOCK] observed="
            f"{observed_block} target={target_block} block_ts={block_ts} "
            f"seen_delay_ms={seen_delay_ms:.0f} "
            f"window_start_in_ms={(start_at - local_seen) * 1000:.0f} "
            f"effective_start_in_ms={(effective_start_at - local_seen) * 1000:.0f} "
            f"window_stop_in_ms={(stop_at - local_seen) * 1000:.0f}",
            flush=True,
        )

        if not sleep_until(effective_start_at, stop_file):
            break
        now = time.time()
        if now >= stop_at:
            print(
                f"[MULTILEG HOT BLOCK] skip_late target={target_block} ms_until_stop={(stop_at - now) * 1000:.0f}",
                flush=True,
            )
            continue

        stamp = time.strftime("%Y%m%d_%H%M%S")

        if native_first_mode and (native_first_sizer is not None or native_first_fixed_usdc_grid):
            try:
                if native_first_fixed_usdc_grid:
                    native_first_plans = build_fixed_nu_usdc_plans(native_first_fixed_usdc_grid)
                else:
                    assert native_first_loop is not None
                    assert native_first_sizer is not None
                    native_first_loop.run_until_complete(native_first_sizer.refresh())
                    native_first_plans = native_first_sizer.build_scan_plan(
                        native_first_multipliers,
                        native_first_fallback_weth,
                        native_first_directions,
                    )
            except Exception as exc:
                print(f"[MULTILEG HOT BLOCK] native_first_prior_error={type(exc).__name__}:{exc}", flush=True)
                continue
            print(
                f"[MULTILEG HOT BLOCK] native_first_plan target={target_block} "
                f"candidates={len(native_first_plans)} "
                f"labels={','.join(p['label'] for p in native_first_plans)}",
                flush=True,
            )
            if not native_first_plans:
                continue

            submitted_or_replayed = False

            def detector_paths(plan: dict[str, str]) -> tuple[str, str, str]:
                label = plan["label"]
                return (
                    f"diagnostics/multileg_hot_block_{stamp}_{label}.csv",
                    f"diagnostics/multileg_hot_block_{stamp}_{label}.jsonl",
                    f"diagnostics/multileg_hot_block_{stamp}_{label}_summary.json",
                )

            def detector_command(plan: dict[str, str], out_csv: str, out_jsonl: str, out_summary: str) -> list[str]:
                return [
                    python, "-m", "optimizer.multileg_morpho_native_detector",
                    "--live",
                    "--enable-native", "--enable-aggregator",
                    "--families", plan["families"],
                    "--route-policy", "hot",
                    "--hot-shapes", plan["hot_shapes"],
                    "--max-aggregator-legs", "1",
                    "--max-quote-calls", "2",
                    "--size-grid", plan["size_grid"],
                    "--quote-max-age-ms", quote_max_age_ms,
                    "--anchored-margin-usdc", anchored_margin_usdc,
                    "--min-net-usdc", min_net_usdc,
                    "--min-native-notional-usdc", native_first_min_native_notional_usdc,
                    "--taker", taker,
                    "--agg-providers", agg_providers,
                    "--agg-slippage-bps", native_first_agg_slippage_bps,
                    "--agg-detector-floor-slippage-bps", native_first_detector_floor_slippage_bps,
                    "--agg-floor-buffer-bps", native_first_floor_buffer_bps,
                    "--native-quote-symbol", "USDC",
                    "--out-csv", out_csv,
                    "--out-jsonl", out_jsonl,
                    "--out-summary-json", out_summary,
                    "--quiet",
                ]

            def handle_positive(
                *,
                label: str,
                out_jsonl: str,
                candidate_index: int,
                net: float,
            ) -> None:
                nonlocal submitted_or_replayed
                if time.time() >= stop_at:
                    print(
                        f"[MULTILEG HOT BLOCK] native_first_positive_too_late target={target_block} "
                        f"candidate_index={candidate_index} net={net:.6f}",
                        flush=True,
                    )
                    return

                if live_submit:
                    submit_summary = f"diagnostics/multileg_hot_block_submit_{stamp}_{label}_summary.json"
                    print(
                        f"[MULTILEG HOT BLOCK] native_first_positive target={target_block} "
                        f"candidate_index={candidate_index} net={net:.6f}; private_submit_start",
                        flush=True,
                    )
                    submit_cmd = [
                        python, "scripts/multileg_private_submit_once.py",
                        "--candidate-jsonl", out_jsonl,
                        "--candidate-index", str(candidate_index),
                        "--target-block", str(target_block),
                        "--priority-fee-gwei", priority_fee_gwei,
                        "--gas-limit", tx_gas_limit,
                        "--summary-json", submit_summary,
                        "--live-submit",
                    ]
                    if skip_bundle_sim:
                        submit_cmd.append("--skip-bundle-sim")
                    submit_rc = run_command(submit_cmd, env, timeout_s=submit_timeout_s)
                    print(
                        f"[MULTILEG HOT BLOCK] native_first_private_submit_done target={target_block} "
                        f"rc={submit_rc} summary={submit_summary}",
                        flush=True,
                    )
                    submitted_or_replayed = True
                    return

                replay_summary = f"diagnostics/multileg_hot_block_replay_{stamp}_{label}_summary.json"
                print(
                    f"[MULTILEG HOT BLOCK] native_first_positive target={target_block} "
                    f"candidate_index={candidate_index} net={net:.6f}; fork_replay_start",
                    flush=True,
                )
                replay_cmd = [
                    python, "-m", "executor.multileg_morpho_native_fork_replay",
                    "--candidate-jsonl", out_jsonl,
                    "--candidate-index", str(candidate_index),
                    "--agg-providers", agg_providers,
                    "--prefund-usdt", prefund_usdt,
                    "--summary-json", replay_summary,
                ]
                replay_timeout_s = max(0.2, stop_at - time.time())
                replay_rc = run_command(replay_cmd, env, timeout_s=replay_timeout_s)
                print(
                    f"[MULTILEG HOT BLOCK] native_first_fork_replay_done target={target_block} "
                    f"rc={replay_rc} summary={replay_summary}",
                    flush=True,
                )
                submitted_or_replayed = True

            def run_native_first_parallel_plans(
                plans: list[dict[str, str]],
                *,
                phase: str,
                lane_offset: int = 0,
            ) -> tuple[list[dict[str, Any]], bool]:
                positives: list[dict[str, Any]] = []
                any_timeout = False
                if not plans:
                    return positives, any_timeout
                for batch_start in range(0, len(plans), native_first_parallel_batch_size):
                    batch_idx = batch_start // native_first_parallel_batch_size
                    if time.time() >= stop_at:
                        print(
                            f"[MULTILEG HOT BLOCK] native_first_{phase}_stop_window target={target_block} "
                            f"batch_idx={batch_idx} ms_until_target={(target_ts - time.time()) * 1000:.0f}",
                            flush=True,
                        )
                        break

                    batch = plans[batch_start:batch_start + native_first_parallel_batch_size]
                    running: list[dict[str, Any]] = []
                    print(
                        f"[MULTILEG HOT BLOCK] native_first_{phase}_batch_start target={target_block} "
                        f"batch_idx={batch_idx} labels={','.join(p['label'] for p in batch)} "
                        f"ms_until_target={(target_ts - time.time()) * 1000:.0f}",
                        flush=True,
                    )
                    for offset, plan in enumerate(batch):
                        label = plan["label"]
                        out_csv, out_jsonl, out_summary = detector_paths(plan)
                        child_env = env.copy()
                        lane = ""
                        if native_first_parallel_lanes:
                            lane_index = (lane_offset + batch_start + offset) % len(native_first_parallel_lanes)
                            lane = native_first_parallel_lanes[lane_index]
                            child_env["OKX_KEY_POOL_MODE"] = "project_first"
                            child_env["OKX_PROJECT_LANES"] = lane
                        proc = start_command(detector_command(plan, out_csv, out_jsonl, out_summary), child_env)
                        running.append({
                            "proc": proc,
                            "plan": plan,
                            "label": label,
                            "lane": lane,
                            "out_jsonl": out_jsonl,
                            "out_summary": out_summary,
                            "started_at": time.time(),
                        })
                    completed = wait_for_processes(running, deadline=stop_at, stop_file=stop_file)
                    for item in completed:
                        plan = item["plan"]
                        label = item["label"]
                        lane = item["lane"]
                        rc = int(item.get("rc", 1))
                        elapsed_ms = (time.time() - float(item["started_at"])) * 1000.0
                        if rc == 124:
                            any_timeout = True
                            print(
                                f"[MULTILEG HOT BLOCK] native_first_detector_timeout phase={phase} label={label} "
                                f"target={target_block} lane={lane} elapsed_ms={elapsed_ms:.0f}",
                                flush=True,
                            )
                            continue
                        if rc != 0:
                            print(
                                f"[MULTILEG HOT BLOCK] native_first_detector_failed phase={phase} label={label} "
                                f"rc={rc} target={target_block} lane={lane}",
                                flush=True,
                            )
                            continue
                        status, candidate_index, net, shape = best_decision(load_summary(Path(item["out_summary"])))
                        print(
                            f"[MULTILEG HOT BLOCK] native_first_scan_done phase={phase} label={label} target={target_block} "
                            f"lane={lane} size={plan['size_grid']} prior_weth={plan.get('prior_size_weth','')} "
                            f"prior_profit={plan.get('prior_profit_usdc','')} "
                            f"prior_source={plan.get('prior_source','')} status={status} "
                            f"shape={shape} net={net:.6f} elapsed_ms={elapsed_ms:.0f} "
                            f"ms_until_target={(target_ts - time.time()) * 1000:.0f}",
                            flush=True,
                        )
                        if status == "positive":
                            positives.append({
                                "label": label,
                                "out_jsonl": item["out_jsonl"],
                                "candidate_index": candidate_index,
                                "net": net,
                                "plan": plan,
                                "phase": phase,
                            })
                    if any_timeout:
                        break
                return positives, any_timeout

            if native_first_refine_enabled and native_first_fixed_usdc_grid:
                coarse_positives, coarse_timeout = run_native_first_parallel_plans(
                    native_first_plans,
                    phase="coarse",
                    lane_offset=0,
                )
                all_positives = list(coarse_positives)
                if coarse_positives:
                    best_coarse = max(coarse_positives, key=lambda x: float(x["net"]))
                    try:
                        best_size = float(best_coarse["plan"]["size_grid"])
                    except (TypeError, ValueError, KeyError):
                        best_size = 0.0
                    seen_sizes = {
                        fmt_size(float(p["size_grid"]))
                        for p in native_first_plans
                        if float(p["size_grid"]) > 0
                    }
                    refine_sizes: list[float] = []
                    if best_size > 0 and native_first_refine_step_usdc > 0:
                        for size in (best_size - native_first_refine_step_usdc, best_size + native_first_refine_step_usdc):
                            if size <= 0:
                                continue
                            size_key = fmt_size(size)
                            if size_key in seen_sizes:
                                continue
                            seen_sizes.add(size_key)
                            refine_sizes.append(size)
                    refine_plans = [
                        build_fixed_nu_usdc_plan(size, source=f"refine_from_{fmt_size(best_size)}")
                        for size in refine_sizes
                    ]
                    print(
                        f"[MULTILEG HOT BLOCK] native_first_refine_plan target={target_block} "
                        f"best_label={best_coarse['label']} best_size={fmt_size(best_size)} "
                        f"best_net={float(best_coarse['net']):.6f} "
                        f"refine_sizes={','.join(fmt_size(x) for x in refine_sizes)} "
                        f"ms_until_target={(target_ts - time.time()) * 1000:.0f}",
                        flush=True,
                    )
                    refine_positives, _ = run_native_first_parallel_plans(
                        refine_plans,
                        phase="refine",
                        lane_offset=len(native_first_plans),
                    )
                    all_positives.extend(refine_positives)
                elif coarse_timeout:
                    print(
                        f"[MULTILEG HOT BLOCK] native_first_refine_skipped target={target_block} reason=coarse_timeout",
                        flush=True,
                    )

                if all_positives:
                    best_final = max(all_positives, key=lambda x: float(x["net"]))
                    print(
                        f"[MULTILEG HOT BLOCK] native_first_refine_best target={target_block} "
                        f"label={best_final['label']} phase={best_final['phase']} "
                        f"net={float(best_final['net']):.6f}",
                        flush=True,
                    )
                    handle_positive(
                        label=str(best_final["label"]),
                        out_jsonl=str(best_final["out_jsonl"]),
                        candidate_index=int(best_final["candidate_index"]),
                        net=float(best_final["net"]),
                    )
                continue

            if native_first_parallel_batch_size <= 1:
                for plan_idx, plan in enumerate(native_first_plans):
                    due_at = effective_start_at + plan_idx * max(0.0, native_first_interval_s)
                    if not sleep_until(due_at, stop_file):
                        submitted_or_replayed = True
                        break
                    if time.time() >= stop_at:
                        print(
                            f"[MULTILEG HOT BLOCK] native_first_stop_window target={target_block} "
                            f"plan_idx={plan_idx} ms_until_target={(target_ts - time.time()) * 1000:.0f}",
                            flush=True,
                        )
                        break

                    label = plan["label"]
                    out_csv, out_jsonl, out_summary = detector_paths(plan)
                    detector_timeout_s = max(0.2, stop_at - time.time())
                    detector_rc = run_command(
                        detector_command(plan, out_csv, out_jsonl, out_summary),
                        env,
                        timeout_s=detector_timeout_s,
                    )
                    if detector_rc == 124:
                        print(
                            f"[MULTILEG HOT BLOCK] native_first_detector_timeout label={label} "
                            f"target={target_block} timeout_s={detector_timeout_s:.3f}",
                            flush=True,
                        )
                        break
                    if detector_rc != 0:
                        print(
                            f"[MULTILEG HOT BLOCK] native_first_detector_failed label={label} "
                            f"rc={detector_rc} target={target_block}",
                            flush=True,
                        )
                        break
                    status, candidate_index, net, shape = best_decision(load_summary(Path(out_summary)))
                    print(
                        f"[MULTILEG HOT BLOCK] native_first_scan_done label={label} target={target_block} "
                        f"size={plan['size_grid']} prior_weth={plan.get('prior_size_weth','')} "
                        f"prior_profit={plan.get('prior_profit_usdc','')} "
                        f"prior_source={plan.get('prior_source','')} status={status} "
                        f"shape={shape} net={net:.6f} "
                        f"ms_until_target={(target_ts - time.time()) * 1000:.0f}",
                        flush=True,
                    )
                    if status == "positive":
                        handle_positive(
                            label=label,
                            out_jsonl=out_jsonl,
                            candidate_index=candidate_index,
                            net=net,
                        )
            else:
                for batch_start in range(0, len(native_first_plans), native_first_parallel_batch_size):
                    batch_idx = batch_start // native_first_parallel_batch_size
                    due_at = effective_start_at + batch_idx * max(0.0, native_first_interval_s)
                    if not sleep_until(due_at, stop_file):
                        submitted_or_replayed = True
                        break
                    if time.time() >= stop_at:
                        print(
                            f"[MULTILEG HOT BLOCK] native_first_stop_window target={target_block} "
                            f"batch_idx={batch_idx} ms_until_target={(target_ts - time.time()) * 1000:.0f}",
                            flush=True,
                        )
                        break

                    batch = native_first_plans[batch_start:batch_start + native_first_parallel_batch_size]
                    running: list[dict[str, Any]] = []
                    print(
                        f"[MULTILEG HOT BLOCK] native_first_parallel_batch_start target={target_block} "
                        f"batch_idx={batch_idx} labels={','.join(p['label'] for p in batch)} "
                        f"ms_until_target={(target_ts - time.time()) * 1000:.0f}",
                        flush=True,
                    )
                    for offset, plan in enumerate(batch):
                        label = plan["label"]
                        out_csv, out_jsonl, out_summary = detector_paths(plan)
                        child_env = env.copy()
                        lane = ""
                        if native_first_parallel_lanes:
                            lane = native_first_parallel_lanes[(batch_start + offset) % len(native_first_parallel_lanes)]
                            child_env["OKX_KEY_POOL_MODE"] = "project_first"
                            child_env["OKX_PROJECT_LANES"] = lane
                        proc = start_command(detector_command(plan, out_csv, out_jsonl, out_summary), child_env)
                        running.append({
                            "proc": proc,
                            "plan": plan,
                            "label": label,
                            "lane": lane,
                            "out_jsonl": out_jsonl,
                            "out_summary": out_summary,
                            "started_at": time.time(),
                        })
                    completed = wait_for_processes(running, deadline=stop_at, stop_file=stop_file)
                    positives: list[dict[str, Any]] = []
                    timed_out = False
                    for item in completed:
                        plan = item["plan"]
                        label = item["label"]
                        lane = item["lane"]
                        rc = int(item.get("rc", 1))
                        elapsed_ms = (time.time() - float(item["started_at"])) * 1000.0
                        if rc == 124:
                            timed_out = True
                            print(
                                f"[MULTILEG HOT BLOCK] native_first_detector_timeout label={label} "
                                f"target={target_block} lane={lane} elapsed_ms={elapsed_ms:.0f}",
                                flush=True,
                            )
                            continue
                        if rc != 0:
                            print(
                                f"[MULTILEG HOT BLOCK] native_first_detector_failed label={label} "
                                f"rc={rc} target={target_block} lane={lane}",
                                flush=True,
                            )
                            continue
                        status, candidate_index, net, shape = best_decision(load_summary(Path(item["out_summary"])))
                        print(
                            f"[MULTILEG HOT BLOCK] native_first_scan_done label={label} target={target_block} "
                            f"lane={lane} size={plan['size_grid']} prior_weth={plan.get('prior_size_weth','')} "
                            f"prior_profit={plan.get('prior_profit_usdc','')} "
                            f"prior_source={plan.get('prior_source','')} status={status} "
                            f"shape={shape} net={net:.6f} elapsed_ms={elapsed_ms:.0f} "
                            f"ms_until_target={(target_ts - time.time()) * 1000:.0f}",
                            flush=True,
                        )
                        if status == "positive":
                            positives.append({
                                "label": label,
                                "out_jsonl": item["out_jsonl"],
                                "candidate_index": candidate_index,
                                "net": net,
                            })
                    for item in sorted(positives, key=lambda x: float(x["net"]), reverse=True):
                        handle_positive(
                            label=str(item["label"]),
                            out_jsonl=str(item["out_jsonl"]),
                            candidate_index=int(item["candidate_index"]),
                            net=float(item["net"]),
                        )
                    if timed_out:
                        break
            if submitted_or_replayed:
                continue
            continue

        selected_size_grid = rotated_csv_values(size_grid, observed_block * max(size_rotate_count, 1), size_rotate_count)
        replay_summary = f"diagnostics/multileg_hot_block_replay_{stamp}_summary.json"
        submit_summary = f"diagnostics/multileg_hot_block_submit_{stamp}_summary.json"

        print(
            f"[MULTILEG HOT BLOCK] start stamp={stamp} target={target_block} "
            f"size_grid={selected_size_grid} specs={','.join(s['label'] for s in scan_specs)} "
            f"ms_until_target={(target_ts - time.time()) * 1000:.0f}",
            flush=True,
        )
        best: dict[str, Any] | None = None
        detector_failed = False
        for spec in scan_specs:
            label = spec["label"]
            spec_size_grid = rotated_csv_values(
                spec["size_grid"],
                observed_block * max(size_rotate_count, 1),
                size_rotate_count,
            )
            out_csv = f"diagnostics/multileg_hot_block_{stamp}_{label}.csv"
            out_jsonl = f"diagnostics/multileg_hot_block_{stamp}_{label}.jsonl"
            out_summary = f"diagnostics/multileg_hot_block_{stamp}_{label}_summary.json"
            detector_cmd = [
                python, "-m", "optimizer.multileg_morpho_native_detector",
                "--live",
                "--enable-native", "--enable-psm", "--enable-univ3", "--enable-aggregator",
                "--families", spec["families"],
                "--route-policy", "hot",
                "--hot-shapes", spec["hot_shapes"],
                "--max-aggregator-legs", max_agg_legs,
                "--max-quote-calls", max_quote_calls,
                "--family-a-input-tokens", "USDT",
                "--size-grid", spec_size_grid,
                "--quote-max-age-ms", quote_max_age_ms,
                "--anchored-margin-usdc", anchored_margin_usdc,
                "--min-net-usdc", min_net_usdc,
                "--taker", taker,
                "--agg-providers", agg_providers,
                "--out-csv", out_csv,
                "--out-jsonl", out_jsonl,
                "--out-summary-json", out_summary,
                "--quiet",
            ]
            detector_timeout_s = max(0.2, stop_at - time.time())
            detector_rc = run_command(detector_cmd, env, timeout_s=detector_timeout_s)
            if detector_rc == 124:
                print(
                    f"[MULTILEG HOT BLOCK] detector_timeout label={label} target={target_block} "
                    f"timeout_s={detector_timeout_s:.3f}",
                    flush=True,
                )
                detector_failed = True
                break
            if detector_rc != 0:
                print(
                    f"[MULTILEG HOT BLOCK] detector_failed label={label} rc={detector_rc} target={target_block}",
                    flush=True,
                )
                detector_failed = True
                break
            spec_status, spec_candidate_index, spec_net, spec_shape = best_decision(load_summary(Path(out_summary)))
            print(
                f"[MULTILEG HOT BLOCK] scan_done label={label} target={target_block} "
                f"status={spec_status} best_shape={spec_shape} best_net={spec_net:.6f}",
                flush=True,
            )
            if spec_status == "positive" and (best is None or spec_net > float(best["net"])):
                best = {
                    "label": label,
                    "candidate_index": spec_candidate_index,
                    "net": spec_net,
                    "shape": spec_shape,
                    "out_jsonl": out_jsonl,
                }
        if detector_failed:
            continue

        if best is None:
            status, candidate_index, net, shape, selected_jsonl, selected_label = "none", -1, 0.0, "", "", ""
        else:
            status = "positive"
            candidate_index = int(best["candidate_index"])
            net = float(best["net"])
            shape = str(best["shape"])
            selected_jsonl = str(best["out_jsonl"])
            selected_label = str(best["label"])
        ms_until_target = (target_ts - time.time()) * 1000.0
        print(
            f"[MULTILEG HOT BLOCK] done stamp={stamp} target={target_block} "
            f"status={status} best_label={selected_label} best_shape={shape} best_net={net:.6f} "
            f"ms_until_target={ms_until_target:.0f}",
            flush=True,
        )

        if status != "positive":
            continue
        if time.time() >= stop_at:
            print(
                f"[MULTILEG HOT BLOCK] positive_but_too_late target={target_block} "
                f"candidate_index={candidate_index} net={net:.6f}",
                flush=True,
            )
            continue

        if live_submit:
            print(
                f"[MULTILEG HOT BLOCK] positive_trigger target={target_block} "
                f"candidate_index={candidate_index} net={net:.6f}; private_submit_start",
                flush=True,
            )
            submit_cmd = [
                python, "scripts/multileg_private_submit_once.py",
                "--candidate-jsonl", selected_jsonl,
                "--candidate-index", str(candidate_index),
                "--target-block", str(target_block),
                "--priority-fee-gwei", priority_fee_gwei,
                "--gas-limit", tx_gas_limit,
                "--summary-json", submit_summary,
                "--live-submit",
            ]
            if skip_bundle_sim:
                submit_cmd.append("--skip-bundle-sim")
            submit_rc = run_command(submit_cmd, env, timeout_s=submit_timeout_s)
            if submit_rc == 124:
                print(
                    f"[MULTILEG HOT BLOCK] private_submit_timeout target={target_block} "
                    f"timeout_s={submit_timeout_s:.3f}",
                    flush=True,
                )
                continue
            print(
                f"[MULTILEG HOT BLOCK] private_submit_done target={target_block} "
                f"rc={submit_rc} summary={submit_summary}",
                flush=True,
            )
            continue

        print(
            f"[MULTILEG HOT BLOCK] positive_trigger target={target_block} "
            f"candidate_index={candidate_index} net={net:.6f}; fork_replay_start",
            flush=True,
        )
        replay_cmd = [
            python, "-m", "executor.multileg_morpho_native_fork_replay",
            "--candidate-jsonl", selected_jsonl,
            "--candidate-index", str(candidate_index),
            "--agg-providers", agg_providers,
            "--prefund-usdt", prefund_usdt,
            "--summary-json", replay_summary,
        ]
        replay_timeout_s = max(0.2, stop_at - time.time())
        replay_rc = run_command(replay_cmd, env, timeout_s=replay_timeout_s)
        if replay_rc == 124:
            print(
                f"[MULTILEG HOT BLOCK] fork_replay_timeout target={target_block} "
                f"timeout_s={replay_timeout_s:.3f}",
                flush=True,
            )
            continue
        print(
            f"[MULTILEG HOT BLOCK] fork_replay_done target={target_block} "
            f"rc={replay_rc} summary={replay_summary}",
            flush=True,
        )

    if native_first_sizer is not None and native_first_loop is not None:
        try:
            native_first_loop.run_until_complete(native_first_sizer.close())
        finally:
            native_first_loop.close()
    print("[MULTILEG HOT BLOCK] loop stopped", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

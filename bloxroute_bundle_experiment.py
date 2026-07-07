#!/usr/bin/env python3
"""
Manual bloXroute bundle experiment.

This script is separate from callback_monitor.py and will not affect the
running live bot. It accepts already-signed raw transactions, then calls
bloXroute's Cloud-API simulate or submit bundle endpoint.

Examples:
  BLOXROUTE_AUTH_HEADER='...' /Users/wangjiashu/quant_env/bin/python \
    bloxroute_bundle_experiment.py --mode simulate --target-block latest+1 \
    --raw-tx 0xabc...

  BLOXROUTE_AUTH_HEADER='...' /Users/wangjiashu/quant_env/bin/python \
    bloxroute_bundle_experiment.py --mode submit --target-block 25210000 \
    --builders flashbots,beaverbuild --raw-tx 0xabc...
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any

from dotenv import load_dotenv
from web3 import Web3

from executor.bloxroute_client import (
    BloxrouteBundleClient,
    BloxrouteConfig,
    make_mev_builders,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Simulate or submit a signed bundle through bloXroute."
    )
    parser.add_argument(
        "--mode",
        choices=("simulate", "submit", "payload"),
        default="simulate",
        help="payload only prints what would be sent; no network call.",
    )
    parser.add_argument(
        "--raw-tx",
        action="append",
        required=True,
        help="Signed raw transaction hex. Repeat for multi-tx bundle.",
    )
    parser.add_argument(
        "--target-block",
        required=True,
        help="Future block number, hex block, or latest+N using ETH_RPC_HTTP.",
    )
    parser.add_argument("--state-block", default="latest")
    parser.add_argument("--timestamp", type=int)
    parser.add_argument("--min-timestamp", type=int)
    parser.add_argument("--max-timestamp", type=int)
    parser.add_argument(
        "--builders",
        default="",
        help="Comma-separated mev_builders, e.g. all or flashbots,beaverbuild.",
    )
    parser.add_argument(
        "--api-url",
        default=os.environ.get("BLOXROUTE_API_URL", "https://api.blxrbdn.com"),
    )
    parser.add_argument(
        "--auth-header",
        default=os.environ.get(
            "BLOXROUTE_AUTH_HEADER",
            os.environ.get("BLOXROUTE_AUTHORIZATION", ""),
        ),
        help="bloXroute Authorization header value. Prefer env var.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=float(os.environ.get("BLOXROUTE_TIMEOUT_SECONDS", "2.5")),
    )
    parser.add_argument(
        "--network",
        default=os.environ.get("BLOXROUTE_BLOCKCHAIN_NETWORK", "Mainnet"),
    )
    return parser.parse_args()


def resolve_target_block(value: str) -> int:
    if value.startswith("latest+"):
        offset = int(value.split("+", 1)[1])
        rpc = os.environ.get("ETH_RPC_HTTP")
        if not rpc:
            raise ValueError("ETH_RPC_HTTP is required for latest+N target blocks")
        w3 = Web3(Web3.HTTPProvider(rpc))
        return int(w3.eth.block_number) + offset
    if value.startswith("0x"):
        return int(value, 16)
    return int(value)


def build_payload_preview(args: argparse.Namespace, target_block: int) -> dict[str, Any]:
    transactions = [tx[2:] if tx.startswith("0x") else tx for tx in args.raw_tx]
    method = "blxr_simulate_bundle" if args.mode == "simulate" else "blxr_submit_bundle"
    params: dict[str, Any] = {
        "transaction": transactions,
        "block_number": hex(target_block),
        "blockchain_network": args.network,
    }
    if args.mode == "simulate":
        params["state_block_number"] = args.state_block
        if args.timestamp is not None:
            params["timestamp"] = args.timestamp
    else:
        builders = make_mev_builders(args.builders)
        if builders:
            params["mev_builders"] = builders
        if args.min_timestamp is not None:
            params["min_timestamp"] = args.min_timestamp
        if args.max_timestamp is not None:
            params["max_timestamp"] = args.max_timestamp
    return {
        "url": args.api_url,
        "method": method,
        "params": params,
    }


def main() -> None:
    load_dotenv()
    args = parse_args()
    target_block = resolve_target_block(args.target_block)

    if args.mode == "payload":
        preview_args = argparse.Namespace(**vars(args))
        preview_args.mode = "submit" if args.builders else "simulate"
        print(json.dumps(build_payload_preview(preview_args, target_block), indent=2))
        return

    client = BloxrouteBundleClient(
        BloxrouteConfig(
            api_url=args.api_url,
            authorization=args.auth_header,
            timeout_seconds=args.timeout,
            blockchain_network=args.network,
        )
    )

    if args.mode == "simulate":
        result = client.simulate_bundle(
            raw_txs=args.raw_tx,
            target_block=target_block,
            state_block_number=args.state_block,
            timestamp=args.timestamp,
        )
    else:
        result = client.submit_bundle(
            raw_txs=args.raw_tx,
            target_block=target_block,
            mev_builders=make_mev_builders(args.builders),
            min_timestamp=args.min_timestamp,
            max_timestamp=args.max_timestamp,
        )

    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

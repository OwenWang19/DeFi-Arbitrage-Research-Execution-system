#!/usr/bin/env bash
set -euo pipefail

# Local fork smoke test helper. This never broadcasts to mainnet.
#
# Usage:
#   scripts/callback_fork_smoke.sh
#
# It starts an anvil mainnet fork, deploys NativeUniCallbackArb to the fork, then
# runs one callback dry-run against that fork using the deployed fork address.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-/Users/wangjiashu/quant_env/bin/python}"
ANVIL_PORT="${ANVIL_PORT:-8545}"
ANVIL_URL="http://127.0.0.1:${ANVIL_PORT}"
LOG_DIR="${ROOT}/archive"
ANVIL_LOG="${LOG_DIR}/callback_fork_anvil.log"
DEPLOY_LOG="${LOG_DIR}/callback_fork_deploy.log"

cd "$ROOT"
mkdir -p "$LOG_DIR"

if [[ -z "${ETH_RPC_HTTP:-}" ]]; then
  if [[ -f .env ]]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
  fi
fi

if [[ -z "${ETH_RPC_HTTP:-}" ]]; then
  echo "ETH_RPC_HTTP is not set. Fill .env first." >&2
  exit 2
fi

echo "Starting anvil fork on ${ANVIL_URL} ..."
anvil --fork-url "$ETH_RPC_HTTP" --port "$ANVIL_PORT" > "$ANVIL_LOG" 2>&1 &
ANVIL_PID=$!
trap 'kill "$ANVIL_PID" >/dev/null 2>&1 || true' EXIT

for _ in {1..30}; do
  if cast block-number --rpc-url "$ANVIL_URL" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

WALLET="$(cast wallet address --private-key "$PRIVATE_KEY")"
echo "Funding fork wallet ${WALLET} ..."
cast rpc anvil_setBalance "$WALLET" 0x56BC75E2D63100000 --rpc-url "$ANVIL_URL" >/dev/null

echo "Deploying NativeUniCallbackArb to local fork ..."
forge script contracts/script/DeployNativeUniCallback.s.sol \
  --rpc-url "$ANVIL_URL" \
  --private-key "$PRIVATE_KEY" \
  --broadcast > "$DEPLOY_LOG" 2>&1

ADDR="$(grep 'NativeUniCallbackArb deployed at:' "$DEPLOY_LOG" | grep -Eo '0x[a-fA-F0-9]{40}' | tail -1)"
if [[ -z "$ADDR" ]]; then
  echo "Could not parse deployed address. See $DEPLOY_LOG" >&2
  exit 3
fi

echo "Callback fork contract: $ADDR"
echo "Running callback dry-run against fork ..."
ETH_RPC_HTTP="$ANVIL_URL" "$PY" callback_dry_run.py --contract "$ADDR" --simulate eth-call

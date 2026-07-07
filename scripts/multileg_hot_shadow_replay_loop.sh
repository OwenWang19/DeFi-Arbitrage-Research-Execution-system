#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="${MULTILEG_PYTHON:-/Users/wangjiashu/quant_env/bin/python}"
exec caffeinate -dimsu "$PYTHON" scripts/multileg_block_timed_hot_loop.py

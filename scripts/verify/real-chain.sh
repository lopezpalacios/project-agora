#!/usr/bin/env bash
# Operator helper: verify the real local Paladin/EAS stack. Requires the chain
# bridge and a running devnet. Does not start or destroy infrastructure.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
if [ ! -x "$ROOT/.venv/bin/python" ]; then echo "create .venv first: python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'" >&2; exit 1; fi
curl -fsS http://127.0.0.1:31900/health >/dev/null
"$ROOT/.venv/bin/python" scripts/verify/real-chain-smoke.py
"$ROOT/.venv/bin/python" scripts/verify/real-adapters-smoke.py

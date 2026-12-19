#!/usr/bin/env bash
# Destroy ONLY the local kind cluster named "agora". This script never calls a cloud
# provider and refuses to run if the current cluster context is not kind-agora.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export PATH="$ROOT/.tools/bin:$PATH"
current="$(kubectl config current-context 2>/dev/null || true)"
if [[ "$current" != "kind-agora" ]]; then
  echo "Refusing to delete: current kubectl context is '$current', expected 'kind-agora'." >&2
  exit 1
fi
kind delete cluster --name agora

#!/usr/bin/env bash
# Destroy ONLY the local Paladin release on the OrbStack Kubernetes cluster.
# It deliberately does NOT touch cloud resources, Headscale, or the shared cluster itself.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT" || exit 1
export PATH="$ROOT/.tools/bin:$PATH"
if [ "$(kubectl config current-context 2>/dev/null || true)" != "orbstack" ]; then
  echo "Refusing to continue: current kubectl context must be 'orbstack'." >&2
  exit 2
fi
helm uninstall paladin -n paladin >/dev/null 2>&1 || true
kubectl delete namespace paladin --timeout=120s >/dev/null 2>&1 || true
echo "Removed the local paladin release and namespace from the orbstack context."

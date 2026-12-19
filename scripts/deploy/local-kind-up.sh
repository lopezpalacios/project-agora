#!/usr/bin/env bash
# Bring up the pinned local Project Agora lab. This targets only the local kind
# cluster named "agora" and never touches cloud infrastructure.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
export PATH="$ROOT/.tools/bin:$ROOT/.tools/nix-darwin/node-v24.24.0-darwin-arm64/bin:$PATH"

if ! command -v kind >/dev/null || ! command -v helm >/dev/null || ! command -v kubectl >/dev/null; then
  echo "Missing kind, helm, kubectl. Run scripts/deploy/install-local-tools.sh first." >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Docker daemon is not reachable (start OrbStack or Docker Desktop first)." >&2
  exit 1
fi

clusters="$(kind get clusters 2>/dev/null || true)"
if ! grep -qx agora <<<"$clusters"; then
  kind create cluster --name agora --config network/besu/kind-config.yaml
fi
kubectl wait --for=condition=Ready nodes --all --timeout=180s

helm repo add paladin https://LFDT-Paladin.github.io/paladin --force-update >/dev/null
helm repo add jetstack https://charts.jetstack.io --force-update >/dev/null
helm repo update >/dev/null
helm upgrade --install paladin-crds paladin/paladin-operator-crd --version 1.0.0 >/dev/null
helm upgrade --install cert-manager --namespace cert-manager --version v1.16.1 jetstack/cert-manager \
  --create-namespace --set crds.enabled=true >/dev/null
helm upgrade --install paladin paladin/paladin-operator -n paladin --create-namespace \
  --version 1.0.0 -f network/paladin/values-local.yaml >/dev/null

echo "kind cluster 'agora' and Paladin devnet requested."
echo "Watch: kubectl -n paladin get pods -w"

#!/usr/bin/env bash
# Start the pinned local Paladin devnet on OrbStack Kubernetes.
# Local-only: this script never provisions or destroys cloud infrastructure.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT" || exit 1
export PATH="$ROOT/.tools/bin:$ROOT/.tools/nix-darwin/node-v24.24.0-darwin-arm64/bin:$PATH"

if [ "$(kubectl config current-context 2>/dev/null || true)" != "orbstack" ]; then
  echo "Refusing to continue: current kubectl context must be 'orbstack'." >&2
  echo "Start OrbStack Kubernetes with 'orbctl start k8s' and run 'kubectl config use-context orbstack'." >&2
  exit 2
fi
command -v helm >/dev/null || { echo "helm not found on PATH" >&2; exit 1; }
command -v docker >/dev/null || { echo "docker not found on PATH" >&2; exit 1; }

for image in \
  ghcr.io/lfdt-paladin/paladin:v1.0.0 \
  docker.io/lfdecentralizedtrust/paladin-operator:v1.0.0 \
  hyperledger/besu:25.8.0 \
  postgres:17.6; do
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    echo "Pulling $image into the host image cache for OrbStack Kubernetes..."
    docker pull "$image" >/dev/null
  fi
done

helm repo add paladin https://LFDT-Paladin.github.io/paladin --force-update >/dev/null
helm repo add jetstack https://charts.jetstack.io --force-update >/dev/null
helm repo update >/dev/null
helm upgrade --install paladin-crds paladin/paladin-operator-crd --version 1.0.0 >/dev/null
helm upgrade --install cert-manager --namespace cert-manager --version v1.16.1 jetstack/cert-manager \
  --create-namespace --set crds.enabled=true >/dev/null
helm upgrade --install paladin paladin/paladin-operator -n paladin --create-namespace \
  --version 1.0.0 -f network/paladin/values-local.yaml >/dev/null

wait_for_chain() {
  local tries=0
  while [ "$tries" -lt 120 ]; do
    local ready regs pending
    ready=$(kubectl -n paladin get pods --no-headers 2>/dev/null | awk '$1 ~ /^paladin-node/ && $2=="2/2" {c++} END {print c+0}')
    regs=$(kubectl -n paladin get reg --no-headers 2>/dev/null | awk '$2!="" {c++} END {print c+0}')
    pending=$(kubectl -n paladin get scd --no-headers 2>/dev/null | awk '$2!="Success" {c++} END {print c+0}')
    if [ "$ready" = "3" ] && [ "$regs" -ge 3 ] && [ "$pending" = "0" ]; then
      echo "Paladin devnet ready: 3 nodes, $regs registrations, all system contracts deployed."
      return 0
    fi
    tries=$((tries + 1))
    printf 'waiting for devnet [%d/120] ready=%s registrations=%s scd_pending=%s\n' "$tries" "$ready" "$regs" "$pending"
    sleep 5
  done
  echo "Timed out waiting for the Paladin devnet. Inspect: kubectl -n paladin get pods" >&2
  return 1
}

wait_for_chain

# The upstream operator hard-codes a 1s liveness timeout for the JVM containers.
# On the 8GB local VM this causes boot loops under load. Once the system contracts
# are deployed we pause the operator and apply tolerant probes. This is a local
# lab workaround, not a production practice.
kubectl -n paladin scale deployment paladin-operator --replicas=0 >/dev/null
for name in $(kubectl -n paladin get sts -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}'); do
  if [[ "$name" == paladin-node* ]]; then
    kubectl -n paladin patch sts "$name" --type=json -p '[
      {"op":"replace","path":"/spec/template/spec/containers/0/livenessProbe/timeoutSeconds","value":10},
      {"op":"replace","path":"/spec/template/spec/containers/0/livenessProbe/periodSeconds","value":10},
      {"op":"replace","path":"/spec/template/spec/containers/0/livenessProbe/failureThreshold","value":30},
      {"op":"replace","path":"/spec/template/spec/containers/0/livenessProbe/initialDelaySeconds","value":30},
      {"op":"replace","path":"/spec/template/spec/containers/1/livenessProbe/timeoutSeconds","value":10},
      {"op":"replace","path":"/spec/template/spec/containers/1/livenessProbe/periodSeconds","value":10},
      {"op":"replace","path":"/spec/template/spec/containers/1/livenessProbe/failureThreshold","value":30},
      {"op":"replace","path":"/spec/template/spec/containers/1/livenessProbe/initialDelaySeconds","value":30}
    ]' >/dev/null
  elif [[ "$name" == besu-node* ]]; then
    kubectl -n paladin patch sts "$name" --type=json -p '[
      {"op":"replace","path":"/spec/template/spec/containers/0/livenessProbe/timeoutSeconds","value":10},
      {"op":"replace","path":"/spec/template/spec/containers/0/livenessProbe/periodSeconds","value":10},
      {"op":"replace","path":"/spec/template/spec/containers/0/livenessProbe/failureThreshold","value":30},
      {"op":"replace","path":"/spec/template/spec/containers/0/livenessProbe/initialDelaySeconds","value":30}
    ]' >/dev/null
  fi
done
echo "Local operator paused and JVM liveness probes relaxed. StatefulSets are rolling."
wait_for_chain
echo "Local devnet is up on ports 31545-31750. The operator is scaled to 0; see docs/NETWORK_TOPOLOGY.md."

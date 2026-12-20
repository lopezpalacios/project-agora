#!/usr/bin/env bash
# Optional local Blockscout explorer for the Project Agora Besu devnet.
#
#   scripts/deploy/local-blockscout.sh up
#   scripts/deploy/local-blockscout.sh status
#   scripts/deploy/local-blockscout.sh logs
#   scripts/deploy/local-blockscout.sh down
#   BLOCKSCOUT_CONFIRM_RESET=1 scripts/deploy/local-blockscout.sh reset
#   scripts/deploy/local-blockscout.sh validate
#
# Current Blockscout releases are built from pinned source tags; this script
# caches the checkouts and generated secrets outside the repository.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$script_dir/../.." && pwd)"
compose_file="$root/infrastructure/blockscout/docker-compose.yml"

case "$(uname -s)" in
  Darwin) default_cache="$HOME/Library/Caches/project-agora-blockscout" ;;
  *) default_cache="${XDG_CACHE_HOME:-$HOME/.cache}/project-agora-blockscout" ;;
esac
cache="${BLOCKSCOUT_CACHE_DIR:-$default_cache}"
src="$cache/src"
secrets="$cache/secrets.env"

log() { printf '%s\n' "$*" >&2; }

if ! command -v docker >/dev/null 2>&1; then
  log "docker is required"
  exit 2
fi
if ! docker compose version >/dev/null 2>&1; then
  log "docker compose v2 is required"
  exit 2
fi

mkdir -p "$src"
if [ ! -s "$secrets" ]; then
  (umask 077; {
    printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 16)"
    printf 'SECRET_KEY_BASE=%s\n' "$(openssl rand -hex 48)"
  } > "$secrets")
fi

clone_pinned() {
  local name="$1" url="$2" ref="$3" sha="$4" dir head
  dir="$src/$name"
  if [ ! -d "$dir/.git" ]; then
    log "Cloning $url at $ref..."
    git clone --depth 1 --branch "$ref" "$url" "$dir"
  fi
  head="$(git -C "$dir" rev-parse HEAD)"
  if [ "$head" != "$sha" ]; then
    log "ERROR: $name is at $head, expected $sha. Remove $dir and retry."
    exit 1
  fi
}

export BLOCKSCOUT_BACKEND_SRC="$src/blockscout"
export BLOCKSCOUT_FRONTEND_SRC="$src/frontend"
compose=(docker compose --project-name agora-blockscout --env-file "$secrets" -f "$compose_file")

preflight_chain() {
  local rpc="${AGORA_BLOCKSCOUT_RPC:-http://127.0.0.1:31545}"
  local response
  response="$(curl -fsS --max-time 4 -H 'content-type: application/json' \
    -d '{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}' "$rpc" 2>/dev/null || true)"
  if ! grep -q '"result"' <<< "$response"; then
    log "The local Besu RPC at $rpc is not answering eth_chainId."
    log "Start the local lab first, for example: scripts/deploy/local-orbstack-up.sh"
    exit 1
  fi
}

case "${1:-up}" in
  up)
    preflight_chain
    clone_pinned blockscout https://github.com/blockscout/blockscout.git \
      v12.2.0 3326adfa878e0b929e85bea4e052c4ab1084cd46
    clone_pinned frontend https://github.com/blockscout/frontend.git \
      v2.14.0 f906dfa9f701761b4f38e5b54d3391612e2e41a9
    log "Building Blockscout backend (v12.2.0) from source..."
    "${compose[@]}" build backend
    log "Building Blockscout frontend (v2.14.0) from source..."
    "${compose[@]}" build frontend
    log "Starting Blockscout on http://127.0.0.1:4000 ..."
    "${compose[@]}" up -d --wait
    log "Blockscout is starting. Check status with: $0 status"
    ;;
  down)
    "${compose[@]}" down
    ;;
  logs)
    "${compose[@]}" logs -f backend frontend proxy
    ;;
  status)
    "${compose[@]}" ps
    ;;
  reset)
    if [ "${BLOCKSCOUT_CONFIRM_RESET:-}" != "1" ]; then
      log "Refusing to delete the local Blockscout database volume."
      log "Set BLOCKSCOUT_CONFIRM_RESET=1 to reset and reindex from block 1."
      exit 2
    fi
    "${compose[@]}" down -v
    ;;
  validate)
    "${compose[@]}" config --quiet
    log "Blockscout Compose configuration is valid."
    ;;
  *)
    log "usage: $0 [up|down|logs|status|reset|validate]"
    exit 2
    ;;
esac

#!/usr/bin/env bash
# Verify the local development toolchain and imported configuration.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT" || exit 1
# Prefer the pinned local toolchain if present (ignored by Git), except inside
# a Nix shell where the Nix-provided environment must remain authoritative.
AGORA_LOCAL_TOOLS_PATH=""
NODE_DIR_LOCAL=""
if [ -z "${IN_NIX_SHELL:-}" ]; then
  [ -d "$ROOT/.tools/bin" ] && AGORA_LOCAL_TOOLS_PATH="$ROOT/.tools/bin"
  NODE_DIR_LOCAL="$(find "$ROOT/.tools/nix-darwin" -maxdepth 3 -type d -name bin 2>/dev/null | head -1 || true)"
  [ -n "$NODE_DIR_LOCAL" ] && AGORA_LOCAL_TOOLS_PATH="$NODE_DIR_LOCAL:$AGORA_LOCAL_TOOLS_PATH"
  [ -d "$ROOT/.venv/bin" ] && AGORA_LOCAL_TOOLS_PATH="$ROOT/.venv/bin:$AGORA_LOCAL_TOOLS_PATH"
  [ -n "$AGORA_LOCAL_TOOLS_PATH" ] && export PATH="$AGORA_LOCAL_TOOLS_PATH:$PATH"
fi
export PYTHONPATH="$ROOT:${PYTHONPATH:-}"
if [ -n "${IN_NIX_SHELL:-}" ]; then
  PY="${PYTHON:-python3}"
  PYTEST="$(command -v pytest || true)"
  RUFF="$(command -v ruff || true)"
  NODE="$(command -v node || true)"
  NPM="$(command -v npm || true)"
else
  if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY="${PYTHON:-python3}"; fi
  PYTEST="$ROOT/.venv/bin/pytest"; [ -x "$PYTEST" ] || PYTEST="$(command -v pytest || true)"
  RUFF="$ROOT/.venv/bin/ruff"; [ -x "$RUFF" ] || RUFF="$(command -v ruff || true)"
  NODE="$NODE_DIR_LOCAL/node"; [ -x "$NODE" ] || NODE="$(command -v node || true)"
  NPM="$NODE_DIR_LOCAL/npm"; [ -x "$NPM" ] || NPM="$(command -v npm || true)"
fi
if [ -n "${NODE:-}" ]; then
  NODE_BIN_DIR="$(dirname "$NODE")"
  export PATH="$NODE_BIN_DIR:$PATH"
fi
missing=0
check_required() {
  local label="$1" path="$2" version_cmd="$3"
  if [ -n "$path" ] && [ -x "$path" ]; then
    printf 'VERIFIED  %-12s %s\n' "$label" "$($version_cmd 2>&1 | head -1)"
  elif [ -n "$path" ] && command -v "$path" >/dev/null 2>&1; then
    printf 'VERIFIED  %-12s %s\n' "$label" "$($version_cmd 2>&1 | head -1)"
  else
    printf 'MISSING   %s\n' "$label"; missing=1
  fi
}
check_required python3 "$PY" "$PY --version"
check_required pytest "$PYTEST" "$PYTEST --version"
check_required ruff "$RUFF" "$RUFF --version"
check_required node "$NODE" "$NODE --version"
check_required npm "$NPM" "$NPM --version"
check_required git "$(command -v git || true)" "git --version"
for tool in gh nix kind kubectl helm terraform ansible shellcheck docker; do
  path="$(command -v "$tool" 2>/dev/null || true)"
  if [ -n "$path" ]; then
    case "$tool" in
      kubectl) version="$(kubectl version --client 2>&1 | head -1)";;
      helm) version="$(helm version --short 2>&1 | head -1)";;
      *) version="$($tool --version 2>&1 | head -1)";;
    esac
    printf 'VERIFIED  %-12s %s\n' "$tool" "$version"
  else
    printf 'OPTIONAL  %-12s not installed\n' "$tool"
  fi
done
"$PY" - <<'PY'
from pathlib import Path
from agora.config import load_config
cfg = load_config()
issuers = {i.id for i in cfg.legal_issuers}
assert {"LE-EUR-BC", "LE-USD-BC", "LE-CHF-BC"} <= issuers
xsd = sorted(Path("schemas/iso20022").glob("*.xsd"))
assert len(xsd) == 8, f"expected 8 official XSDs, found {len(xsd)}"
print(f"VERIFIED  config/local.json participants={len(cfg.participants)} issuers={len(issuers)} accounts={len(cfg.accounts)}")
print(f"VERIFIED  ISO 20022 official XSD files={len(xsd)}")
PY
[ "$missing" = "0" ] || exit 1
echo "Environment verification passed. Docker daemon and cloud credentials are not required for unit tests."

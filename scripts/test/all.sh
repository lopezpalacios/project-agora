#!/usr/bin/env bash
# Run the complete Python test suite and write machine-readable results.
# Node bridge build is checked separately by CI because its dependencies are not
# available inside the pure Nix test sandbox.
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
elif [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
else
  PY="${PYTHON:-python3}"
fi
mkdir -p evidence/runtime/test-results
JUNIT="evidence/runtime/test-results/pytest.xml"
"$PY" -m pytest -q -ra --junitxml="$JUNIT" "$@"
STATUS=$?
"$PY" - "$JUNIT" "$STATUS" <<'PY'
import json
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

junit, status = sys.argv[1], int(sys.argv[2])
summary = {"completed_at": datetime.now(UTC).isoformat(), "exit_code": status, "junit": junit}
try:
    root = ET.parse(junit).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    summary.update({
        "tests": sum(int(s.attrib.get("tests", 0)) for s in suites),
        "failures": sum(int(s.attrib.get("failures", 0)) for s in suites),
        "errors": sum(int(s.attrib.get("errors", 0)) for s in suites),
        "skipped": sum(int(s.attrib.get("skipped", 0)) for s in suites),
    })
except Exception as exc:
    summary["parse_error"] = str(exc)
Path("evidence/test-results.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
print(json.dumps(summary, sort_keys=True))
PY
if [ -d integrations/chain-bridge/node_modules ]; then
  if [ -n "${IN_NIX_SHELL:-}" ] || command -v npm >/dev/null 2>&1; then
    (cd integrations/chain-bridge && npm run build) || exit $?
  else
    echo "NOT RUN: chain-bridge build (npm not on PATH)."
  fi
else
  echo "NOT RUN: chain-bridge build (node_modules not installed; CI node-build job runs it)."
fi
exit $STATUS

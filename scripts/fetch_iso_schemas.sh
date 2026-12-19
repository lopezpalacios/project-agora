#!/usr/bin/env bash
# Fetch the eight pinned official ISO 20022 XSDs and verify them against the
# byte sizes/SHA-256 digests recorded in schemas/iso20022/PROVENANCE.md.
#
# Usage: scripts/fetch_iso_schemas.sh [destination-directory]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${1:-$ROOT/schemas/iso20022}"
BASE_URL="https://www.iso20022.org/sites/default/files/documents/messages"

sha256_file() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  elif command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    echo "ERROR: neither shasum nor sha256sum is available" >&2
    return 1
  fi
}

fetch() {
  local family="$1"
  local name="$2"
  local expected_sha256="$3"
  local url="$BASE_URL/$family/schemas/$name.xsd"
  local destination="$DEST/$name.xsd"
  local temporary
  local http_code
  local actual_sha256

  temporary="$(mktemp "${TMPDIR:-/tmp}/iso20022.XXXXXX")"
  if ! http_code="$(curl -sS -L --max-time 120 -o "$temporary" -w '%{http_code}' "$url")"; then
    echo "ERROR $name: download failed from $url" >&2
    rm -f "$temporary"
    return 1
  fi
  if [[ "$http_code" != "200" ]]; then
    echo "ERROR $name: HTTP $http_code from $url" >&2
    rm -f "$temporary"
    return 1
  fi

  actual_sha256="$(sha256_file "$temporary")"
  if [[ "$actual_sha256" != "$expected_sha256" ]]; then
    echo "ERROR $name: SHA-256 mismatch; expected $expected_sha256, got $actual_sha256." >&2
    echo "       Existing $destination (if any) was left unchanged." >&2
    rm -f "$temporary"
    return 1
  fi

  mv "$temporary" "$destination"
  echo "OK $name HTTP=200 bytes=$(wc -c < "$destination" | tr -d ' ') sha256=$actual_sha256"
}

mkdir -p "$DEST"

fetch pain pain.001.001.09 de038b373e47b0077b1832ddd81f4b2f1eb25d35721f62da1e38b7f5a09fda24
fetch pain pain.002.001.10 2f9f8d0e9891fa9f31ccf0576397afe501614384d688ae6e43ba694b3d24b0cf
fetch pacs pacs.008.001.08 cf048155f70cacd03f1f1dfadf66cba8752be93c249c267351782fd6adb023f7
fetch pacs pacs.009.001.08 2f695939eb9be156bf2f14a26fbeb0f3bead73037fb03fd219ad14ceb19905ec
fetch pacs pacs.002.001.10 d14da6304db5178b1afc7d8ed6cc6073e6e1a143fc79d9ba66d3246d4a654e90
fetch pacs pacs.004.001.09 e2b13023bed19429bd8347ed9e13d31e6dec33fa4a8ef07dd03138d5442826b9
fetch pacs pacs.028.001.03 b683ae636887af4ff9d71e05b95e9a27aa54b96b4cb6d1858adc2e8d23b17499
fetch camt camt.053.001.08 338e9cb0c9989b5181802a7b773eece070d6815fc9d6483ac0579117bc24ccba

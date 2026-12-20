#!/usr/bin/env python3
"""Verify local ISO 20022 XSDs against the pinned provenance table."""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "schemas" / "iso20022"
PROVENANCE = SCHEMA_DIR / "PROVENANCE.md"


def main() -> int:
    text = PROVENANCE.read_text()
    rows = re.findall(r"\|\s*`([^`]+\.xsd)`\s*\|.*\|\s*`([0-9a-f]{64})`\s*\|", text)
    if len(rows) != 8:
        print(f"expected 8 XSD provenance rows, found {len(rows)}", file=sys.stderr)
        return 1
    failures = 0
    for filename, expected in rows:
        path = SCHEMA_DIR / filename
        if not path.exists():
            print(f"MISSING {filename}")
            failures += 1
            continue
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        status = "OK" if actual == expected else "MISMATCH"
        print(f"{status} {filename} {actual}")
        if actual != expected:
            failures += 1
    if failures:
        print(f"{failures} schema provenance failure(s)", file=sys.stderr)
        return 1
    print("All 8 official ISO 20022 XSDs match the pinned SHA-256 provenance.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

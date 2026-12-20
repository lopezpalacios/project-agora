#!/usr/bin/env python3
"""Syntax-check the JavaScript embedded in the explorer and platform pages.

This is a lightweight companion to the browser smoke run. It does not execute
the pages; it ensures the inline scripts remain valid JavaScript.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agora.explorer_ui import render_explorer_page  # noqa: E402
from agora.platform_ui import render_platform_page  # noqa: E402


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("node is required to check the embedded JavaScript", file=sys.stderr)
        return 2
    pages = {
        "explorer": render_explorer_page(),
        "platform": render_platform_page(),
    }
    for name, html in pages.items():
        scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
        if not scripts:
            print(f"{name}: no embedded script found", file=sys.stderr)
            return 1
        for index, script in enumerate(scripts):
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as handle:
                handle.write(script)
                path = handle.name
            try:
                result = subprocess.run([node, "--check", path], capture_output=True, text=True)
                if result.returncode:
                    print(f"{name} script {index + 1} failed syntax check", file=sys.stderr)
                    print(result.stderr, file=sys.stderr)
                    return result.returncode
            finally:
                Path(path).unlink(missing_ok=True)
        print(f"{name}: {len(scripts)} embedded script(s) passed node --check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

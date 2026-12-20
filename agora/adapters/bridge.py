"""HTTP client for the local chain bridge (Paladin/Noto/Pente/EAS adapter)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from agora.errors import AgoraError


class BridgeError(AgoraError):
    code = "CHAIN_BRIDGE_ERROR"
    http_status = 502


class ChainBridgeClient:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        token: str | None = None,
        timeout: float = 300.0,
    ):
        self.base_url = (base_url or os.environ.get("AGORA_BRIDGE_URL") or "http://127.0.0.1:31900").rstrip(
            "/"
        )
        self.token = token if token is not None else os.environ.get("AGORA_BRIDGE_TOKEN", "")
        self.timeout = timeout

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            method=method,
            headers={
                "content-type": "application/json",
                **({"x-agora-bridge-token": self.token} if self.token else {}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                detail = json.loads(raw)
            except json.JSONDecodeError:
                detail = {"error": raw}
            raise BridgeError(
                detail.get("error", f"chain bridge returned HTTP {exc.code}"),
                details={"status": exc.code, **{k: v for k, v in detail.items() if k != "error"}},
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise BridgeError(
                f"chain bridge is unreachable at {self.base_url}: {exc}",
                details={"base_url": self.base_url},
            ) from exc
        except json.JSONDecodeError as exc:
            raise BridgeError("chain bridge returned non-JSON data") from exc

    def get(self, path: str) -> dict[str, Any]:
        return self._request("GET", path)

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", path, payload)

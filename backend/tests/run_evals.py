"""Live REST, guardrail, and Streamable HTTP MCP checks for Twiggy Genie."""

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
MCP_ENDPOINT = "/mcp/mcp"

MCP_INIT_PAYLOAD = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "twiggy-eval", "version": "1.0"},
    },
}


def _decode_body(raw: str, fallback: str) -> dict[str, Any]:
    text = raw.strip()
    if not text:
        return {}
    if text.startswith("{"):
        return json.loads(text)
    for line in text.splitlines():
        if line.startswith("data: "):
            return json.loads(line[6:])
    return {"detail": fallback}


def _request(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    token: str | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if token:
        req_headers["Authorization"] = f"Bearer {token}"
    if headers:
        req_headers.update(headers)

    payload = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{BASE_URL}{path}", data=payload, headers=req_headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, _decode_body(raw, resp.reason), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        return exc.code, _decode_body(raw, exc.reason), dict(exc.headers)


def _verify_rest_and_auth(failures: list[str]) -> None:
    status, data, _ = _request("GET", "/healthz")
    if status != 200 or data.get("status") != "ok":
        failures.append(f"healthz failed: {status} {data}")

    status, _, _ = _request("GET", "/api/cart")
    if status != 401:
        failures.append(f"expected 401 on unauthenticated /api/cart, got {status}")

    status, tok_data, _ = _request(
        "POST",
        "/api/eval/token",
        {"user_id": "eval_suite_user", "diet": "veg", "allergens": ["peanut"]},
    )
    token = str(tok_data.get("token") or "")
    if status != 200 or not token:
        failures.append(f"eval token failed: {status} {tok_data}")
        return

    status, rest_data, _ = _request("GET", "/api/restaurants?city=Bengaluru&open_only=true", token=token)
    restaurants = rest_data.get("restaurants") if isinstance(rest_data, dict) else None
    if status != 200 or not restaurants:
        failures.append(f"restaurant search failed: {status} {rest_data}")

    status, cart_data, _ = _request("GET", "/api/cart", token=token)
    if status != 200 or "items" not in cart_data:
        failures.append(f"cart read failed: {status} {cart_data}")

    status, _, _ = _request("POST", "/api/orders/preview", {}, token=token)
    if status not in (400, 409):
        failures.append(f"expected 400/409 on empty cart preview, got {status}")


def _verify_mcp(failures: list[str]) -> None:
    status, data, headers = _request("POST", MCP_ENDPOINT, MCP_INIT_PAYLOAD)
    if status not in (200, 202) or not isinstance(data, dict):
        failures.append(f"mcp initialize failed on {MCP_ENDPOINT}: {status} {data}")
        return

    session_id = headers.get("mcp-session-id") or headers.get("Mcp-Session-Id")
    if not session_id:
        return

    list_status, list_data, _ = _request(
        "POST",
        MCP_ENDPOINT,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        headers={"mcp-session-id": session_id},
    )
    tools = (list_data.get("result") or {}).get("tools") or []
    if list_status != 200 or len(tools) < 8:
        failures.append(f"mcp tools/list failed on {MCP_ENDPOINT}: {list_status} count={len(tools)}")


def main() -> int:
    failures: list[str] = []
    _verify_rest_and_auth(failures)
    _verify_mcp(failures)

    print(f"Verified Twiggy Genie against {BASE_URL}")
    if failures:
        for failure in failures:
            print("FAIL:", failure)
        return 1

    print("PASS: REST auth, commerce guards, and MCP (/mcp/mcp) checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

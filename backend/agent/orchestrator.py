import json
import os
import urllib.error
import urllib.request
from typing import Any

from groq import Groq, NotFoundError

from backend.core import commerce
from backend.core.guardrails import GuardrailError

SYSTEM_PROMPT = """You are Twiggy Genie, a helpful, honest food-ordering assistant.
Rules:
1. Always call tools for restaurant discovery, menus, cart updates, previews, orders, and tracking. Never invent dishes, prices, or ETAs.
2. Respect the user's diet, allergens, and open-restaurant status. Never pass diet labels ('veg', 'jain', 'eggetarian', 'nonveg') as `cuisine` in search_restaurants; use get_menu with veg_only=true for vegetarian requests.
3. Never claim you cleared, added, or previewed a cart/order unless you executed the tool in this turn. If the user asks to clear the cart, call clear_cart immediately.
4. Never place an order without calling preview_order first and getting explicit user confirmation.
5. If requires_high_value_ack is true (order > ₹2,000), ask for explicit confirmation before calling place_order with confirm_high_value=true.
"""

GEMINI_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]
GROQ_MODELS = ["llama-3.1-8b-instant"]

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "search_restaurants",
        "description": "Search restaurants by city, cuisine, open status, or max price band.",
        "parameters": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "enum": ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]},
                "cuisine": {"type": "string", "enum": ["Biryani", "Chinese", "Desserts", "Healthy", "North Indian", "Seafood", "South Indian", "Street Food"]},
                "open_only": {"type": "boolean"},
                "max_price_band": {"type": "integer"},
            },
        },
    },
    {
        "name": "get_menu",
        "description": "Fetch dishes for a restaurant with user safety flags.",
        "parameters": {
            "type": "object",
            "properties": {
                "restaurant_id": {"type": "string"},
                "veg_only": {"type": "boolean"},
                "max_spice": {"type": "integer"},
            },
            "required": ["restaurant_id"],
        },
    },
    {
        "name": "add_to_cart",
        "description": "Add a dish to the user's cart after guardrail checks.",
        "parameters": {
            "type": "object",
            "properties": {"dish_id": {"type": "string"}, "quantity": {"type": "integer"}},
            "required": ["dish_id"],
        },
    },
    {
        "name": "view_cart",
        "description": "View current cart items, subtotal, and cart hash.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "clear_cart",
        "description": "Clear all items from the user's cart.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "preview_order",
        "description": "Create a two-phase checkout confirmation and ETA preview.",
        "parameters": {"type": "object", "properties": {"delivery_address": {"type": "string"}}},
    },
    {
        "name": "place_order",
        "description": "Finalize an order using a confirmation_id from preview_order.",
        "parameters": {
            "type": "object",
            "properties": {
                "confirmation_id": {"type": "string"},
                "confirm_high_value": {"type": "boolean"},
                "delivery_address": {"type": "string"},
            },
            "required": ["confirmation_id"],
        },
    },
    {
        "name": "track_order",
        "description": "Track live status of an existing order.",
        "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
    },
    {
        "name": "cancel_order",
        "description": "Cancel an order before it is out for delivery.",
        "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
    },
]

GROQ_TOOLS = [{"type": "function", "function": spec} for spec in TOOL_SPECS]
GEMINI_TOOLS = [
    ({k: v for k, v in spec.items() if k != "parameters"} if not (spec.get("parameters") or {}).get("properties") else spec)
    for spec in TOOL_SPECS
]


def _execute_tool(name: str, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    try:
        if name == "search_restaurants":
            res = commerce.search_restaurants(**args)
            if not res:
                return {"ok": True, "data": [], "hint": "No matches; retry without cuisine."}
        elif name == "get_menu":
            res = commerce.get_menu(user_id=user_id, **args)
        elif name == "add_to_cart":
            res = commerce.add_to_cart(user_id=user_id, **args)
        elif name == "view_cart":
            res = commerce.view_cart(user_id=user_id)
        elif name == "clear_cart":
            res = commerce.clear_cart(user_id=user_id)
        elif name == "preview_order":
            res = commerce.preview_order(user_id=user_id, **args)
        elif name == "place_order":
            res = commerce.place_order(user_id=user_id, **args)
        elif name == "track_order":
            res = commerce.track_order(user_id=user_id, **args)
        elif name == "cancel_order":
            res = commerce.cancel_order(user_id=user_id, **args)
        else:
            return {"ok": False, "error": {"code": "UNKNOWN_TOOL", "message": name}}
        return {"ok": True, "data": res}
    except GuardrailError as exc:
        return {"ok": False, "error": {"code": exc.code, "message": exc.message}}
    except Exception as exc:
        return {"ok": False, "error": {"code": "TOOL_ERROR", "message": str(exc)}}


def _extract_state(
    result: dict[str, Any],
    preview: dict[str, Any] | None,
    order: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if result.get("ok") and isinstance(result.get("data"), dict):
        data = result["data"]
        if "confirmation_id" in data:
            preview = data
        if "order_id" in data and "status" in data and "total" in data:
            order = data
    return preview, order


def _run_gemini_turn(
    user_id: str,
    message: str,
    history: list[dict[str, Any]] | None,
    max_steps: int,
) -> dict[str, Any] | None:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return None

    env_model = os.environ.get("GEMINI_MODEL")
    models = list(dict.fromkeys(m for m in ([env_model] + GEMINI_MODELS) if m))

    contents: list[dict[str, Any]] = []
    for h in (history or [])[-6:]:
        role = "model" if h.get("role") == "assistant" else "user"
        if h.get("content"):
            contents.append({"role": role, "parts": [{"text": str(h["content"])}]})
    contents.append({"role": "user", "parts": [{"text": message}]})

    trace: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    preview: dict[str, Any] | None = None
    order: dict[str, Any] | None = None
    active_model: str | None = None

    for _ in range(max_steps):
        payload: dict[str, Any] | None = None
        for model_id in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={api_key}"
            body = json.dumps(
                {
                    "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                    "contents": contents,
                    "tools": [{"functionDeclarations": GEMINI_TOOLS}],
                    "generationConfig": {"temperature": 0.2},
                }
            ).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=25) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                active_model = model_id
                models = [model_id] + [m for m in models if m != model_id]
                break
            except urllib.error.HTTPError as exc:
                print(f"[Gemini {model_id}] HTTP {exc.code}: {exc.read().decode('utf-8', 'ignore')[:200]}")
                continue
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                print(f"[Gemini {model_id}] Error: {exc}")
                continue

        if not payload:
            return None if not trace else _cap_summary(user_id, active_model, trace, preview, order)

        parts = (((payload.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
        fn_calls = [p["functionCall"] for p in parts if isinstance(p, dict) and "functionCall" in p]
        if not fn_calls:
            reply = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            return {"reply": reply, "model": active_model, "tool_trace": trace, "preview": preview, "order": order}

        contents.append({"role": "model", "parts": parts})
        response_parts: list[dict[str, Any]] = []
        for fc in fn_calls:
            name = fc.get("name", "")
            args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
            sig = (name, json.dumps(args, sort_keys=True, default=str))
            if sig in seen:
                result = {"ok": True, "cached": True, "note": "Duplicate tool call skipped."}
            else:
                seen.add(sig)
                result = _execute_tool(name, args, user_id=user_id)
            trace.append({"tool": name, "args": args, "result": result})
            preview, order = _extract_state(result, preview, order)
            response_parts.append({"functionResponse": {"name": name, "response": result}})

        contents.append({"role": "user", "parts": response_parts})

    return _cap_summary(user_id, active_model, trace, preview, order)


def _run_groq_turn(
    user_id: str,
    message: str,
    history: list[dict[str, Any]] | None,
    model: str | None,
    max_steps: int,
) -> dict[str, Any]:
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("Neither GEMINI_API_KEY nor GROQ_API_KEY is available.")

    client = Groq(api_key=api_key, max_retries=0)
    env_model = model or os.environ.get("GROQ_MODEL")
    candidates = list(dict.fromkeys(m for m in (GROQ_MODELS + [env_model]) if m and "gpt-oss" not in m))

    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        messages.extend(history[-6:])
    messages.append({"role": "user", "content": message})

    trace: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    preview: dict[str, Any] | None = None
    order: dict[str, Any] | None = None
    active_model: str | None = None

    for _ in range(max_steps):
        resp = None
        for model_id in candidates:
            try:
                resp = client.chat.completions.create(
                    model=model_id,
                    messages=messages,
                    tools=GROQ_TOOLS,
                    tool_choice="auto",
                    temperature=0.2,
                )
                active_model = model_id
                break
            except (NotFoundError, Exception):
                continue

        if resp is None:
            return _cap_summary(user_id, active_model, trace, preview, order)

        msg = resp.choices[0].message
        tool_calls = msg.tool_calls or []
        if not tool_calls:
            return {"reply": msg.content or "", "model": active_model, "tool_trace": trace, "preview": preview, "order": order}

        messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in tool_calls
                ],
            }
        )
        for tc in tool_calls:
            name = tc.function.name
            try:
                args = json.loads(tc.function.arguments or "{}")
            except Exception:
                args = {}
            if not isinstance(args, dict):
                args = {}
            sig = (name, json.dumps(args, sort_keys=True, default=str))
            if sig in seen:
                result = {"ok": True, "cached": True, "note": "Duplicate tool call skipped."}
            else:
                seen.add(sig)
                result = _execute_tool(name, args, user_id=user_id)
            trace.append({"tool": name, "args": args, "result": result})
            preview, order = _extract_state(result, preview, order)
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)})

    return _cap_summary(user_id, active_model, trace, preview, order)


def _cap_summary(
    user_id: str,
    model: str | None,
    trace: list[dict[str, Any]],
    preview: dict[str, Any] | None,
    order: dict[str, Any] | None,
) -> dict[str, Any]:
    cart_state = commerce.view_cart(user_id=user_id)
    count = len(cart_state.get("items") or [])
    subtotal = cart_state.get("subtotal", 0)
    note = "Checkout preview is ready in the Cart panel." if preview else "Review your Cart and Activity Log."
    return {
        "reply": f"Completed tool checks. Cart has {count} item(s) (subtotal ₹{subtotal}). {note}",
        "model": model or "fallback-summary",
        "tool_trace": trace,
        "preview": preview,
        "order": order,
    }


def run_agent_turn(
    user_id: str,
    message: str,
    history: list[dict[str, Any]] | None = None,
    model: str | None = None,
    max_steps: int = 5,
) -> dict[str, Any]:
    gem_res = _run_gemini_turn(user_id=user_id, message=message, history=history, max_steps=max_steps)
    if gem_res is not None:
        return gem_res
    return _run_groq_turn(user_id=user_id, message=message, history=history, model=model, max_steps=max_steps)

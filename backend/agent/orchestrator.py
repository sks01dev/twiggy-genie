import json
import os
from typing import Any

from groq import Groq, NotFoundError

from backend.core import commerce
from backend.core.guardrails import GuardrailError

SYSTEM_PROMPT = """You are Twiggy Genie, a helpful, honest food-ordering assistant.
Rules:
1. Always call tools for restaurant discovery, menus, cart updates, previews, orders, and tracking. Never invent dishes, prices, or ETAs.
2. Respect the user's diet, allergens, and open-restaurant status. Never pass diet labels ('veg', 'jain', 'eggetarian', 'nonveg') as `cuisine` in search_restaurants; only use the exact allowed `city` and `cuisine` enum values, then call get_menu with veg_only=true when the user wants vegetarian options. If a guardrail blocks an action, explain the exact reason clearly and suggest safe alternatives.
3. Never place an order without calling preview_order first and getting explicit user confirmation.
4. If requires_high_value_ack is true (order > ₹2,000), ask the user to explicitly confirm high-value checkout before calling place_order with confirm_high_value=true.
"""

FALLBACK_MODELS = [
    "llama-3.1-8b-instant",
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
]

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_restaurants",
            "description": "Search restaurants by city, cuisine, open status, or max price band.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "enum": ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]},
                    "cuisine": {"type": "string", "enum": ["Biryani", "Chinese", "Desserts", "Healthy", "North Indian", "Seafood", "South Indian", "Street Food"], "description": "Culinary style only; never pass veg/jain/eggetarian/nonveg."},
                    "open_only": {"type": "boolean", "default": True},
                    "max_price_band": {"type": "integer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_menu",
            "description": "Fetch dishes for a restaurant with user safety flags.",
            "parameters": {
                "type": "object",
                "properties": {
                    "restaurant_id": {"type": "string"},
                    "veg_only": {"type": "boolean", "default": False},
                    "max_spice": {"type": "integer"},
                },
                "required": ["restaurant_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_to_cart",
            "description": "Add a dish to the user's cart after guardrail checks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dish_id": {"type": "string"},
                    "quantity": {"type": "integer", "default": 1},
                },
                "required": ["dish_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "view_cart",
            "description": "View current cart items, subtotal, and cart hash.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "preview_order",
            "description": "Create a two-phase checkout confirmation and ETA preview.",
            "parameters": {
                "type": "object",
                "properties": {"delivery_address": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "place_order",
            "description": "Finalize an order using a confirmation_id from preview_order.",
            "parameters": {
                "type": "object",
                "properties": {
                    "confirmation_id": {"type": "string"},
                    "confirm_high_value": {"type": "boolean", "default": False},
                    "delivery_address": {"type": "string"},
                },
                "required": ["confirmation_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "track_order",
            "description": "Track live status of an existing order.",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_order",
            "description": "Cancel an order before it is out for delivery.",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    },
]


def _execute_tool(name: str, args: dict[str, Any], user_id: str) -> dict[str, Any]:
    try:
        if name == "search_restaurants":
            res = commerce.search_restaurants(**args)
            if isinstance(res, dict) and not res.get("data"):
                res = {**res, "hint": "No matches for this filter; retry once without cuisine or with open_only=False if needed."}
        elif name == "get_menu":
            res = commerce.get_menu(user_id=user_id, **args)
        elif name == "add_to_cart":
            res = commerce.add_to_cart(user_id=user_id, **args)
        elif name == "view_cart":
            res = commerce.view_cart(user_id=user_id)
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


def _create_completion(client: Groq, candidates: list[str], messages: list[dict[str, Any]]):
    last_err: Exception | None = None
    for model_id in candidates:
        try:
            resp = client.chat.completions.create(
                model=model_id,
                messages=messages,
                tools=TOOLS,
                tool_choice="auto",
                temperature=0.2,
            )
            return resp, model_id
        except NotFoundError as exc:
            last_err = exc
            continue
    raise last_err or RuntimeError("No supported Groq model available.")


def _build_messages(
    message: str,
    history: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        messages.extend(history[-10:])
    messages.append({"role": "user", "content": message})
    return messages


def _dispatch_tool_calls(
    tool_calls: list[Any],
    messages: list[dict[str, Any]],
    trace: list[dict[str, Any]],
    user_id: str,
    preview: dict[str, Any] | None,
    order: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    messages.append(
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in tool_calls
            ],
        }
    )

    seen_calls = getattr(_dispatch_tool_calls, '_seen', None)
    if seen_calls is None:
        seen_calls = set()
    for tc in tool_calls:
        name = tc.function.name
        raw_args = tc.function.arguments or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
        except Exception:
            args = {}
        if not isinstance(args, dict):
            args = {}
        call_sig = (name, json.dumps(args, sort_keys=True, default=str))
        if call_sig in seen_calls:
            cached = {"ok": True, "cached": True, "note": "Duplicate tool call skipped; summarize results or preview checkout."}
            trace.append({"tool": name, "args": args, "result": cached})
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(cached)})
            continue
        seen_calls.add(call_sig)
        try:
            args = json.loads(tc.function.arguments or "{}")
        except json.JSONDecodeError:
            args = {}

        result = _execute_tool(name, args, user_id=user_id)
        trace.append({"tool": name, "args": args, "result": result})

        if result.get("ok") and isinstance(result.get("data"), dict):
            data = result["data"]
            if "confirmation_id" in data:
                preview = data
            if "order_id" in data and "status" in data and "total" in data:
                order = data

        messages.append(
            {
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(result),
            }
        )

    return preview, order


def run_agent_turn(
    user_id: str,
    message: str,
    history: list[dict[str, Any]] | None = None,
    model: str | None = None,
    max_steps: int = 6,
) -> dict[str, Any]:
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set.")

    client = Groq(api_key=api_key)
    env_model = model or os.environ.get("GROQ_MODEL")
    candidates = list(dict.fromkeys(m for m in ([env_model] + FALLBACK_MODELS) if m))
    messages = _build_messages(message, history)

    trace: list[dict[str, Any]] = []
    preview: dict[str, Any] | None = None
    order: dict[str, Any] | None = None
    active_model: str | None = None

    for _ in range(max_steps):
        resp, active_model = _create_completion(client, candidates, messages)
        candidates = [active_model] + [m for m in candidates if m != active_model]

        msg = resp.choices[0].message
        tool_calls = msg.tool_calls or []
        if not tool_calls:
            return {
                "reply": msg.content or "",
                "model": active_model,
                "tool_trace": trace,
                "preview": preview,
                "order": order,
            }

        preview, order = _dispatch_tool_calls(
            tool_calls, messages, trace, user_id, preview, order
        )

    return {
        "reply": (
            f"I checked your available options and current cart ({len((commerce.view_cart(user_id).get('items') or []))} item(s), "
            f"subtotal ₹{commerce.view_cart(user_id).get('subtotal', 0)}). "
            "Please review the cart or Activity Log to confirm or adjust before checkout."
        ),
        "model": active_model,
        "tool_trace": trace,
        "preview": preview,
        "order": order,
    }

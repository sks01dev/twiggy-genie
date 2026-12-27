from mcp.server.transport_security import TransportSecuritySettings
import os
from typing import Any

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from backend.core import commerce
from backend.core.guardrails import GuardrailError

load_dotenv()

mcp = FastMCP("twiggy-genie-mcp", stateless_http=True, json_response=True, transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))


def _run(fn, *args, **kwargs) -> dict[str, Any]:
    try:
        data = fn(*args, **kwargs)
        return {"ok": True, "data": data}
    except GuardrailError as exc:
        return {"ok": False, "error": {"code": exc.code, "message": exc.message}}
    except KeyError as exc:
        return {"ok": False, "error": {"code": "NOT_FOUND", "message": str(exc)}}
    except ValueError as exc:
        return {"ok": False, "error": {"code": "INVALID_INPUT", "message": str(exc)}}


@mcp.tool()
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    open_only: bool = True,
    max_price_band: int | None = None,
) -> dict[str, Any]:
    return _run(
        commerce.search_restaurants,
        city=city,
        cuisine=cuisine,
        open_only=open_only,
        max_price_band=max_price_band,
    )


@mcp.tool()
def get_menu(
    restaurant_id: str,
    user_id: str | None = None,
    veg_only: bool = False,
    max_spice: int | None = None,
) -> dict[str, Any]:
    return _run(
        commerce.get_menu,
        restaurant_id=restaurant_id,
        user_id=user_id,
        veg_only=veg_only,
        max_spice=max_spice,
    )


@mcp.tool()
def add_to_cart(user_id: str, dish_id: str, quantity: int = 1) -> dict[str, Any]:
    return _run(commerce.add_to_cart, user_id=user_id, dish_id=dish_id, quantity=quantity)


@mcp.tool()
def view_cart(user_id: str) -> dict[str, Any]:
    return _run(commerce.view_cart, user_id=user_id)


@mcp.tool()
def clear_cart(user_id: str) -> dict[str, Any]:
    return _run(commerce.clear_cart, user_id=user_id)


@mcp.tool()
def preview_order(user_id: str, delivery_address: str | None = None) -> dict[str, Any]:
    return _run(commerce.preview_order, user_id=user_id, delivery_address=delivery_address)


@mcp.tool()
def place_order(
    user_id: str,
    confirmation_id: str,
    confirm_high_value: bool = False,
    delivery_address: str | None = None,
) -> dict[str, Any]:
    return _run(
        commerce.place_order,
        user_id=user_id,
        confirmation_id=confirmation_id,
        confirm_high_value=confirm_high_value,
        delivery_address=delivery_address,
    )


@mcp.tool()
def track_order(order_id: str, user_id: str) -> dict[str, Any]:
    return _run(commerce.track_order, order_id=order_id, user_id=user_id)


@mcp.tool()
def cancel_order(order_id: str, user_id: str) -> dict[str, Any]:
    return _run(commerce.cancel_order, order_id=order_id, user_id=user_id)


def mount_mcp(app) -> None:
    mcp_app = mcp.streamable_http_app()
    app.mount("/mcp", mcp_app)


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("MCP_PORT", "8001"))
    uvicorn.run(mcp.streamable_http_app(), host="0.0.0.0", port=port)

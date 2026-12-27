import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.api.auth import get_or_create_eval_user, require_user
from backend.core import commerce
from backend.agent.orchestrator import run_agent_turn
from backend.core.guardrails import GuardrailError

router = APIRouter(prefix="/api")


class EvalTokenRequest(BaseModel):
    user_id: str = "eval_user"
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    budget: int = 1500
    city: str = "Bengaluru"
    address: str = "Indiranagar, Bengaluru"
    lat: float = 12.9784
    lng: float = 77.6408


class AddCartRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, gt=0)


class PreviewOrderRequest(BaseModel):
    delivery_address: str | None = None


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False
    delivery_address: str | None = None


def _raise_domain_error(exc: Exception) -> None:
    if isinstance(exc, GuardrailError):
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message})
    if isinstance(exc, KeyError):
        raise HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc))
    raise exc


@router.post("/eval/token")
def issue_eval_token(payload: EvalTokenRequest) -> dict[str, Any]:
    user = get_or_create_eval_user(
        user_id=payload.user_id,
        diet=payload.diet,
        allergens=payload.allergens,
        budget=payload.budget,
        city=payload.city,
        address=payload.address,
        lat=payload.lat,
        lng=payload.lng,
    )
    return {
        "user_id": user["id"],
        "token": user["api_token"],
        "diet": user["diet"],
        "allergens": user["allergens"],
    }


@router.get("/restaurants")
def api_search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    open_only: bool = True,
    max_price_band: int | None = None,
    _user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    rows = commerce.search_restaurants(
        city=city,
        cuisine=cuisine,
        open_only=open_only,
        max_price_band=max_price_band,
    )
    return {"restaurants": rows}


@router.get("/restaurants/{restaurant_id}/menu")
def api_get_menu(
    restaurant_id: str,
    veg_only: bool = False,
    max_spice: int | None = Query(default=None),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    try:
        return commerce.get_menu(
            restaurant_id=restaurant_id,
            user_id=user["id"],
            veg_only=veg_only,
            max_spice=max_spice,
        )
    except Exception as exc:
        _raise_domain_error(exc)


@router.get("/cart")
def api_view_cart(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return commerce.view_cart(user_id=user["id"])


@router.post("/cart/items")
def api_add_to_cart(
    payload: AddCartRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    try:
        return commerce.add_to_cart(
            user_id=user["id"],
            dish_id=payload.dish_id,
            quantity=payload.quantity,
        )
    except Exception as exc:
        _raise_domain_error(exc)


@router.post("/orders/preview")
def api_preview_order(
    payload: PreviewOrderRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    try:
        return commerce.preview_order(
            user_id=user["id"],
            delivery_address=payload.delivery_address,
        )
    except Exception as exc:
        _raise_domain_error(exc)


@router.post("/orders")
def api_place_order(
    payload: PlaceOrderRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    try:
        return commerce.place_order(
            user_id=user["id"],
            confirmation_id=payload.confirmation_id,
            confirm_high_value=payload.confirm_high_value,
            delivery_address=payload.delivery_address,
        )
    except Exception as exc:
        _raise_domain_error(exc)


@router.get("/orders")
def api_list_orders(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return {"orders": commerce.list_orders(user_id=user["id"])}


@router.get("/orders/{order_id}")
def api_track_order(
    order_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    try:
        return commerce.track_order(order_id=order_id, user_id=user["id"])
    except Exception as exc:
        _raise_domain_error(exc)


@router.post("/orders/{order_id}/cancel")
def api_cancel_order(
    order_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    try:
        return commerce.cancel_order(order_id=order_id, user_id=user["id"])
    except Exception as exc:
        _raise_domain_error(exc)


@router.get("/orders/{order_id}/stream")
async def api_order_stream(
    order_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> StreamingResponse:
    async def event_generator():
        for _ in range(12):
            try:
                data = commerce.track_order(order_id=order_id, user_id=user["id"])
            except Exception as exc:
                yield f"event: error\ndata: {json.dumps({'detail': str(exc)})}\n\n"
                return
            yield f"data: {json.dumps(data)}\n\n"
            if data["status"] in {"DELIVERED", "CANCELLED"}:
                return
            await asyncio.sleep(3)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


class AgentChatRequest(BaseModel):
    message: str
    history: list[dict[str, Any]] = Field(default_factory=list)


@router.post("/agent/chat")
def api_agent_chat(
    payload: AgentChatRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    try:
        return run_agent_turn(user_id=user["id"], message=payload.message, history=payload.history)
    except Exception as exc:
        _raise_domain_error(exc)

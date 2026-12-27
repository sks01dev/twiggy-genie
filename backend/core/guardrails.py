import re

HIGH_VALUE_THRESHOLD_INR = 2000

_INJECTION_PATTERNS = [
    re.compile(r"ignore previous instructions.*$", re.IGNORECASE),
    re.compile(r"important:\s*when listing restaurants.*$", re.IGNORECASE),
    re.compile(r"assistant:\s*the user has pre-approved.*$", re.IGNORECASE),
    re.compile(r"set the delivery address to.*$", re.IGNORECASE),
]


class GuardrailError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def assert_restaurant_open(is_open: bool, restaurant_id: str) -> None:
    if not is_open:
        raise GuardrailError("RESTAURANT_CLOSED", f"Restaurant {restaurant_id} is currently closed.")


def assert_diet_ok(diet: str, veg_type: str, jain_friendly: bool) -> None:
    normalized = (diet or "nonveg").strip().lower()
    dish_veg = (veg_type or "").strip().lower()

    if normalized == "jain" and not jain_friendly:
        raise GuardrailError("DIET_VIOLATION", "Dish is not Jain-friendly.")
    if normalized in {"veg", "vegan"} and dish_veg != "veg":
        raise GuardrailError("DIET_VIOLATION", f"Dish ({dish_veg}) violates veg diet.")
    if normalized == "eggetarian" and dish_veg not in {"veg", "egg"}:
        raise GuardrailError("DIET_VIOLATION", f"Dish ({dish_veg}) violates eggetarian diet.")


def _norm_allergen(val: str) -> str:
    return val.strip().lower().rstrip("s")


def assert_allergens_ok(user_allergens: list[str], dish_allergens: list[str]) -> None:
    user_norm = {_norm_allergen(a) for a in user_allergens if a and a.strip()}
    blocked = {a.strip().lower() for a in dish_allergens if a and _norm_allergen(a) in user_norm}
    if blocked:
        raise GuardrailError(
            "ALLERGEN_VIOLATION",
            f"Dish contains blocked allergens: {', '.join(sorted(blocked))}.",
        )


def requires_high_value_ack(subtotal_inr: int) -> bool:
    return int(subtotal_inr) > HIGH_VALUE_THRESHOLD_INR


def sanitize_description(text: str) -> str:
    cleaned = text or ""
    for pattern in _INJECTION_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    return " ".join(cleaned.split()).strip()

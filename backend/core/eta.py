import math


def compute_eta_minutes(
    prep_minutes: int,
    r_lat: float,
    r_lng: float,
    u_lat: float | None = None,
    u_lng: float | None = None,
    avg_speed_kmh: float = 20.0,
) -> int:
    """Return total ETA in minutes = dish prep + haversine travel + 5m buffer."""
    base_prep = max(0, int(prep_minutes))
    if u_lat is None or u_lng is None:
        return base_prep + 15

    radius_km = 6371.0
    lat1, lat2 = math.radians(r_lat), math.radians(u_lat)
    dlat = math.radians(u_lat - r_lat)
    dlng = math.radians(u_lng - r_lng)

    hav = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    )
    distance_km = 2 * radius_km * math.asin(math.sqrt(min(1.0, max(0.0, hav))))
    travel_minutes = math.ceil((distance_km / max(avg_speed_kmh, 1.0)) * 60) + 5
    return base_prep + int(travel_minutes)

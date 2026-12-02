"""
Optional live air-quality feed (OpenAQ v3).

This endpoint is fully additive and fail-safe: it never affects the core
synthetic-data pipeline. If no OPENAQ_API_KEY is configured, or the live
service is unreachable / returns no nearby station, it simply responds with
{"available": false} and the UI renders nothing.
"""

from fastapi import APIRouter, Query

from app.config import settings
from app.database import get_database

router = APIRouter(prefix="/api", tags=["Live Data"])


@router.get("/live/current")
def get_live_current(city_id: str = Query(..., description="City id, e.g. DEL")):
    api_key = getattr(settings, "OPENAQ_API_KEY", "") or ""
    if not api_key:
        return {"available": False, "reason": "OpenAQ API key not configured"}

    db = get_database()
    city = db.cities.find_one({"city_id": city_id})
    if not city:
        return {"available": False, "reason": "Unknown city"}

    lat = city.get("latitude")
    lon = city.get("longitude")
    if lat is None or lon is None:
        return {"available": False, "reason": "No coordinates for city"}

    try:
        import httpx

        headers = {"X-API-Key": api_key}
        with httpx.Client(timeout=8.0, headers=headers) as client:
            loc_resp = client.get(
                "https://api.openaq.org/v3/locations",
                params={"coordinates": f"{lat},{lon}", "radius": 25000, "limit": 1},
            )
            loc_resp.raise_for_status()
            results = loc_resp.json().get("results", [])
            if not results:
                return {"available": False, "reason": "No OpenAQ station nearby"}

            location = results[0]
            loc_id = location.get("id")
            loc_name = location.get("name", city.get("city_name"))

            # Map each sensor id -> parameter name so we can label the latest values
            sensor_map = {}
            for s in location.get("sensors", []) or []:
                param = s.get("parameter") or {}
                sensor_map[s.get("id")] = param.get("name")

            latest_resp = client.get(f"https://api.openaq.org/v3/locations/{loc_id}/latest")
            latest_resp.raise_for_status()
            measurements = latest_resp.json().get("results", [])

        pm25 = None
        pm10 = None
        updated_at = None
        for m in measurements:
            pname = sensor_map.get(m.get("sensorsId"))
            value = m.get("value")
            if pname == "pm25":
                pm25 = value
            elif pname == "pm10":
                pm10 = value
            dt = m.get("datetime")
            if isinstance(dt, dict):
                updated_at = dt.get("utc") or updated_at

        if pm25 is None and pm10 is None:
            return {"available": False, "reason": "No PM data from nearest station"}

        return {
            "available": True,
            "source": "OpenAQ (live)",
            "city_id": city_id,
            "city_name": city.get("city_name"),
            "station": loc_name,
            "pm25": pm25,
            "pm10": pm10,
            "updated_at": updated_at,
        }
    except Exception:
        # Any network / parsing / auth error -> silent, safe fallback
        return {"available": False, "reason": "Live feed unavailable"}

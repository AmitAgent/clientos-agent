"""Distances for a radius search (Institute OS area search)."""

from __future__ import annotations

from math import asin, cos, degrees, radians, sin, sqrt

from app.schemas.discovery import SearchArea

EARTH_RADIUS_KM = 6371.0
# The rectangle is a little larger than the circle, so rounding never cuts off its edge.
MARGIN = 1.01


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a1, a2 = radians(lat1), radians(lat2)
    h = sin((a2 - a1) / 2) ** 2 + cos(a1) * cos(a2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * asin(min(1.0, sqrt(h)))


def _wrap(longitude: float) -> float:
    return (longitude + 180) % 360 - 180


def bounding_box(area: SearchArea) -> dict[str, dict[str, float]]:
    """The rectangle around the circle: south-west ``low`` and north-east ``high`` corners."""
    angle = area.radius_km * MARGIN / EARTH_RADIUS_KM
    lat = degrees(angle)
    lon = degrees(asin(min(1.0, sin(angle) / cos(radians(area.latitude)))))
    return {
        "low": {
            "latitude": round(area.latitude - lat, 6),
            "longitude": round(_wrap(area.longitude - lon), 6),
        },
        "high": {
            "latitude": round(area.latitude + lat, 6),
            "longitude": round(_wrap(area.longitude + lon), 6),
        },
    }

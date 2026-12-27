"""Client for the OpenRouteService directions and geocoding APIs."""

from dataclasses import dataclass
from typing import Any

import requests
from django.conf import settings

from routes.exceptions import PlannerError

METERS_PER_MILE = 1609.344
SNAP_RADIUS_METERS = 5000
TOO_COARSE_LAYERS = {"country", "dependency", "macroregion", "region"}
DISTANCE_LIMIT_CODE = 2004
NO_ROUTE_CODES = {2009, 2010, 2099}

_session = requests.Session()


@dataclass(frozen=True)
class Location:
    label: str
    latitude: float
    longitude: float
    source: str


@dataclass(frozen=True)
class DrivingRoute:
    coordinates: list[list[float]]
    distance_miles: float
    duration_seconds: float


def geocode(text: str) -> Location:
    response = _request("GET", "/pelias/v1/search", params={"text": text, "size": 1})
    if not response.ok:
        raise _provider_error(response)
    try:
        features = response.json()["features"]
        if not features or features[0]["properties"].get("layer") in TOO_COARSE_LAYERS:
            raise PlannerError(
                "location_not_found",
                f"Could not find a specific place for '{text}'. Try 'City, ST'.",
                422,
                location=text,
            )
        properties = features[0]["properties"]
        longitude, latitude = features[0]["geometry"]["coordinates"][:2]
        label = properties["label"]
    except (ValueError, KeyError, TypeError) as exc:
        raise _malformed_response() from exc
    if properties.get("country_a") != "USA":
        raise PlannerError(
            "location_outside_usa",
            f"'{text}' resolved to '{label}', which is outside the USA. "
            "Try 'City, ST'.",
            422,
            location=text,
        )
    return Location(label, latitude, longitude, "openrouteservice")


def get_driving_route(start: Location, finish: Location) -> DrivingRoute:
    response = _request(
        "POST",
        "/openrouteservice/v2/directions/driving-car/geojson",
        json={
            "coordinates": [
                [start.longitude, start.latitude],
                [finish.longitude, finish.latitude],
            ],
            "instructions": False,
            "radiuses": [SNAP_RADIUS_METERS, SNAP_RADIUS_METERS],
        },
    )
    if not response.ok:
        error_code = _ors_error_code(response)
        if error_code in NO_ROUTE_CODES:
            raise PlannerError(
                "route_not_found", "No driving route connects these locations.", 422
            )
        if error_code == DISTANCE_LIMIT_CODE:
            raise PlannerError(
                "route_too_long", "The route exceeds the routing provider's limit.", 422
            )
        raise _provider_error(response)
    try:
        feature = response.json()["features"][0]
        summary = feature["properties"]["summary"]
        return DrivingRoute(
            coordinates=feature["geometry"]["coordinates"],
            # ORS omits summary fields that are zero.
            distance_miles=summary.get("distance", 0.0) / METERS_PER_MILE,
            duration_seconds=summary.get("duration", 0.0),
        )
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise _malformed_response() from exc


def _request(method: str, path: str, **kwargs: Any) -> requests.Response:
    if not settings.ORS_API_KEY:
        raise PlannerError(
            "routing_not_configured", "The server has no ORS_API_KEY configured.", 503
        )
    try:
        return _session.request(
            method,
            settings.ORS_BASE_URL + path,
            headers={"Authorization": settings.ORS_API_KEY},
            timeout=settings.ORS_TIMEOUT_SECONDS,
            **kwargs,
        )
    except requests.Timeout as exc:
        raise PlannerError(
            "routing_timeout", "The routing provider did not respond in time.", 504
        ) from exc
    except requests.RequestException as exc:
        raise PlannerError(
            "routing_unavailable", "The routing provider could not be reached.", 502
        ) from exc


def _provider_error(response: requests.Response) -> PlannerError:
    if response.status_code in (401, 403):
        return PlannerError(
            "routing_auth_failed", "The routing provider rejected the API key.", 502
        )
    if response.status_code == 429:
        return PlannerError(
            "routing_rate_limited", "The routing provider's quota is exhausted.", 503
        )
    return PlannerError(
        "routing_unavailable",
        "The routing provider returned an error.",
        502,
        provider_status=response.status_code,
    )


def _malformed_response() -> PlannerError:
    return PlannerError(
        "routing_unavailable", "The routing provider returned an unexpected response.", 502
    )


def _ors_error_code(response: requests.Response) -> int | None:
    try:
        return response.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None

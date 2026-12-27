from hashlib import sha256
from statistics import median
from typing import Any

from django.conf import settings
from django.core.cache import cache

from routes.exceptions import PlannerError
from routes.services import ors
from routes.services.fuel import FuelOption, NoFeasiblePlan, Purchase, optimize_fuel_stops
from routes.services.geo import RoutePath
from routes.services.locations import resolve_locations
from routes.services.ors import DrivingRoute, Location
from routes.services.stations import (
    StationIndex,
    StationNearRoute,
    dataset_version,
    get_station_index,
)

NOTES = [
    "Station positions are city-level approximations, not surveyed locations; "
    "confirm the exact address before driving.",
    "Detours are estimated as twice the straight-line distance between the route and "
    "the station's city, not routed; their driving time is excluded from the duration.",
    "The plan minimises refuelling cost plus a small notional penalty per stop under "
    "this distance and price model; it is not a guarantee of real-world optimality.",
    "The full 500-mile range is used with no reserve, so the plan may arrive at a stop "
    "with an empty tank.",
]


def plan_route(start_text: str, finish_text: str) -> tuple[dict[str, Any], int]:
    """Return the trip plan and the number of external API calls it needed."""
    version = dataset_version()
    index = get_station_index(version)
    if not index.stations:
        raise PlannerError(
            "dataset_not_loaded", "Run 'manage.py import_fuel_data' first.", 503
        )

    (start, finish), calls = resolve_locations(start_text, finish_text)
    if _coordinates(start) == _coordinates(finish):
        raise PlannerError(
            "same_location", "Start and finish resolve to the same place.", 400
        )

    plan_id = sha256(repr((start, finish, version)).encode()).hexdigest()[:32]
    if plan := get_plan(plan_id):
        return plan, calls

    route, route_calls = _get_route(start, finish)
    plan = {"id": plan_id, **_build_plan(start, finish, route, index)}
    cache.set(_plan_key(plan_id), plan, settings.PLAN_CACHE_SECONDS)
    return plan, calls + route_calls


def get_plan(plan_id: str) -> dict[str, Any] | None:
    return cache.get(_plan_key(plan_id))


def _plan_key(plan_id: str) -> str:
    return f"plan:{plan_id}"


def _coordinates(location: Location) -> tuple[float, float]:
    return round(location.latitude, 5), round(location.longitude, 5)


def _get_route(start: Location, finish: Location) -> tuple[DrivingRoute, int]:
    key = "route:{},{}:{},{}".format(*_coordinates(start), *_coordinates(finish))
    if route := cache.get(key):
        return route, 0
    route = ors.get_driving_route(start, finish)
    if route.distance_miles <= 0 or len(route.coordinates) < 2:
        raise PlannerError(
            "same_location", "Start and finish are at the same point on the road.", 400
        )
    cache.set(key, route, settings.ROUTE_CACHE_SECONDS)
    return route, 1


def _build_plan(
    start: Location, finish: Location, route: DrivingRoute, index: StationIndex
) -> dict[str, Any]:
    path = RoutePath(route.coordinates, route.distance_miles)
    nearby = index.near(path, settings.STATION_CORRIDOR_MILES)
    purchases = _choose_stops(nearby, route.distance_miles)

    by_id = {near.station.opis_id: near for near in nearby}
    stops = [
        _describe_stop(number, purchase, by_id[purchase.option.station_id])
        for number, purchase in enumerate(purchases, start=1)
    ]

    detour_miles = sum(2 * purchase.option.detour_miles for purchase in purchases)
    consumed = (route.distance_miles + detour_miles) / settings.MILES_PER_GALLON
    purchased = sum(purchase.gallons for purchase in purchases)
    # The optimizer never buys fuel that is left over at the finish, so whatever was
    # not purchased came out of the starting tank.
    starting_fuel_used = consumed - purchased
    priced_stations = [near.station for near in nearby] or index.stations
    starting_price = float(median(station.price for station in priced_stations))
    refueling_cost = round(sum(stop["cost"] for stop in stops), 2)
    starting_fuel_cost = round(starting_fuel_used * starting_price, 2)

    return {
        "start": _describe_location(start),
        "finish": _describe_location(finish),
        "route": {
            "distance_miles": round(route.distance_miles, 1),
            "duration_seconds": round(route.duration_seconds),
            "geometry": {
                "type": "LineString",
                "coordinates": path.coordinates.round(5).tolist(),
            },
        },
        "vehicle": {
            "tank_gallons": settings.TANK_GALLONS,
            "miles_per_gallon": settings.MILES_PER_GALLON,
            "max_range_miles": settings.TANK_GALLONS * settings.MILES_PER_GALLON,
        },
        "fuel": {
            "estimated_detour_miles": round(detour_miles, 1),
            "total_gallons_consumed": round(consumed, 2),
            "gallons_purchased": round(purchased, 2),
            "starting_tank_gallons_used": round(starting_fuel_used, 2),
        },
        "costs": {
            "currency": "USD",
            "refueling_cost": refueling_cost,
            "starting_fuel_price_per_gallon": round(starting_price, 3),
            "starting_fuel_cost": starting_fuel_cost,
            "total_fuel_cost": round(refueling_cost + starting_fuel_cost, 2),
        },
        "fuel_stops": stops,
        "notes": NOTES,
    }


def _choose_stops(nearby: list[StationNearRoute], route_miles: float) -> list[Purchase]:
    # Stations in one city share coordinates, so only the cheapest can be worth a stop.
    cheapest: dict[tuple[float, float], StationNearRoute] = {}
    for near in sorted(nearby, key=lambda n: (n.station.price, n.station.opis_id)):
        cheapest.setdefault((near.station.latitude, near.station.longitude), near)
    options = [
        FuelOption(
            station_id=near.station.opis_id,
            route_mile=near.route_mile,
            detour_miles=near.distance_miles,
            price=float(near.station.price),
        )
        for near in cheapest.values()
    ]
    try:
        return optimize_fuel_stops(
            options,
            route_miles,
            settings.TANK_GALLONS,
            settings.MILES_PER_GALLON,
            settings.STOP_PENALTY_USD,
        )
    except NoFeasiblePlan as exc:
        raise PlannerError(
            "no_feasible_fuel_plan",
            "Known fuel stations are too far apart to complete this route within the "
            "vehicle's range.",
            422,
            route_distance_miles=round(route_miles, 1),
            max_range_miles=settings.TANK_GALLONS * settings.MILES_PER_GALLON,
        ) from exc


def _describe_stop(number: int, purchase: Purchase, near: StationNearRoute) -> dict[str, Any]:
    station = near.station
    price = float(station.price)
    return {
        "stop_number": number,
        "station_id": station.opis_id,
        "name": station.name,
        "address": station.address,
        "city": station.city,
        "state": station.state,
        "latitude": station.latitude,
        "longitude": station.longitude,
        "location_accuracy": "city",
        "location_source": station.location_source,
        "route_mile": round(near.route_mile, 1),
        "estimated_distance_from_route_miles": round(near.distance_miles, 1),
        "price_per_gallon": round(price, 3),
        "arrival_gallons": round(purchase.arrival_gallons, 2),
        "gallons_purchased": round(purchase.gallons, 2),
        "cost": round(purchase.gallons * price, 2),
    }


def _describe_location(location: Location) -> dict[str, Any]:
    return {
        "label": location.label,
        "latitude": location.latitude,
        "longitude": location.longitude,
        "source": location.source,
    }

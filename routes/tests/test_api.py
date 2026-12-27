from unittest.mock import Mock, patch

import requests
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from routes.models import City, FuelStation

URL = "/api/v1/routes/optimize/"
METERS_PER_MILE = 1609.344


def response(status: int = 200, payload: dict | None = None) -> Mock:
    mock = Mock(status_code=status, ok=status < 400)
    mock.json.return_value = payload or {}
    return mock


def directions(miles: float = 1000) -> Mock:
    feature = {
        "geometry": {"type": "LineString", "coordinates": [[-110, 40], [-100, 40], [-91, 40]]},
        "properties": {"summary": {"distance": miles * METERS_PER_MILE, "duration": 54000}},
    }
    return response(payload={"features": [feature]})


def geocoded(label: str, lon: float, lat: float, country="USA", layer="address") -> Mock:
    feature = {
        "geometry": {"coordinates": [lon, lat]},
        "properties": {"label": label, "country_a": country, "layer": layer},
    }
    return response(payload={"features": [feature]})


@override_settings(ORS_API_KEY="test-key")
class OptimizeRouteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        for name, longitude in (("West", -110), ("East", -91)):
            City.objects.create(
                state="CO", key=name.lower(), name=name, latitude=40, longitude=longitude,
                source="census_place",
            )  # fmt: skip
        for opis_id, longitude, price in ((1, -103, "3.00"), (2, -97, "4.00"), (3, -97, "3.50")):
            FuelStation.objects.create(
                opis_id=opis_id, name=f"Station {opis_id}", address="I-1", city="Town",
                state="CO", price=price, latitude=40.0, longitude=longitude,
                location_source="census_place", updated_at=timezone.now(),
            )  # fmt: skip

    def setUp(self):
        cache.clear()
        patcher = patch("routes.services.ors._session.request")
        self.request = patcher.start()
        self.addCleanup(patcher.stop)
        self.request.return_value = directions()

    def post(self, start="West, CO", finish="East, CO"):
        return self.client.post(
            URL,
            {"start_location": start, "finish_location": finish},
            content_type="application/json",
        )

    def assert_error(self, result, status: int, code: str):
        self.assertEqual(result.status_code, status, result.content)
        error = result.json()["error"]
        self.assertEqual(error["code"], code)
        self.assertEqual(set(error), {"code", "message", "details"})

    def test_plan_totals_are_consistent(self):
        result = self.post()
        self.assertEqual(result.status_code, 200, result.content)
        body = result.json()
        self.assertEqual(body["route"]["distance_miles"], 1000)
        self.assertEqual(body["fuel"]["total_gallons_consumed"], 100)
        self.assertEqual(body["fuel"]["gallons_purchased"], 50)
        self.assertEqual(body["fuel"]["starting_tank_gallons_used"], 50)

        # Fill up at the cheaper first station, then buy the rest at the cheaper of
        # the two stations that share the second city.
        self.assertEqual([s["station_id"] for s in body["fuel_stops"]], [1, 3])
        first, second = body["fuel_stops"]
        self.assertAlmostEqual(first["gallons_purchased"], 36.84, places=2)
        self.assertAlmostEqual(second["gallons_purchased"], 13.16, places=2)

        costs = body["costs"]
        self.assertAlmostEqual(costs["refueling_cost"], first["cost"] + second["cost"], places=2)
        self.assertEqual(costs["starting_fuel_price_per_gallon"], 3.5)
        self.assertEqual(costs["starting_fuel_cost"], 175)
        self.assertAlmostEqual(costs["total_fuel_cost"], costs["refueling_cost"] + 175, places=2)

    def test_city_inputs_need_one_external_call_then_none(self):
        self.assertEqual(self.post().json()["external_api_calls"], 1)
        repeat = self.post("west, colorado", "EAST, CO, USA").json()
        self.assertEqual(repeat["external_api_calls"], 0)
        self.assertEqual(self.request.call_count, 1)

    def test_price_change_replans_without_another_routing_call(self):
        self.post()
        FuelStation.objects.filter(pk=1).update(price="9.00", updated_at=timezone.now())
        stops = self.post().json()["fuel_stops"]
        self.assertEqual(stops[0]["price_per_gallon"], 9)
        self.assertEqual(self.request.call_count, 1)

    def test_addresses_are_geocoded_and_cached(self):
        def respond(method, url, **kwargs):
            if method == "POST":
                return directions()
            west = kwargs["params"]["text"].startswith("1 ")
            return geocoded("A", -110, 40) if west else geocoded("B", -91, 40)

        self.request.side_effect = respond
        first = self.post("1 Main St, West, CO", "2 Main St, East, CO").json()
        self.assertEqual(first["external_api_calls"], 3)
        self.assertEqual((first["start"]["label"], first["finish"]["label"]), ("A", "B"))
        second = self.post("1 Main St, West, CO", "2 Main St, East, CO").json()
        self.assertEqual(second["external_api_calls"], 0)
        self.assertEqual(self.request.call_count, 3)

    def test_short_trip_needs_no_stops(self):
        self.request.return_value = directions(miles=300)
        body = self.post().json()
        self.assertEqual(body["fuel_stops"], [])
        self.assertEqual(body["costs"]["refueling_cost"], 0)
        self.assertEqual(body["costs"]["total_fuel_cost"], 105)

    def test_infeasible_route(self):
        self.request.return_value = directions(miles=2500)
        self.assert_error(self.post(), 422, "no_feasible_fuel_plan")

    def test_map_reuses_the_plan(self):
        map_url = self.post().json()["map_url"]
        page = self.client.get(map_url)
        self.assertContains(page, "Station 1")
        self.assertContains(page, "Total fuel cost")
        self.assertEqual(page["Referrer-Policy"], "strict-origin-when-cross-origin")
        self.assertEqual(self.request.call_count, 1)

    def test_unknown_map_is_404(self):
        self.assertEqual(self.client.get("/routes/missing/map/").status_code, 404)

    def test_invalid_input(self):
        self.assert_error(self.client.post(URL, {}, content_type="application/json"), 400, "validation_error")
        self.assert_error(self.client.post(URL, "{", content_type="application/json"), 400, "parse_error")
        self.assert_error(self.post(start="   "), 400, "validation_error")
        self.assert_error(self.post("West, CO", "west, co"), 400, "validation_error")
        self.assert_error(self.post("West, CO", "West, Colorado"), 400, "same_location")
        self.assert_error(self.client.get(URL), 405, "method_not_allowed")
        self.request.assert_not_called()

    def test_locations_that_cannot_be_used(self):
        self.request.return_value = geocoded("Toronto, ON, Canada", -79, 43, country="CAN")
        self.assert_error(self.post("Toronto, ON"), 422, "location_outside_usa")
        self.request.return_value = geocoded("Texas, USA", -99, 31, layer="region")
        self.assert_error(self.post("Texas"), 422, "location_not_found")
        self.request.return_value = response(payload={"features": []})
        self.assert_error(self.post("zzzz"), 422, "location_not_found")

    def test_provider_failures(self):
        cases = [
            (response(401), 502, "routing_auth_failed"),
            (response(429), 503, "routing_rate_limited"),
            (response(500), 502, "routing_unavailable"),
            (response(200, {"features": []}), 502, "routing_unavailable"),
            (response(404, {"error": {"code": 2010}}), 422, "route_not_found"),
            (response(400, {"error": {"code": 2004}}), 422, "route_too_long"),
            (requests.Timeout(), 504, "routing_timeout"),
            (requests.ConnectionError(), 502, "routing_unavailable"),
        ]
        for outcome, status, code in cases:
            with self.subTest(code=code):
                self.request.side_effect = [outcome]
                self.assert_error(self.post(), status, code)

    def test_failures_are_not_cached(self):
        self.request.side_effect = [requests.Timeout(), directions()]
        self.assertEqual(self.post().status_code, 504)
        self.assertEqual(self.post().status_code, 200)

    @override_settings(ORS_API_KEY="")
    def test_missing_api_key(self):
        self.assert_error(self.post(), 503, "routing_not_configured")

    def test_empty_dataset(self):
        FuelStation.objects.all().delete()
        self.assert_error(self.post(), 503, "dataset_not_loaded")

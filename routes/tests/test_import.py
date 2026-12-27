import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase

from routes.management.commands.build_gazetteer import LEGAL_SUFFIX, locate_city
from routes.models import City, FuelStation
from routes.services.places import city_key, parse_city_state

HEADER = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
CITIES = (
    "state,name,latitude,longitude,source\n"
    "OK,Big Cabin,36.5,-95.2,census_place\n"
    "NC,McLeansville,36.1,-79.6,census_place\n"
)
PRICES = HEADER + (
    '7,WOODSHED,"I-44, EXIT 283",Big Cabin   ,OK,307,3.00\n'
    '7,WOODSHED ALIAS,"I-44, EXIT 283",Big Cabin,OK,307,3.10\n'
    '7,WOODSHED,"I-44, EXIT 283",Big Cabin,OK,307,3.50\n'
    '7,WOODSHED,"I-44, EXIT 283",Big Cabin,OK,307,3.50\n'
    "8,ONE9,I-85,Mc Leansville,NC,65,3.40\n"
    "9,NOWHERE,I-1,Atlantis,TX,65,3.40\n"
    "10,PASS LAKE,HIGHWAY 11,Pass Lake,ON,700,4.89\n"
    "11,BROKEN,I-2,Big Cabin,OK,1,abc\n"
    "12,FREE,I-2,Big Cabin,OK,1,0\n"
)


class ImportFuelDataTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.prices = Path(directory.name) / "prices.csv"
        self.cities = Path(directory.name) / "cities.csv"
        self.cities.write_text(CITIES)

    def run_import(self, prices: str = PRICES) -> str:
        self.prices.write_text(prices)
        output = StringIO()
        call_command(
            "import_fuel_data", prices=self.prices, cities=self.cities, stdout=output
        )
        return output.getvalue()

    def test_normalises_deduplicates_and_reports(self):
        output = self.run_import()
        self.assertEqual(set(FuelStation.objects.values_list("pk", flat=True)), {7, 8, 9})
        station = FuelStation.objects.get(pk=7)
        self.assertEqual((station.name, station.city), ("WOODSHED", "Big Cabin"))
        self.assertEqual(station.price, Decimal("3.10"))
        self.assertEqual(station.location_source, "census_place")
        self.assertIn("non-US: 1, invalid: 2", output)
        self.assertIn("no coordinates: NOWHERE (Atlantis, TX)", output)

    def test_unmatched_station_never_gets_coordinates(self):
        self.run_import()
        station = FuelStation.objects.get(pk=9)
        self.assertEqual((station.latitude, station.longitude), (None, None))
        self.assertEqual(station.location_source, "")

    def test_reimport_is_idempotent(self):
        self.run_import()
        before = list(FuelStation.objects.order_by("pk").values())
        output = self.run_import()
        self.assertIn("created 0, updated 0, deleted 0", output)
        self.assertEqual(list(FuelStation.objects.order_by("pk").values()), before)
        self.assertEqual(City.objects.count(), 2)

    def test_reimport_applies_changes_and_removals(self):
        self.run_import()
        output = self.run_import(HEADER + "8,ONE9,I-85,Mc Leansville,NC,65,3.55\n")
        self.assertIn("created 0, updated 1, deleted 2", output)
        self.assertEqual(FuelStation.objects.get().price, Decimal("3.55"))

    def test_empty_file_leaves_database_unchanged(self):
        self.run_import()
        with self.assertRaises(CommandError):
            self.run_import(HEADER)
        self.assertEqual(FuelStation.objects.count(), 3)


class PlaceMatchingTests(SimpleTestCase):
    def test_city_key_ignores_spelling_variants(self):
        self.assertEqual(city_key("St. Louis"), city_key("Saint Louis"))
        self.assertEqual(city_key("Mc Leansville"), city_key("McLeansville"))
        self.assertNotEqual(city_key("Springfield"), city_key("West Springfield"))

    def test_parse_city_state(self):
        self.assertEqual(parse_city_state("Chicago, IL"), ("Chicago", "IL"))
        self.assertEqual(parse_city_state("Chicago, illinois, USA"), ("Chicago", "IL"))
        self.assertIsNone(parse_city_state("Toronto, ON"))
        self.assertIsNone(parse_city_state("1 Main St, Chicago, IL"))

    def test_legal_suffix_keeps_city_that_is_part_of_the_name(self):
        self.assertEqual(LEGAL_SUFFIX.sub("", "Kansas City city"), "Kansas City")

    def test_postal_location_disambiguates_same_named_places(self):
        near, far = (41.31, -88.15), (39.5, -90.5)
        self.assertEqual(locate_city([far, near], [(41.3, -88.1)]), (near, "census_place"))
        self.assertEqual(locate_city([far], [(41.3, -88.1)]), ((41.3, -88.1), "postal_city"))
        self.assertIsNone(locate_city([far, near], []))

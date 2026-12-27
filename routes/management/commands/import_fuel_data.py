import csv
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import median

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from routes.models import City, FuelStation
from routes.services.places import US_STATES, city_key

PRICE_PRECISION = Decimal("0.00001")
STATION_FIELDS = [
    "name", "address", "city", "state", "price", "latitude", "longitude", "location_source",
]  # fmt: skip


@dataclass
class ParsedStations:
    stations: list[FuelStation] = field(default_factory=list)
    rows: int = 0
    non_us_rows: int = 0
    invalid_rows: int = 0


class Command(BaseCommand):
    help = "Import cities and fuel prices. Safe to re-run; only changes are written."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--prices", type=Path, default=settings.FUEL_PRICES_CSV)
        parser.add_argument("--cities", type=Path, default=settings.CITIES_CSV)

    def handle(self, *args, **options) -> None:
        try:
            cities = read_cities(options["cities"])
            parsed = read_stations(options["prices"])
        except (OSError, KeyError) as exc:
            raise CommandError(f"Could not read the source data: {exc!r}") from exc
        if not parsed.stations:
            raise CommandError("No valid US stations found; the database is unchanged.")

        unmatched = locate_stations(parsed.stations, cities)
        with transaction.atomic():
            sync_cities(cities)
            created, updated, deleted = sync_stations(parsed.stations)

        self.stdout.write(
            f"Rows read: {parsed.rows} (non-US: {parsed.non_us_rows}, "
            f"invalid: {parsed.invalid_rows})\n"
            f"US stations: {len(parsed.stations)} "
            f"(created {created}, updated {updated}, deleted {deleted})\n"
            f"Located at city level: {len(parsed.stations) - len(unmatched)}, "
            f"unmatched: {len(unmatched)}"
        )
        for station in unmatched:
            self.stdout.write(f"  no coordinates: {station}")


def read_cities(path: Path) -> list[City]:
    with path.open(newline="", encoding="utf-8") as source:
        return [
            City(
                state=row["state"],
                key=city_key(row["name"]),
                name=row["name"],
                latitude=float(row["latitude"]),
                longitude=float(row["longitude"]),
                source=row["source"],
            )
            for row in csv.DictReader(source)
        ]


def read_stations(path: Path) -> ParsedStations:
    """Collapse rows to one station per ID, priced at the median of its distinct prices."""
    parsed = ParsedStations()
    first_rows: dict[int, dict[str, str]] = {}
    prices: dict[int, set[Decimal]] = defaultdict(set)
    with path.open(newline="", encoding="utf-8-sig") as source:
        for raw in csv.DictReader(source):
            parsed.rows += 1
            row = {key: " ".join((raw[key] or "").split()) for key in raw if key}
            if row["State"].upper() not in US_STATES:
                parsed.non_us_rows += 1
                continue
            try:
                opis_id = int(row["OPIS Truckstop ID"])
                price = Decimal(row["Retail Price"])
            except (ValueError, InvalidOperation):
                parsed.invalid_rows += 1
                continue
            if not price.is_finite() or price <= 0:
                parsed.invalid_rows += 1
                continue
            first_rows.setdefault(opis_id, row)
            prices[opis_id].add(price)

    parsed.stations = [
        FuelStation(
            opis_id=opis_id,
            name=row["Truckstop Name"],
            address=row["Address"],
            city=row["City"],
            state=row["State"].upper(),
            price=Decimal(median(prices[opis_id])).quantize(PRICE_PRECISION),
        )
        for opis_id, row in first_rows.items()
    ]
    return parsed


def locate_stations(stations: list[FuelStation], cities: list[City]) -> list[FuelStation]:
    by_id = {(city.state, city.key): city for city in cities}
    unmatched = []
    for station in stations:
        city = by_id.get((station.state, city_key(station.city)))
        if city is None:
            unmatched.append(station)
            continue
        station.latitude = city.latitude
        station.longitude = city.longitude
        station.location_source = city.source
    return unmatched


def sync_cities(cities: list[City]) -> None:
    fields = ("state", "key", "name", "latitude", "longitude", "source")
    current = set(City.objects.values_list(*fields))
    if current != {tuple(getattr(city, name) for name in fields) for city in cities}:
        City.objects.all().delete()
        City.objects.bulk_create(cities, batch_size=2000)


def sync_stations(stations: list[FuelStation]) -> tuple[int, int, int]:
    existing = FuelStation.objects.in_bulk()
    now = timezone.now()
    created, updated = [], []
    for station in stations:
        station.updated_at = now
        current = existing.pop(station.opis_id, None)
        if current is None:
            created.append(station)
        elif any(getattr(current, f) != getattr(station, f) for f in STATION_FIELDS):
            updated.append(station)
    FuelStation.objects.bulk_create(created, batch_size=1000)
    FuelStation.objects.bulk_update(updated, [*STATION_FIELDS, "updated_at"], batch_size=500)
    # What remains in existing no longer appears in the source file.
    for opis_id in existing:
        FuelStation.objects.filter(pk=opis_id).delete()
    return len(created), len(updated), len(existing)

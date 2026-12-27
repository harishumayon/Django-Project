import csv
import io
import re
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from statistics import median

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from routes.models import LocationSource
from routes.services.geo import haversine_miles
from routes.services.places import US_STATES, city_key

SOURCES = {
    "place.zip": "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "2026_Gazetteer/2026_Gaz_place_national.zip",
    "US_postal.zip": "https://download.geonames.org/export/zip/US.zip",
}
# Beyond this, a same-named Census place is a different town in the same state.
MAX_AGREEMENT_MILES = 25
LEGAL_SUFFIX = re.compile(
    r"\s+(city and borough|consolidated government|metropolitan government|"
    r"unified government|metro government|urban county|municipality|borough|village|"
    r"city|town|CDP)(\s*\(balance\))?$"
)

Point = tuple[float, float]
CityId = tuple[str, str]


class Command(BaseCommand):
    help = "Rebuild data/us_cities.csv from Census and GeoNames public data."

    def handle(self, *args, **options) -> None:
        raw_dir: Path = settings.GAZETTEER_RAW_DIR
        raw_dir.mkdir(parents=True, exist_ok=True)
        for filename, url in SOURCES.items():
            if not (raw_dir / filename).exists():
                self._download(url, raw_dir / filename)

        names: dict[CityId, str] = {}
        census = _group(_census_places(raw_dir / "place.zip"), names)
        postal = _group(_postal_cities(raw_dir / "US_postal.zip"), names)

        rows = []
        for city_id in sorted(names):
            located = locate_city(census.get(city_id, []), postal.get(city_id, []))
            if located:
                (latitude, longitude), source = located
                rows.append(
                    [city_id[0], names[city_id], round(latitude, 6), round(longitude, 6), source]
                )
        with settings.CITIES_CSV.open("w", newline="", encoding="utf-8") as output:
            writer = csv.writer(output, lineterminator="\n")
            writer.writerow(["state", "name", "latitude", "longitude", "source"])
            writer.writerows(rows)
        self.stdout.write(
            f"Wrote {len(rows)} cities; skipped {len(names) - len(rows)} ambiguous names."
        )

    def _download(self, url: str, target: Path) -> None:
        self.stdout.write(f"Downloading {url}")
        try:
            response = requests.get(url, timeout=120)
            response.raise_for_status()
        except requests.RequestException as exc:
            raise CommandError(f"Download failed: {exc}") from exc
        target.write_bytes(response.content)


def locate_city(census: list[Point], postal: list[Point]) -> tuple[Point, str] | None:
    """Prefer the Census point that agrees with the postal location of the name."""
    if not postal:
        return (census[0], LocationSource.CENSUS_PLACE.value) if len(census) == 1 else None
    center = (median(p[0] for p in postal), median(p[1] for p in postal))
    if census:
        nearest = min(census, key=lambda point: haversine_miles(*center, *point))
        if haversine_miles(*center, *nearest) <= MAX_AGREEMENT_MILES:
            return nearest, LocationSource.CENSUS_PLACE.value
    return center, LocationSource.POSTAL_CITY.value


def _group(
    records: Iterator[tuple[str, str, Point]], names: dict[CityId, str]
) -> dict[CityId, list[Point]]:
    points = defaultdict(list)
    for state, name, point in records:
        if state in US_STATES:
            city_id = (state, city_key(name))
            names.setdefault(city_id, name)
            points[city_id].append(point)
    return points


def _census_places(path: Path) -> Iterator[tuple[str, str, Point]]:
    with zipfile.ZipFile(path) as archive, archive.open(archive.namelist()[0]) as raw:
        for row in csv.DictReader(io.TextIOWrapper(raw, "utf-8-sig"), delimiter="|"):
            point = float(row["INTPTLAT"]), float(row["INTPTLONG"])
            yield row["USPS"], LEGAL_SUFFIX.sub("", row["NAME"]), point


def _postal_cities(path: Path) -> Iterator[tuple[str, str, Point]]:
    with zipfile.ZipFile(path) as archive, archive.open("US.txt") as raw:
        for line in io.TextIOWrapper(raw, "utf-8"):
            fields = line.split("\t")
            yield fields[4], fields[2], (float(fields[9]), float(fields[10]))

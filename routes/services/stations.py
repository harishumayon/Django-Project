from dataclasses import dataclass
from datetime import datetime

import numpy as np
import shapely
from django.db.models import Count, Max

from routes.models import FuelStation
from routes.services.geo import RoutePath

DatasetVersion = tuple[datetime | None, int]


@dataclass(frozen=True)
class StationNearRoute:
    station: FuelStation
    route_mile: float
    distance_miles: float


class StationIndex:
    def __init__(self) -> None:
        self.stations = list(FuelStation.objects.filter(latitude__isnull=False))
        self.points = np.array(
            [(s.longitude, s.latitude) for s in self.stations], dtype=float
        ).reshape(-1, 2)
        self.tree = shapely.STRtree(shapely.points(self.points))

    def near(self, path: RoutePath, max_miles: float) -> list[StationNearRoute]:
        return [
            StationNearRoute(self.stations[p.index], p.route_mile, p.distance_miles)
            for p in path.points_within(self.tree, self.points, max_miles)
        ]


_cached: tuple[DatasetVersion, StationIndex] | None = None


def dataset_version() -> DatasetVersion:
    result = FuelStation.objects.aggregate(latest=Max("updated_at"), total=Count("pk"))
    return result["latest"], result["total"]


def get_station_index(version: DatasetVersion) -> StationIndex:
    """Reuse the in-process index until an import changes the dataset."""
    global _cached
    if _cached is None or _cached[0] != version:
        _cached = (version, StationIndex())
    return _cached[1]

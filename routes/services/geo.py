from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely

EARTH_RADIUS_MILES = 3958.7613
MILES_PER_DEGREE = np.radians(1) * EARTH_RADIUS_MILES
# About 50 m: far below the accuracy of city-level station coordinates.
SIMPLIFY_TOLERANCE_DEGREES = 0.0005


def haversine_miles(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (
        np.sin((lat2 - lat1) / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))


@dataclass(frozen=True)
class NearbyPoint:
    index: int
    route_mile: float
    distance_miles: float


class RoutePath:
    """Simplified route line whose mileposts are scaled to the routed distance."""

    def __init__(self, coordinates: Sequence[Sequence[float]], distance_miles: float):
        line = shapely.LineString([point[:2] for point in coordinates])
        self.coordinates = shapely.get_coordinates(
            line.simplify(SIMPLIFY_TOLERANCE_DEGREES, preserve_topology=False)
        )
        self.distance_miles = distance_miles

    @cached_property
    def mileposts(self) -> np.ndarray:
        lon, lat = self.coordinates.T
        steps = haversine_miles(lat[:-1], lon[:-1], lat[1:], lon[1:])
        cumulative = np.concatenate(([0.0], np.cumsum(steps)))
        return cumulative * (self.distance_miles / cumulative[-1])

    def points_within(
        self, tree: shapely.STRtree, points: np.ndarray, max_miles: float
    ) -> list[NearbyPoint]:
        """Project indexed (lon, lat) points within max_miles onto the route."""
        starts, ends = self.coordinates[:-1], self.coordinates[1:]
        segments = shapely.linestrings(np.stack([starts, ends], axis=1))
        # A degree of longitude is shortest at the highest latitude, so this radius
        # over-selects; the exact distance filter below removes the excess.
        widest_latitude = min(np.abs(self.coordinates[:, 1]).max() + 1, 89)
        radius = max_miles / (MILES_PER_DEGREE * np.cos(np.radians(widest_latitude)))
        segment_ids, point_ids = tree.query(segments, predicate="dwithin", distance=radius)
        if not len(point_ids):
            return []

        # Local equirectangular projection centred on each point; its error is
        # negligible at corridor scale.
        origin = points[point_ids]
        scale = MILES_PER_DEGREE * np.column_stack(
            [np.cos(np.radians(origin[:, 1])), np.ones(len(origin))]
        )
        a = (starts[segment_ids] - origin) * scale
        b = (ends[segment_ids] - origin) * scale
        ab = b - a
        length_squared = np.maximum((ab**2).sum(axis=1), 1e-18)
        fraction = np.clip(-(a * ab).sum(axis=1) / length_squared, 0, 1)
        distance = np.linalg.norm(a + fraction[:, None] * ab, axis=1)
        mile = self.mileposts[segment_ids] + fraction * np.diff(self.mileposts)[segment_ids]

        order = np.lexsort((distance, point_ids))
        _, first = np.unique(point_ids[order], return_index=True)
        nearest = order[first]
        nearest = nearest[distance[nearest] <= max_miles]
        return [
            NearbyPoint(int(point_ids[i]), float(mile[i]), float(distance[i]))
            for i in nearest
        ]

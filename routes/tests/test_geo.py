import numpy as np
import shapely
from django.test import SimpleTestCase

from routes.services.geo import RoutePath, haversine_miles


class RoutePathTests(SimpleTestCase):
    def near(self, path: RoutePath, points: list, max_miles: float):
        array = np.array(points, dtype=float)
        return path.points_within(shapely.STRtree(shapely.points(array)), array, max_miles)

    def test_haversine_matches_known_distance(self):
        # JFK to LAX is 2,475 miles on the ellipsoid; a sphere is within 0.5% of it.
        distance = haversine_miles(40.6413, -73.7781, 33.9416, -118.4085)
        self.assertAlmostEqual(distance, 2475, delta=2475 * 0.005)

    def test_projects_station_onto_route(self):
        path = RoutePath([[-100, 40], [-99, 40]], 60)
        [near] = self.near(path, [[-99.5, 40.1]], 10)
        self.assertAlmostEqual(near.route_mile, 30, places=3)
        self.assertAlmostEqual(near.distance_miles, 6.91, places=2)

    def test_corridor_uses_true_miles_not_degrees(self):
        # 0.17 degrees is 11.7 miles north-south but 8.3 miles east-west at 45 N.
        path = RoutePath([[-100, 44], [-100, 45]], 69)
        self.assertEqual(len(self.near(path, [[-99.83, 44.5]], 10)), 1)
        self.assertEqual(self.near(path, [[-100, 45.17]], 10), [])

    def test_returns_nearest_pass_once_per_station(self):
        path = RoutePath([[-100, 40], [-99, 40], [-99, 40.1], [-100, 40.1]], 112)
        [near] = self.near(path, [[-99.5, 40.09]], 10)
        self.assertGreater(near.route_mile, 60)
        self.assertLess(near.distance_miles, 1)

    def test_elevation_values_are_ignored(self):
        path = RoutePath([[-100, 40, 5], [-99, 40, 9]], 53)
        self.assertEqual(path.coordinates.shape, (2, 2))

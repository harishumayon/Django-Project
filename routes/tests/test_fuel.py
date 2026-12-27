import random
from functools import cache

from django.test import SimpleTestCase

from routes.services.fuel import (
    FuelOption,
    NoFeasiblePlan,
    Purchase,
    optimize_fuel_stops,
)


def option(station_id: int, mile: float, price: float, detour: float = 0) -> FuelOption:
    return FuelOption(station_id, mile, detour, price)


def cost(purchases: list[Purchase]) -> float:
    return sum(p.gallons * p.option.price for p in purchases)


def brute_force_cost(options, route_miles: int, tank: int, penalty: int) -> float | None:
    """Exhaustive search over whole-gallon purchases with 1 mile per gallon."""
    nodes = sorted(options, key=lambda o: (o.route_mile, o.station_id))

    @cache
    def best_from(i: int, fuel: int) -> float:
        node = nodes[i]
        best = float("inf")
        for bought in range(tank - fuel + 1):
            level, paid = fuel + bought, bought * node.price + penalty
            if level >= node.detour_miles + route_miles - node.route_mile:
                best = min(best, paid)
            for j in range(i + 1, len(nodes)):
                left = level - (
                    node.detour_miles
                    + nodes[j].route_mile
                    - node.route_mile
                    + nodes[j].detour_miles
                )
                if left >= 0:
                    best = min(best, paid + best_from(j, left))
        return best

    if route_miles <= tank:
        return 0
    starts = [
        best_from(i, tank - node.route_mile - node.detour_miles)
        for i, node in enumerate(nodes)
        if node.route_mile + node.detour_miles <= tank
    ]
    best = min(starts, default=float("inf"))
    return None if best == float("inf") else best


class OptimizeFuelStopsTests(SimpleTestCase):
    def assert_drivable(self, purchases, route_miles, tank=50.0, mpg=10.0):
        fuel, mile, detour = tank, 0.0, 0.0
        for p in purchases:
            fuel -= (detour + p.option.route_mile - mile + p.option.detour_miles) / mpg
            self.assertGreaterEqual(fuel, -1e-6)
            self.assertAlmostEqual(fuel, p.arrival_gallons, places=6)
            fuel += p.gallons
            self.assertGreater(p.gallons, 0)
            self.assertLessEqual(fuel, tank + 1e-6)
            mile, detour = p.option.route_mile, p.option.detour_miles
        self.assertGreaterEqual(fuel - (detour + route_miles - mile) / mpg, -1e-6)

    def test_no_stop_needed_at_exactly_full_range(self):
        self.assertEqual(optimize_fuel_stops([option(1, 100, 1)], 500, 50, 10), [])

    def test_just_over_range_buys_only_the_shortfall(self):
        [purchase] = optimize_fuel_stops([option(1, 250, 3)], 510, 50, 10)
        self.assertAlmostEqual(purchase.gallons, 1)

    def test_buys_minimum_at_expensive_station_to_reach_cheap_one(self):
        options = [option(1, 400, 5), option(2, 600, 2)]
        purchases = optimize_fuel_stops(options, 1000, 50, 10)
        self.assertEqual([round(p.gallons, 6) for p in purchases], [10, 40])

    def test_fills_up_at_cheap_station_before_expensive_stretch(self):
        options = [option(1, 400, 2), option(2, 800, 5)]
        purchases = optimize_fuel_stops(options, 1000, 50, 10)
        self.assertEqual([round(p.gallons, 6) for p in purchases], [40, 10])

    def test_stop_penalty_removes_trivially_useful_stops(self):
        options = [option(1, 300, 3.01), option(2, 480, 3.00)]
        self.assertEqual(len(optimize_fuel_stops(options, 950, 50, 10)), 1)
        options = [option(1, 300, 2.99), option(2, 480, 3.00)]
        self.assertEqual(len(optimize_fuel_stops(options, 950, 50, 10)), 2)
        self.assertEqual(len(optimize_fuel_stops(options, 950, 50, 10, stop_penalty=5)), 1)

    def test_detour_can_outweigh_a_lower_price(self):
        options = [option(1, 300, 3.00), option(2, 301, 2.99, detour=10)]
        [purchase] = optimize_fuel_stops(options, 600, 50, 10)
        self.assertEqual(purchase.option.station_id, 1)

    def test_detour_fuel_counts_against_range(self):
        with self.assertRaises(NoFeasiblePlan):
            optimize_fuel_stops([option(1, 495, 3, detour=6)], 600, 50, 10)

    def test_gap_longer_than_range_is_infeasible(self):
        with self.assertRaises(NoFeasiblePlan):
            optimize_fuel_stops([option(1, 100, 3), option(2, 700, 3)], 900, 50, 10)

    def test_no_stations_is_infeasible(self):
        with self.assertRaises(NoFeasiblePlan):
            optimize_fuel_stops([], 501, 50, 10)

    def test_matches_exhaustive_search_on_random_instances(self):
        rng = random.Random(7)
        feasible = 0
        for _ in range(300):
            tank, route_miles = rng.randint(6, 12), rng.randint(10, 40)
            penalty = rng.choice([0, 0, 3, 10])
            options = [
                option(i, rng.randint(0, route_miles), rng.randint(1, 9), rng.randint(0, 2))
                for i in range(rng.randint(1, 8))
            ]
            expected = brute_force_cost(options, route_miles, tank, penalty)
            with self.subTest(options=options, route_miles=route_miles, tank=tank, penalty=penalty):
                if expected is None:
                    with self.assertRaises(NoFeasiblePlan):
                        optimize_fuel_stops(options, route_miles, tank, 1, penalty)
                    continue
                feasible += 1
                purchases = optimize_fuel_stops(options, route_miles, tank, 1, penalty)
                total = cost(purchases) + penalty * len(purchases)
                self.assertAlmostEqual(total, expected, places=6)
                self.assert_drivable(purchases, route_miles, tank, 1)
        self.assertGreater(feasible, 50)

    def test_long_route_respects_tank_and_range(self):
        rng = random.Random(3)
        options = [
            option(i, rng.uniform(0, 2800), rng.uniform(2.7, 4.5), rng.uniform(0, 10))
            for i in range(300)
        ]
        self.assert_drivable(optimize_fuel_stops(options, 2800, 50, 10), 2800)

"""Minimum-cost refuelling along a fixed route.

Exchange argument: suppose an optimal plan stops at i and next at j. If j is
cheaper (or equal), fuel bought at i beyond what is needed to reach j can be bought
at j instead. If j is dearer, fuel bought at j can be bought at i instead until the
tank is full. If either shift empties a purchase, dropping that stop also saves its
detour and stop penalty. So only two purchases per hop need considering: "just enough to reach
j" or "fill up". A forward pass over stations with dominated states removed is
therefore exact for this distance and price model.
"""

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

EPSILON = 1e-9


@dataclass(frozen=True)
class FuelOption:
    station_id: int
    route_mile: float
    detour_miles: float  # one way
    price: float


@dataclass(frozen=True)
class Purchase:
    option: FuelOption
    arrival_gallons: float
    gallons: float


class NoFeasiblePlan(Exception):
    pass


@dataclass(frozen=True)
class _State:
    fuel: float
    cost: float
    stops: int
    station: int | None = None
    bought: float = 0.0
    previous: "_State | None" = None


def optimize_fuel_stops(
    options: Sequence[FuelOption],
    route_miles: float,
    tank_gallons: float,
    miles_per_gallon: float,
    stop_penalty: float = 0.0,
) -> list[Purchase]:
    """Return the cheapest purchases for a vehicle that starts with a full tank.

    stop_penalty is a notional cost per stop that discourages stopping for trivial
    savings.
    """
    max_range = tank_gallons * miles_per_gallon
    if route_miles <= max_range + EPSILON:
        return []

    nodes = sorted(options, key=lambda option: (option.route_mile, option.station_id))
    miles = [node.route_mile for node in nodes]
    states: list[list[_State]] = [[] for _ in nodes]
    for j in range(bisect_right(miles, max_range)):
        needed = (miles[j] + nodes[j].detour_miles) / miles_per_gallon
        if needed <= tank_gallons:
            states[j].append(_State(tank_gallons - needed, 0.0, 0))

    best: _State | None = None
    for i, node in enumerate(nodes):
        reachable_end = bisect_right(miles, miles[i] + max_range)
        for state in _undominated(states[i], node.price):
            finish_needed = (node.detour_miles + route_miles - miles[i]) / miles_per_gallon
            if finish_needed <= tank_gallons:
                bought = max(finish_needed - state.fuel, 0.0)
                final = _refuel(state, i, node.price, bought, finish_needed, stop_penalty)
                if best is None or _rank(final) < _rank(best):
                    best = final

            for j in range(i + 1, reachable_end):
                target = nodes[j]
                needed = (
                    node.detour_miles + miles[j] - miles[i] + target.detour_miles
                ) / miles_per_gallon
                if needed > tank_gallons:
                    continue
                level = tank_gallons if target.price > node.price else needed
                bought = level - state.fuel
                if bought > EPSILON:
                    states[j].append(
                        _refuel(state, i, node.price, bought, needed, stop_penalty)
                    )
        states[i] = []

    if best is None:
        raise NoFeasiblePlan
    return _purchases(best, nodes)


def _refuel(
    state: _State, i: int, price: float, bought: float, needed: float, penalty: float
) -> _State:
    return _State(
        fuel=max(state.fuel + bought - needed, 0.0),
        cost=state.cost + bought * price + penalty,
        stops=state.stops + 1,
        station=i,
        bought=bought,
        previous=state,
    )


def _rank(state: _State) -> tuple[float, int]:
    return round(state.cost, 6), state.stops


def _undominated(states: list[_State], price: float) -> list[_State]:
    """Drop states another state can match at no extra cost by buying fuel here."""
    kept: list[_State] = []
    for state in sorted(states, key=lambda s: (s.cost - s.fuel * price, s.fuel, s.stops)):
        if not kept or (state.fuel < kept[-1].fuel and state.cost < kept[-1].cost):
            kept.append(state)
    return kept


def _purchases(final: _State, nodes: list[FuelOption]) -> list[Purchase]:
    purchases = []
    state = final
    while state.previous is not None:
        purchases.append(Purchase(nodes[state.station], state.previous.fuel, state.bought))
        state = state.previous
    return purchases[::-1]

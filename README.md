# Fuel Route Planner

A Django API that plans a US driving route, picks cost-effective fuel stops along it, and serves an interactive map of the result.

The vehicle has a 50-gallon tank, does 10 MPG (500-mile range), and starts full.

## Setup

Requires Python 3.12 or later.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # then set ORS_API_KEY and DJANGO_SECRET_KEY
python manage.py migrate
python manage.py createcachetable
python manage.py import_fuel_data
python manage.py runserver
```

A free OpenRouteService key is available at <https://account.heigit.org/>. Without one, the API returns `503 routing_not_configured`.

Run the tests with `python manage.py test`. They need no key or network access.

## API

`POST /api/v1/routes/optimize/`

```bash
curl -X POST http://127.0.0.1:8000/api/v1/routes/optimize/ \
  -H 'Content-Type: application/json' \
  -d '{"start_location": "Chicago, IL", "finish_location": "Houston, TX"}'
```

Abridged response:

```json
{
  "route": {"distance_miles": 1086.5, "duration_seconds": 71264, "geometry": {"type": "LineString", "coordinates": []}},
  "fuel": {"estimated_detour_miles": 2.6, "total_gallons_consumed": 108.91, "gallons_purchased": 58.91, "starting_tank_gallons_used": 50.0},
  "costs": {"currency": "USD", "refueling_cost": 172.49, "starting_fuel_price_per_gallon": 3.356, "starting_fuel_cost": 167.78, "total_fuel_cost": 340.27},
  "fuel_stops": [{"stop_number": 1, "name": "HUCKS FOOD & FUEL #379", "city": "Marion", "state": "IL", "route_mile": 316.6, "price_per_gallon": 2.999, "gallons_purchased": 29.41, "cost": 88.19, "location_accuracy": "city"}],
  "map_url": "http://127.0.0.1:8000/routes/<plan id>/map/",
  "external_api_calls": 1
}
```

Open `map_url` in a browser for the map. It draws the stored plan, so it makes no routing request. Plans expire after 7 days; posting the same request again restores the same URL.

Errors always have the form `{"error": {"code", "message", "details"}}`:

| Status | Codes |
| --- | --- |
| 400 | `validation_error`, `parse_error`, `same_location` |
| 422 | `location_not_found`, `location_outside_usa`, `route_not_found`, `route_too_long`, `no_feasible_fuel_plan` |
| 502 | `routing_unavailable`, `routing_auth_failed` |
| 503 | `routing_not_configured`, `routing_rate_limited`, `dataset_not_loaded` |
| 504 | `routing_timeout` |

`postman_collection.json` contains these requests ready to import.

## External calls

| Request | Calls |
| --- | --- |
| Both inputs are "City, ST" | 1 (directions) |
| Street addresses or other text | up to 3 (two concurrent geocodes, then directions) |
| Repeated request | 0 |

"City, ST" inputs resolve from a local gazetteer. Geocodes are cached for 30 days, and routes and plans for 7, in a SQLite table. New prices trigger a new plan from the cached route.

## Architecture

| Module | Responsibility |
| --- | --- |
| `routes/views.py`, `serializers.py`, `exceptions.py` | HTTP, validation, structured errors |
| `routes/services/planner.py` | Coordinates one request and builds the response |
| `routes/services/locations.py`, `places.py` | Local city lookup, concurrent geocoding |
| `routes/services/ors.py` | OpenRouteService client |
| `routes/services/geo.py` | Route simplification, mileposts, corridor search |
| `routes/services/stations.py` | In-process station index, rebuilt when the data changes |
| `routes/services/fuel.py` | Fuel optimizer, free of Django and I/O |

The corridor search queries a Shapely R-tree with the route's segments, then measures the candidates in miles using a projection centred on each station. Stations within 10 miles of the route are considered.

## Fuel optimization

Choosing the cheapest station in each 500-mile window ignores how much to buy and what lies ahead. The optimizer instead uses the structure of an optimal plan. When driving from stop *i* to the next stop *j*:

- if *j* is cheaper or equal, buy just enough at *i* to reach *j*;
- if *j* is dearer, fill up at *i*.

Anything else can be improved by moving fuel purchases between the two stops. The optimizer runs a forward pass over the stations with these two choices, discarding any state that another can match at no extra cost. Detours use fuel and count against the range.

Each stop also carries a notional $5 penalty (`STOP_PENALTY_USD`), because the pure minimum includes stops such as 0.12 gallons for $0.44. It affects which stops are chosen and is never included in reported costs.

The result is optimal for this model of distances and prices. The tests compare it with an exhaustive search on 300 random cases.

### Cost figures

- `refueling_cost`: money spent at the stops.
- `starting_fuel_cost`: estimated value of the starting fuel used, priced at the median of stations near the route, or of all stations if there are none. The dataset cannot say what that fuel really cost.
- `total_fuel_cost`: the sum of the two, covering all fuel consumed.

## Dataset

`import_fuel_data` is safe to re-run and writes only what changed. From 8,151 rows it:

- skips 620 non-US rows;
- merges the rest into 6,626 stations by OPIS ID, keeping the first name listed;
- prices each station at the **median of its distinct prices**. Many IDs have several prices and nothing shows which is current. The median is deterministic and not swayed by one outlier.

The file has no coordinates, and only 5 of its 6,738 stations have a house-number address; most give a highway exit. Exact geocoding is therefore not practical, so **stations are placed at city level**:

1. `build_gazetteer` combines the US Census 2026 place gazetteer with GeoNames postal data into `data/us_cities.csv`. This file is included, so you only need the command to refresh it.
2. The Census point is used when it lies within 25 miles of the city's postal location. Otherwise the postal location is used, which avoids confusing same-named towns in one state.
3. Each station records its `location_source`. Any station that cannot be matched is reported and left without coordinates. All 6,626 currently match.

## Performance

Measured on a development Mac with Django's test client. Road geometry was real (from the OSRM demo server) and the OpenRouteService call was stubbed, so **provider latency is excluded**.

| Route | Stations near route | New route, median | Repeated, median |
| --- | --- | --- | --- |
| Dallas to Austin, 195 mi | 59 | 3 ms | 0.8 ms |
| Chicago to Houston, 1,087 mi | 178 | 14 ms | 1.3 ms |
| Seattle to Miami, 3,325 mi | 451 | 48 ms | 2.0 ms |
| New York to Los Angeles, 2,795 mi | 453 | 56 ms | 1.9 ms |

The first request in each process also builds the station index and took 43 ms in total.

## Limitations

- A station may be several miles from its plotted city point. Confirm the address before relying on a stop.
- Detours are estimated as twice the straight-line distance from the route to the city point. They are not routed, and the trip duration excludes them.
- The full 500-mile range is used with no reserve, so a plan can arrive at a stop with an empty tank. Combined with approximate locations, a real trip needs a safety margin.
- Routes use the `driving-car` profile, without truck restrictions.
- Prices are a snapshot from the supplied file.
- OpenRouteService limits driving routes to 6,000 km.

## Data credits

US Census Bureau Gazetteer (public domain); [GeoNames](https://www.geonames.org/) postal data (CC BY 4.0); routing by [openrouteservice.org](https://openrouteservice.org/) by HeiGIT; map data © OpenStreetMap contributors.

# Spotter Fuel Route API (Django)

A Django API that takes a start and finish location inside the USA,
returns the driving route as a GeoJSON line with a map link, and works
out the cheapest places to buy fuel along the way for a vehicle with a
500-mile range at 10 miles per gallon.

Built for the Spotter Backend Django Engineer assessment. Django is the
only dependency; external calls use the Python standard library.

## Quick start

Requires Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py import_fuel_stops
python manage.py runserver
```

Then:

```bash
curl http://127.0.0.1:8000/api/health/

curl -X POST http://127.0.0.1:8000/api/route/ \
  -H "Content-Type: application/json" \
  -d '{"start": "Los Angeles, CA", "finish": "Chicago, IL"}'
```

Start/finish accept `"City, ST"` names or coordinates
(`"34.0522, -118.2437"` or `{"lat": 34.0522, "lon": -118.2437}`).

Price updates: set `PRICE_UPLOAD_TOKEN` in the environment, then upload a
new OPIS-format price file and every matching stop updates automatically:

```bash
curl -X POST http://127.0.0.1:8000/api/prices/upload/ \
  -H "X-Upload-Token: $PRICE_UPLOAD_TOKEN" \
  -F file=@fuel-prices-for-be-assessment.csv
```

The response reports how many prices changed. Without the token the
endpoint is disabled, so prices cannot be changed by the public.

Run the tests (no network needed, routing is mocked):

```bash
python manage.py test
```

## How it works

Three parts, each with one job:

1. **Data** (`route_api/importer.py`, `import_fuel_stops` command) —
   cleans the supplied fuel CSV once and loads it into SQLite. Request
   handling never touches the CSV.
2. **Routing** (`route_api/routing.py`) — exactly **one** OSRM call per
   route request returns distance, duration and the GeoJSON geometry
   together. Place names are resolved from a local gazetteer first;
   OpenStreetMap Nominatim is called only when the gazetteer misses,
   and never for direct coordinates.
3. **Fuel planning** (`route_api/fuel.py`, `route_api/geo.py`) — pure
   computation, no external calls. Stops within 25 miles of the route
   polyline are projected onto it to get a mile marker (a segment grid
   index keeps this fast on cross-country routes), then a lookahead
   greedy algorithm decides how much to buy at each stop.

### The fuel algorithm

Tank size follows from the brief: 500 miles / 10 mpg = 50 gallons.
The vehicle is assumed to start with a full tank (stated in every
response). At each candidate stop the algorithm looks ahead one tank's
range for the first cheaper stop:

- cheaper stop ahead → buy only enough to reach it;
- no cheaper stop ahead but destination reachable → buy exactly
  enough to finish;
- otherwise → fill the tank.

This is the classic minimum-cost strategy for this problem shape.
Routes of 500 miles or less need no stops. If any leg of a longer
route has no stop within range, the API returns `422` with the gap
instead of inventing a plan.

### The data problem, and how it is solved

The supplied CSV (8,151 rows) has **no coordinates** — only city and
state. Coordinates are resolved once, at build time, in two stages:

1. **GeoNames** — city/state combos are matched offline against the
   GeoNames US populated-places dataset
   (`scripts/build_city_coordinates.py`, handling `St.`/`Saint`,
   `Ft.`/`Fort` etc.).
2. **Nominatim** — combos the dataset misses are resolved through
   OpenStreetMap at build time only, rate-limited to ~1 request/second,
   with the result verified to be in the US and in the expected state.

Only the matched subset is committed as `data/city_coordinates.csv`
(with a `source` column), so `import_fuel_stops` works fully offline
and no geocoding happens at request time.

Import results on the supplied file:

```
raw CSV rows:              8151
Canada/non-US excluded:    620
duplicate IDs merged:      905 (lowest price kept)
unique US stops:           6626
geocoded via GeoNames:     6515
geocoded via Nominatim:    97
unmatched stops:           14 (8 city/state combos)
active stops in database:  6612 (99.8% of unique US stops)
```

Duplicate rows for one truckstop ID carry different rack prices; the
lowest is kept, on the assumption that is what a driver would pay.
This is documented here rather than hidden.

## Example

`POST /api/route/` with Los Angeles, CA → Chicago, IL (real output,
geometry trimmed):

```json
{
  "start": {"label": "Los Angeles, CA", "lat": 34.0536923, "lon": -118.2427676, "source": "nominatim"},
  "finish": {"label": "Chicago, IL", "lat": 41.85003, "lon": -87.65005, "source": "local_gazetteer"},
  "distanceMiles": 2018.95,
  "durationHours": 35.37,
  "geometry": {"type": "LineString", "coordinates": [[-118.2427, 34.0536], "..."]},
  "mapUrl": "https://www.openstreetmap.org/directions?engine=fossgis_osrm_car&route=...",
  "fuelPlan": {
    "stops": [
      {"stopNumber": 1, "name": "Maverik #674", "city": "North Las Vegas", "state": "NV",
       "pricePerGallon": 3.282, "mileMarker": 271.75, "distanceFromRouteMiles": 0.97,
       "gallonsPurchased": 27.18, "cost": 89.21},
      {"stopNumber": 10, "name": "AKAL TRAVEL CENTER", "city": "Waco", "state": "NE",
       "pricePerGallon": 2.799, "mileMarker": 1457.74, "distanceFromRouteMiles": 5.19,
       "gallonsPurchased": 50.0, "cost": 139.95}
    ],
    "corridorStopsCount": 372,
    "totalGallonsConsumed": 201.9,
    "totalGallonsPurchased": 151.9,
    "totalFuelCost": 460.06,
    "estimatedConsumedFuelCost": 630.57,
    "averageCorridorPricePerGallon": 3.41
  },
  "routingMeta": {"osrmCalls": 1, "nominatimCalls": 1, "responseTimeMs": 3340}
}
```

The full plan for this route buys at 11 stops. Several are small
top-ups in areas where prices step down gradually — that is the
lookahead algorithm doing exactly what it should: buy the minimum
until the cheaper stop. A short route (San Francisco, CA →
Los Angeles, CA, 380.22 miles) correctly returns no stops, 38.02
gallons consumed and $0 purchased en route.

Errors are JSON: `400` for invalid input, `422` for an unreachable
fuel gap, `502` when the routing service fails.

## Assumptions and limitations

- **Starts with a full tank.** `totalFuelCost` is fuel purchased en
  route; `totalGallonsConsumed` and `estimatedConsumedFuelCost`
  (purchases plus the starting tank valued at the corridor average
  price) are reported alongside so either reading can be audited.
- **City-center coordinates.** Stop positions are city-level, so a
  stop can sit several miles from its actual highway exit.
  `distanceFromRouteMiles` is reported per stop, and detour fuel/time
  is not priced into the plan.
- **Dataset coverage is uneven.** The supplied file contains only 8
  California stops, for example, so some corridors are sparse through
  no fault of the algorithm. 14 stops (8 city/state combos, mostly
  name-spacing variants like "Mc Calla, AL") could not be geocoded
  and are excluded, counted in the import output.
- OSRM's public demo server is used for routing; a production version
  would self-host OSRM or use a contracted routing provider, and cache
  route responses.

## Project layout

```
config/                 settings and URLs
route_api/
  views.py              endpoints: input in, JSON out
  routing.py            OSRM (1 call) + Nominatim fallback
  fuel.py               optimal fuel algorithm, no external calls
  geo.py                projection + corridor selection
  importer.py           CSV cleaning, dedupe, geocode attachment
  models.py             FuelStop
  management/commands/import_fuel_stops.py
  tests/                algorithm, geo, importer and API tests
data/                   supplied fuel CSV + built city coordinates
scripts/build_city_coordinates.py   rebuilds the coordinates file
```

## Attribution

City coordinates derived from [GeoNames](https://www.geonames.org)
(CC BY 4.0) and [OpenStreetMap](https://www.openstreetmap.org/copyright)
contributors (ODbL). Routing by [OSRM](https://project-osrm.org).

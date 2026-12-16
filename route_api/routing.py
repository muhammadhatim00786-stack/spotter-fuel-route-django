"""External calls, kept to the minimum the assessment asks for.

- OSRM (router.project-osrm.org): exactly ONE call per route request,
  returning distance, duration and the GeoJSON line in a single response.
- Nominatim (OpenStreetMap): only to resolve a place name that the local
  city gazetteer (data/city_coordinates.csv, built at import time) does
  not know. Direct coordinates need no geocoder call at all.

Stdlib urllib only, so Django is the project's single dependency.
"""

import csv
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache

from django.conf import settings

from .geo import (
    is_point_in_contiguous_us,
    normalize_city_name,
    normalize_state_token,
)

USER_AGENT = "spotter-fuel-route-assessment/1.0 (Django; contact via GitHub repo)"
OSRM_BASE = "https://router.project-osrm.org/route/v1/driving"
NOMINATIM_BASE = "https://nominatim.openstreetmap.org/search"
METERS_PER_MILE = 1609.344

_last_nominatim_call = 0.0


class ValidationError(Exception):
    status_code = 400


class UpstreamError(Exception):
    status_code = 502


def _get_json(url, timeout=15):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise UpstreamError(f"Upstream service request failed: {exc}") from exc


# Major US cities that may not appear in the fuel-stop city list, so
# search suggestions and local resolution cover the obvious places.
MAJOR_CITIES = [
    ("New York", "NY", 40.7128, -74.0060), ("Los Angeles", "CA", 34.0522, -118.2437),
    ("Chicago", "IL", 41.8781, -87.6298), ("Houston", "TX", 29.7604, -95.3698),
    ("Phoenix", "AZ", 33.4484, -112.0740), ("Philadelphia", "PA", 39.9526, -75.1652),
    ("San Antonio", "TX", 29.4241, -98.4936), ("San Diego", "CA", 32.7157, -117.1611),
    ("Dallas", "TX", 32.7767, -96.7970), ("Austin", "TX", 30.2672, -97.7431),
    ("Jacksonville", "FL", 30.3322, -81.6557), ("Fort Worth", "TX", 32.7555, -97.3308),
    ("Columbus", "OH", 39.9612, -82.9988), ("Charlotte", "NC", 35.2271, -80.8431),
    ("San Francisco", "CA", 37.7749, -122.4194), ("Indianapolis", "IN", 39.7684, -86.1581),
    ("Seattle", "WA", 47.6062, -122.3321), ("Denver", "CO", 39.7392, -104.9903),
    ("Boston", "MA", 42.3601, -71.0589), ("Nashville", "TN", 36.1627, -86.7816),
    ("Las Vegas", "NV", 36.1699, -115.1398), ("Portland", "OR", 45.5152, -122.6784),
    ("Detroit", "MI", 42.3314, -83.0458), ("Memphis", "TN", 35.1495, -90.0490),
    ("Milwaukee", "WI", 43.0389, -87.9065), ("Baltimore", "MD", 39.2904, -76.6122),
    ("Albuquerque", "NM", 35.0844, -106.6504), ("Atlanta", "GA", 33.7490, -84.3880),
    ("Kansas City", "MO", 39.0997, -94.5786), ("Miami", "FL", 25.7617, -80.1918),
    ("Minneapolis", "MN", 44.9778, -93.2650), ("Cleveland", "OH", 41.4993, -81.6944),
    ("Tampa", "FL", 27.9506, -82.4572), ("St. Louis", "MO", 38.6270, -90.1994),
    ("Pittsburgh", "PA", 40.4406, -79.9959), ("Sacramento", "CA", 38.5816, -121.4944),
    ("Salt Lake City", "UT", 40.7608, -111.8910), ("Orlando", "FL", 28.5383, -81.3792),
    ("Cincinnati", "OH", 39.1031, -84.5120), ("New Orleans", "LA", 29.9511, -90.0715),
    ("Oklahoma City", "OK", 35.4676, -97.5164), ("Raleigh", "NC", 35.7796, -78.6382),
    ("Richmond", "VA", 37.5407, -77.4360), ("Buffalo", "NY", 42.8864, -78.8784),
    ("Boise", "ID", 43.6150, -116.2023), ("Fargo", "ND", 46.8772, -96.7898),
    ("Sioux Falls", "SD", 43.5460, -96.7313), ("Billings", "MT", 45.7833, -108.5007),
    ("Cheyenne", "WY", 41.1400, -104.8202), ("Little Rock", "AR", 34.7465, -92.2896),
    ("Jackson", "MS", 32.2988, -90.1848), ("Birmingham", "AL", 33.5207, -86.8025),
    ("Louisville", "KY", 38.2527, -85.7585), ("Charleston", "WV", 38.3498, -81.6326),
    ("Des Moines", "IA", 41.5868, -93.6250), ("Omaha", "NE", 41.2565, -95.9345),
    ("Wichita", "KS", 37.6872, -97.3301), ("Tulsa", "OK", 36.1540, -95.9928),
    ("El Paso", "TX", 31.7619, -106.4850), ("Tucson", "AZ", 32.2226, -110.9747),
    ("Fresno", "CA", 36.7378, -119.7871), ("Spokane", "WA", 47.6588, -117.4260),
]


@lru_cache(maxsize=1)
def _local_gazetteer():
    """(normalized city, state) -> (city, state, lat, lon) from shipped CSV."""
    gazetteer = {}
    path = settings.CITY_COORDINATES_PATH
    if path.exists():
        with open(path, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                key = (normalize_city_name(row["city"]), row["state"].upper())
                gazetteer.setdefault(
                    key,
                    (row["city"], row["state"].upper(),
                     float(row["lat"]), float(row["lon"])),
                )
    for city, state, lat, lon in MAJOR_CITIES:
        gazetteer.setdefault(
            (normalize_city_name(city), state), (city, state, lat, lon)
        )
    return gazetteer


def suggest_places(query, limit=8):
    """Autocomplete suggestions: 'City, ST' labels matching the typed text.

    Prefix matches first, major cities before small ones, so typing
    'los' offers Los Angeles, CA without needing the exact name.
    """
    text = normalize_city_name((query or "").split(",")[0])
    if len(text) < 2:
        return []
    major = {(normalize_city_name(c), s) for c, s, _, _ in MAJOR_CITIES}
    prefix, contains = [], []
    for (norm_city, state), (city, st, lat, lon) in _local_gazetteer().items():
        if norm_city.startswith(text):
            prefix.append((city, st, lat, lon))
        elif text in norm_city:
            contains.append((city, st, lat, lon))

    def rank(item):
        city, st, _, _ = item
        return (0 if (normalize_city_name(city), st) in major else 1, city, st)

    results = sorted(prefix, key=rank) + sorted(contains, key=rank)
    return [
        {"label": f"{city}, {st}", "city": city, "state": st, "lat": lat, "lon": lon}
        for city, st, lat, lon in results[:limit]
    ]


def _parse_coordinates(raw):
    if isinstance(raw, dict):
        try:
            lat = float(raw["lat"])
            lon = float(raw.get("lon", raw.get("lng")))
            return lat, lon
        except (KeyError, TypeError, ValueError):
            return None
    if isinstance(raw, str):
        match = re.match(
            r"^\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*$", raw
        )
        if match:
            return float(match.group(1)), float(match.group(2))
    return None


def _nominatim_lookup(city, state):
    """One rate-limited Nominatim search; verifies US + state match."""
    global _last_nominatim_call
    wait = 1.05 - (time.monotonic() - _last_nominatim_call)
    if wait > 0:
        time.sleep(wait)
    query = urllib.parse.urlencode({
        "city": city,
        "state": state,
        "country": "USA",
        "format": "jsonv2",
        "limit": 5,
        "addressdetails": 1,
    })
    _last_nominatim_call = time.monotonic()
    results = _get_json(f"{NOMINATIM_BASE}?{query}")
    for result in results or []:
        address = result.get("address", {})
        if address.get("country_code") != "us":
            continue
        result_state = normalize_state_token(address.get("state", ""))
        if state and result_state != state:
            continue
        lat, lon = float(result["lat"]), float(result["lon"])
        if is_point_in_contiguous_us(lat, lon):
            return lat, lon
    return None


def resolve_location(raw, role):
    """Returns (location dict, nominatim_calls_made)."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise ValidationError(
            f"Missing {role} location. Provide a US city & state "
            f'(e.g. "Los Angeles, CA") or coordinates ("34.0522, -118.2437").'
        )

    coords = _parse_coordinates(raw)
    if coords:
        lat, lon = coords
        if not is_point_in_contiguous_us(lat, lon):
            raise ValidationError(
                f"{role.capitalize()} coordinates ({lat}, {lon}) are outside "
                "the contiguous United States driving network."
            )
        label = f"{lat:.4f}, {lon:.4f}"
        return {
            "input": raw if isinstance(raw, str) else label,
            "label": label, "lat": lat, "lon": lon,
            "source": "direct_coordinates",
        }, 0

    if not isinstance(raw, str):
        raise ValidationError(
            f"Invalid {role} format. Expected a city/state string or "
            "{lat, lon} coordinates."
        )

    parts = [p.strip() for p in raw.split(",") if p.strip()]
    city = parts[0] if parts else ""
    state = normalize_state_token(parts[1]) if len(parts) > 1 else None
    if len(parts) > 1 and state is None:
        raise ValidationError(
            f'Unrecognized US state "{parts[1]}" for {role} location '
            f'"{raw.strip()}". Use a valid 2-letter US state code '
            '(e.g. "Chicago, IL").'
        )

    gazetteer = _local_gazetteer()
    norm_city = normalize_city_name(city)
    if state:
        hit = gazetteer.get((norm_city, state))
        if hit:
            name, st, lat, lon = hit
            return {
                "input": raw.strip(), "label": f"{name}, {st}",
                "lat": lat, "lon": lon, "source": "local_gazetteer",
            }, 0
    else:
        matches = [v for (c, _), v in gazetteer.items() if c == norm_city]
        if len(matches) == 1:
            name, st, lat, lon = matches[0]
            return {
                "input": raw.strip(), "label": f"{name}, {st}",
                "lat": lat, "lon": lon, "source": "local_gazetteer",
            }, 0
        if len(matches) > 1:
            options = " or ".join(f"{m[0]}, {m[1]}" for m in matches[:5])
            raise ValidationError(
                f'Multiple US cities match "{raw.strip()}" ({options}). '
                "Please include the 2-letter state abbreviation."
            )

    # Local gazetteer missed: one Nominatim call, verified before use.
    found = _nominatim_lookup(city, state or "")
    if not found:
        raise ValidationError(
            f'Could not find {role} location "{raw.strip()}" in the United '
            'States. Check the spelling and include the state, '
            'e.g. "Chicago, IL".'
        )
    lat, lon = found
    label = f"{city}, {state}" if state else city
    return {
        "input": raw.strip(), "label": label, "lat": lat, "lon": lon,
        "source": "nominatim",
    }, 1


def fetch_route(start, finish):
    """Exactly one OSRM call. Returns distance/duration/geometry."""
    coords = (
        f"{start['lon']},{start['lat']};{finish['lon']},{finish['lat']}"
    )
    url = (
        f"{OSRM_BASE}/{coords}"
        "?overview=full&geometries=geojson&steps=false"
    )
    payload = _get_json(url, timeout=20)
    if payload.get("code") != "Ok" or not payload.get("routes"):
        raise UpstreamError(
            f"Routing service could not find a driving route "
            f"({payload.get('code', 'unknown error')})."
        )
    route = payload["routes"][0]
    return {
        "distance_miles": route["distance"] / METERS_PER_MILE,
        "duration_seconds": route["duration"],
        "geometry": route["geometry"],  # GeoJSON LineString [lon, lat]
    }

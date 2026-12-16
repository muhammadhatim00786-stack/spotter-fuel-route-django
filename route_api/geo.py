"""Geometry helpers: distances, route projection, corridor selection.

Pure Python, no external calls. Ported from the tested TypeScript
prototype logic, with a bounding-box prefilter so projecting ~7k real
stops onto a long route stays fast.
"""

import math
import re
from dataclasses import dataclass

EARTH_RADIUS_MILES = 3958.7613

US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI",
    "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN",
    "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH",
    "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA",
    "WV", "WI", "WY",
}

CANADA_PROVINCE_CODES = {
    "AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT",
}

STATE_NAME_TO_ABBR = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT",
    "delaware": "DE", "district of columbia": "DC", "florida": "FL",
    "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY",
    "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH",
    "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH",
    "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
    "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY",
}


@dataclass
class CorridorStop:
    id: str
    name: str
    address: str
    city: str
    state: str
    price_per_gallon: float
    lat: float
    lon: float
    geocode_source: str
    mile_marker: float
    distance_from_route_miles: float


def normalize_city_name(city: str) -> str:
    """Lowercase, strip punctuation, expand St./Ft./Mt. abbreviations."""
    text = city.strip().lower().replace(".", "").replace("'", "")
    text = re.sub(r"\bst\b", "saint", text)
    text = re.sub(r"\bft\b", "fort", text)
    text = re.sub(r"\bmt\b", "mount", text)
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_state_token(raw: str):
    cleaned = raw.strip().lower()
    if len(cleaned) == 2 and cleaned.upper() in US_STATE_CODES:
        return cleaned.upper()
    return STATE_NAME_TO_ABBR.get(cleaned)


def is_point_in_contiguous_us(lat: float, lon: float) -> bool:
    return 24.3 <= lat <= 49.6 and -125.0 <= lon <= -66.5


def haversine_miles(lat1, lon1, lat2, lon2) -> float:
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lon / 2) ** 2
    )
    return EARTH_RADIUS_MILES * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def cumulative_miles(coords):
    """coords: list of [lon, lat]. Returns cumulative distance per vertex."""
    if not coords:
        return []
    out = [0.0]
    for i in range(1, len(coords)):
        lon1, lat1 = coords[i - 1]
        lon2, lat2 = coords[i]
        out.append(out[-1] + haversine_miles(lat1, lon1, lat2, lon2))
    return out


def _project_onto_segment(p_lat, p_lon, a_lat, a_lon, b_lat, b_lon):
    """Local equirectangular projection; returns (distance_miles, t)."""
    mean_lat_rad = math.radians((a_lat + b_lat) / 2)
    miles_per_deg_lat = 69.0
    miles_per_deg_lon = 69.0 * math.cos(mean_lat_rad)
    bx = (b_lon - a_lon) * miles_per_deg_lon
    by = (b_lat - a_lat) * miles_per_deg_lat
    px = (p_lon - a_lon) * miles_per_deg_lon
    py = (p_lat - a_lat) * miles_per_deg_lat
    len_sq = bx * bx + by * by
    if len_sq < 1e-12:
        return haversine_miles(p_lat, p_lon, a_lat, a_lon), 0.0
    t = max(0.0, min(1.0, (px * bx + py * by) / len_sq))
    proj_lat = a_lat + t * (b_lat - a_lat)
    proj_lon = a_lon + t * (b_lon - a_lon)
    return haversine_miles(p_lat, p_lon, proj_lat, proj_lon), t


def project_stop_onto_route(stop_lat, stop_lon, coords, cumulative):
    """Closest distance to the polyline and projected mile marker."""
    if not coords:
        return math.inf, 0.0
    if len(coords) == 1:
        lon, lat = coords[0]
        return haversine_miles(stop_lat, stop_lon, lat, lon), 0.0

    best_distance = math.inf
    best_mile = 0.0
    for i in range(len(coords) - 1):
        a_lon, a_lat = coords[i]
        b_lon, b_lat = coords[i + 1]
        # Cheap segment bounding check (~40 mi) before any trig.
        if (
            stop_lat < min(a_lat, b_lat) - 0.6
            or stop_lat > max(a_lat, b_lat) + 0.6
            or stop_lon < min(a_lon, b_lon) - 0.8
            or stop_lon > max(a_lon, b_lon) + 0.8
        ):
            continue
        distance, t = _project_onto_segment(
            stop_lat, stop_lon, a_lat, a_lon, b_lat, b_lon
        )
        if distance < best_distance:
            best_distance = distance
            best_mile = cumulative[i] + t * (cumulative[i + 1] - cumulative[i])

    if best_distance == math.inf:
        # Very long single segments can fall outside the coarse filter.
        for i in range(len(coords) - 1):
            a_lon, a_lat = coords[i]
            b_lon, b_lat = coords[i + 1]
            distance, t = _project_onto_segment(
                stop_lat, stop_lon, a_lat, a_lon, b_lat, b_lon
            )
            if distance < best_distance:
                best_distance = distance
                best_mile = cumulative[i] + t * (cumulative[i + 1] - cumulative[i])

    return best_distance, best_mile


def select_corridor_stops(coords, stops, max_distance_miles=25.0,
                          official_total_miles=None):
    """Stops within max_distance_miles of the route, sorted by mile marker.

    `stops` are objects/dicts with lat/lon and descriptive fields (Django
    FuelStop instances work). A route bounding box prefilter runs before
    any projection, so most of the ~7k stops are rejected cheaply.
    """
    if len(coords) < 2:
        return []
    cumulative = cumulative_miles(coords)
    poly_total = cumulative[-1] or 1.0
    scale = (official_total_miles / poly_total) if official_total_miles else 1.0

    lats = [c[1] for c in coords]
    lons = [c[0] for c in coords]
    margin = max_distance_miles / 45.0
    min_lat, max_lat = min(lats) - margin, max(lats) + margin
    min_lon, max_lon = min(lons) - margin * 1.4, max(lons) + margin * 1.4

    # Segment grid index: bucket each route segment into the lat/lon cells
    # its bounding box touches, so a stop only projects onto nearby
    # segments instead of scanning a 10k+ vertex polyline. Without this,
    # a cross-country route takes over a minute in pure Python.
    cell_lat, cell_lon = 0.5, 0.7
    grid = {}
    for i in range(len(coords) - 1):
        a_lon, a_lat = coords[i]
        b_lon, b_lat = coords[i + 1]
        lat_cells = range(int(min(a_lat, b_lat) // cell_lat),
                          int(max(a_lat, b_lat) // cell_lat) + 1)
        lon_cells = range(int(min(a_lon, b_lon) // cell_lon),
                          int(max(a_lon, b_lon) // cell_lon) + 1)
        for la in lat_cells:
            for lo in lon_cells:
                grid.setdefault((la, lo), []).append(i)

    def project_with_grid(stop_lat, stop_lon):
        base_la = int(stop_lat // cell_lat)
        base_lo = int(stop_lon // cell_lon)
        best_distance, best_mile = math.inf, 0.0
        seen = set()
        # 25 mi corridor fits inside the neighbouring cells at these sizes.
        for la in (base_la - 1, base_la, base_la + 1):
            for lo in (base_lo - 1, base_lo, base_lo + 1):
                for i in grid.get((la, lo), []):
                    if i in seen:
                        continue
                    seen.add(i)
                    a_lon, a_lat = coords[i]
                    b_lon, b_lat = coords[i + 1]
                    distance, t = _project_onto_segment(
                        stop_lat, stop_lon, a_lat, a_lon, b_lat, b_lon)
                    if distance < best_distance:
                        best_distance = distance
                        best_mile = cumulative[i] + t * (
                            cumulative[i + 1] - cumulative[i])
        return best_distance, best_mile

    corridor = []
    for stop in stops:
        lat = stop.lat if not isinstance(stop, dict) else stop["lat"]
        lon = stop.lon if not isinstance(stop, dict) else stop["lon"]
        if lat < min_lat or lat > max_lat or lon < min_lon or lon > max_lon:
            continue
        distance, mile = project_with_grid(lat, lon)
        if distance <= max_distance_miles:
            get = (lambda k: stop[k]) if isinstance(stop, dict) else (
                lambda k: getattr(stop, k)
            )
            corridor.append(
                CorridorStop(
                    id=str(get("truckstop_id") if not isinstance(stop, dict)
                           else stop.get("id", "")),
                    name=get("name"),
                    address=get("address"),
                    city=get("city"),
                    state=get("state"),
                    price_per_gallon=float(get("price_per_gallon")),
                    lat=lat,
                    lon=lon,
                    geocode_source=get("geocode_source"),
                    mile_marker=round(mile * scale, 2),
                    distance_from_route_miles=round(distance, 2),
                )
            )
    corridor.sort(key=lambda s: (s.mile_marker, s.price_per_gallon))
    return corridor

"""Fuel-stop import pipeline: clean, dedupe, geocode, count honestly.

Stages:
1. Drop Canadian / non-US rows (routes are US-only).
2. Dedupe by OPIS Truckstop ID, keeping the lowest retail price.
   Assumption, documented in the README: duplicate rows for one stop
   carry different rack prices; the cheapest is what a driver would pay.
3. Geocode by city+state from the shipped coordinates file, whose rows
   carry a source column: `geonames` (matched offline against the
   GeoNames US populated-places dataset) or `nominatim` (resolved once
   at build time through OpenStreetMap and cached in the same file).
   Import itself makes no network calls unless --fetch-missing is given.
"""

import csv

from .geo import (
    CANADA_PROVINCE_CODES,
    US_STATE_CODES,
    is_point_in_contiguous_us,
    normalize_city_name,
)


def load_city_coordinates(path):
    """(normalized city, state) -> dict(lat, lon, source, city, state)."""
    coords = {}
    if not path.exists():
        return coords
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            key = (normalize_city_name(row["city"]), row["state"].upper())
            coords.setdefault(key, {
                "city": row["city"],
                "state": row["state"].upper(),
                "lat": float(row["lat"]),
                "lon": float(row["lon"]),
                "source": row.get("source", "geonames"),
            })
    return coords


def clean_rows(raw_rows):
    """Filter Canada/non-US, dedupe by truckstop ID keeping lowest price."""
    stats = {"canada_excluded": 0, "duplicates_merged": 0, "invalid": 0}
    by_id = {}
    for row in raw_rows:
        state = (row.get("State") or "").strip().upper()
        if state in CANADA_PROVINCE_CODES or state not in US_STATE_CODES:
            stats["canada_excluded"] += 1
            continue
        try:
            price = float(row["Retail Price"])
        except (KeyError, TypeError, ValueError):
            stats["invalid"] += 1
            continue
        if price <= 0:
            stats["invalid"] += 1
            continue
        stop_id = (row.get("OPIS Truckstop ID") or "").strip()
        record = {
            "truckstop_id": stop_id,
            "name": (row.get("Truckstop Name") or "").strip(),
            "address": (row.get("Address") or "").strip(),
            "city": (row.get("City") or "").strip(),
            "state": state,
            "rack_id": (row.get("Rack ID") or "").strip(),
            "price_per_gallon": price,
        }
        existing = by_id.get(stop_id)
        if existing:
            stats["duplicates_merged"] += 1
            if price < existing["price_per_gallon"]:
                by_id[stop_id] = record
        else:
            by_id[stop_id] = record
    return list(by_id.values()), stats


def attach_coordinates(records, city_coordinates):
    """Split records into geocoded stops and unmatched city-state combos."""
    stops = []
    unmatched = {}
    matched = {"geonames": 0, "nominatim": 0}
    for record in records:
        key = (normalize_city_name(record["city"]), record["state"])
        hit = city_coordinates.get(key)
        if hit and is_point_in_contiguous_us(hit["lat"], hit["lon"]):
            source = hit["source"] if hit["source"] in matched else "geonames"
            matched[source] += 1
            stops.append({
                **record,
                "lat": hit["lat"],
                "lon": hit["lon"],
                "geocode_source": source,
            })
        else:
            unmatched.setdefault(key, (record["city"], record["state"]))
    return stops, unmatched, matched


def run_import(csv_path, coordinates_path):
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        raw_rows = list(csv.DictReader(fh))
    records, clean_stats = clean_rows(raw_rows)
    city_coordinates = load_city_coordinates(coordinates_path)
    stops, unmatched, matched = attach_coordinates(records, city_coordinates)
    stats = {
        "raw_rows": len(raw_rows),
        "canada_excluded": clean_stats["canada_excluded"],
        "duplicates_merged": clean_stats["duplicates_merged"],
        "invalid_rows": clean_stats["invalid"],
        "unique_us_stops": len(records),
        "matched_geonames": matched["geonames"],
        "matched_nominatim": matched["nominatim"],
        "unmatched_stops": len(records) - len(stops),
        "unmatched_city_state_combos": len(unmatched),
        "active_stops": len(stops),
    }
    return stops, unmatched, stats

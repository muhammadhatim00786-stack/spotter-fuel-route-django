#!/usr/bin/env python
"""Build data/city_coordinates.csv for the fuel CSV's city/state combos.

Stage 1 (offline): match against the GeoNames US populated-places dump
(download US.zip from https://download.geonames.org/export/dump/ and pass
the extracted US.txt). Only the matched subset is written, so the repo
stays small and import works offline.

Stage 2 (optional, --nominatim): resolve the remaining combos through
OpenStreetMap Nominatim at build time only, max ~1 request/second, with
US + state verification. Results are cached into the same CSV with
source=nominatim, so this never runs at request time.

Usage:
  python scripts/build_city_coordinates.py /path/to/US.txt
  python scripts/build_city_coordinates.py /path/to/US.txt --nominatim --limit 200
"""

import argparse
import csv
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Import the pure helpers without configuring Django.
import importlib.util

_geo_spec = importlib.util.spec_from_file_location(
    "geo", Path(__file__).resolve().parent.parent / "route_api" / "geo.py"
)
geo = importlib.util.module_from_spec(_geo_spec)
_geo_spec.loader.exec_module(geo)

BASE = Path(__file__).resolve().parent.parent
FUEL_CSV = BASE / "data" / "fuel-prices-for-be-assessment.csv"
OUT_CSV = BASE / "data" / "city_coordinates.csv"
USER_AGENT = "spotter-fuel-route-assessment/1.0 (build-time geocoding)"


def needed_combos():
    combos = {}
    with open(FUEL_CSV, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            state = row["State"].strip().upper()
            if state not in geo.US_STATE_CODES:
                continue
            city = row["City"].strip()
            combos.setdefault((geo.normalize_city_name(city), state), (city, state))
    return combos


def load_existing():
    existing = {}
    if OUT_CSV.exists():
        with open(OUT_CSV, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                key = (geo.normalize_city_name(row["city"]), row["state"].upper())
                existing[key] = row
    return existing


def match_geonames(us_txt, combos):
    """Best populated place per (normalized city, state): highest population."""
    wanted = set(combos)
    best = {}
    with open(us_txt, encoding="utf-8") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 15 or parts[6] != "P":
                continue
            state = parts[10].strip().upper()
            if state not in geo.US_STATE_CODES:
                continue
            try:
                lat, lon = float(parts[4]), float(parts[5])
                population = int(parts[14] or 0)
            except ValueError:
                continue
            if not geo.is_point_in_contiguous_us(lat, lon):
                continue
            names = {parts[1], parts[2]}
            for name in names:
                key = (geo.normalize_city_name(name), state)
                if key in wanted:
                    current = best.get(key)
                    if current is None or population > current[0]:
                        best[key] = (population, lat, lon)
    # Second pass over alternate names for whatever is still missing.
    missing = wanted - set(best)
    if missing:
        with open(us_txt, encoding="utf-8") as fh:
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 15 or parts[6] != "P" or not parts[3]:
                    continue
                state = parts[10].strip().upper()
                try:
                    lat, lon = float(parts[4]), float(parts[5])
                    population = int(parts[14] or 0)
                except ValueError:
                    continue
                if not geo.is_point_in_contiguous_us(lat, lon):
                    continue
                for alt in parts[3].split(","):
                    key = (geo.normalize_city_name(alt), state)
                    if key in missing:
                        current = best.get(key)
                        if current is None or population > current[0]:
                            best[key] = (population, lat, lon)
    return best


def nominatim_lookup(city, state):
    query = urllib.parse.urlencode({
        "city": city, "state": state, "country": "USA",
        "format": "jsonv2", "limit": 5, "addressdetails": 1,
    })
    request = urllib.request.Request(
        f"https://nominatim.openstreetmap.org/search?{query}",
        headers={"User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        results = json.loads(response.read().decode("utf-8"))
    for result in results or []:
        address = result.get("address", {})
        if address.get("country_code") != "us":
            continue
        if geo.normalize_state_token(address.get("state", "")) != state:
            continue
        lat, lon = float(result["lat"]), float(result["lon"])
        if geo.is_point_in_contiguous_us(lat, lon):
            return lat, lon
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("us_txt", help="Path to extracted GeoNames US.txt")
    parser.add_argument("--nominatim", action="store_true",
                        help="Resolve remaining combos via Nominatim (build time)")
    parser.add_argument("--limit", type=int, default=0,
                        help="Max Nominatim lookups this run (0 = all remaining)")
    args = parser.parse_args()

    combos = needed_combos()
    existing = load_existing()
    print(f"needed US city-state combos: {len(combos)}")
    print(f"already cached: {len(existing)}")

    matches = match_geonames(args.us_txt, combos)
    rows = dict(existing)
    geonames_added = 0
    for key, (population, lat, lon) in matches.items():
        if key not in rows:
            city, state = combos[key]
            rows[key] = {"city": city, "state": state, "lat": f"{lat:.5f}",
                         "lon": f"{lon:.5f}", "source": "geonames"}
            geonames_added += 1
    print(f"geonames matched combos: {len(matches)} (new: {geonames_added})")

    missing = [key for key in combos if key not in rows]
    print(f"still missing after geonames: {len(missing)}")

    if args.nominatim and missing:
        todo = missing[: args.limit] if args.limit else missing
        resolved = 0
        for index, key in enumerate(todo, 1):
            city, state = combos[key]
            try:
                found = nominatim_lookup(city, state)
            except Exception as exc:  # keep going, report at the end
                print(f"  [{index}/{len(todo)}] {city}, {state}: error {exc}")
                found = None
            if found:
                rows[key] = {"city": city, "state": state,
                             "lat": f"{found[0]:.5f}", "lon": f"{found[1]:.5f}",
                             "source": "nominatim"}
                resolved += 1
            if index % 25 == 0 or index == len(todo):
                print(f"  nominatim {index}/{len(todo)} tried, {resolved} resolved")
                write_rows(rows)  # checkpoint so progress is never lost
            time.sleep(1.05)
        print(f"nominatim resolved: {resolved}")

    write_rows(rows)
    final_missing = [combos[k] for k in combos if k not in rows]
    print(f"written: {OUT_CSV} ({len(rows)} rows)")
    print(f"coverage: {len(rows)}/{len(combos)} combos "
          f"({100 * len(rows) / len(combos):.1f}%)")
    if final_missing:
        print("unmatched combos:", ", ".join(f"{c}, {s}" for c, s in final_missing[:40]))


def write_rows(rows):
    ordered = sorted(rows.values(), key=lambda r: (r["state"], r["city"]))
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=["city", "state", "lat", "lon", "source"])
        writer.writeheader()
        writer.writerows(ordered)


if __name__ == "__main__":
    main()

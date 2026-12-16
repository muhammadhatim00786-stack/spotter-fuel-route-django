import csv
import io
import json
import os
import time
import urllib.parse

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .fuel import FuelRouteGapError, optimize_fuel_plan
from .geo import select_corridor_stops
from .importer import clean_rows
from .models import FuelStop
from .routing import (
    UpstreamError,
    ValidationError,
    fetch_route,
    resolve_location,
    suggest_places,
)


def index(request):
    """Browser demo page: map, route form and fuel plan, powered by the API."""
    return render(request, "route_api/index.html")


@require_GET
def places(request):
    """Autocomplete suggestions for the start/finish search boxes."""
    return JsonResponse({"suggestions": suggest_places(request.GET.get("q", ""))})


@require_GET
def health(request):
    return JsonResponse({
        "status": "ok",
        "fuelStopsLoaded": FuelStop.objects.count(),
    })


def _error(message, status, **extra):
    return JsonResponse({"error": message, **extra}, status=status)


@csrf_exempt
@require_POST
def route(request):
    started = time.monotonic()
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return _error("Request body must be valid JSON.", 400)
    if not isinstance(body, dict):
        return _error("Request body must be a JSON object.", 400)

    try:
        start, start_calls = resolve_location(body.get("start"), "start")
        finish, finish_calls = resolve_location(body.get("finish"), "finish")
        if (abs(start["lat"] - finish["lat"]) < 1e-6
                and abs(start["lon"] - finish["lon"]) < 1e-6):
            raise ValidationError("Start and finish locations are the same.")
        osrm = fetch_route(start, finish)  # exactly one OSRM call
    except ValidationError as exc:
        return _error(str(exc), 400)
    except UpstreamError as exc:
        return _error(str(exc), 502)

    coords = osrm["geometry"]["coordinates"]
    # Bounding-box prefilter in the database, projection in Python.
    lats = [c[1] for c in coords]
    lons = [c[0] for c in coords]
    margin = 0.6
    stops = FuelStop.objects.filter(
        lat__gte=min(lats) - margin, lat__lte=max(lats) + margin,
        lon__gte=min(lons) - margin * 1.4, lon__lte=max(lons) + margin * 1.4,
    )
    corridor = select_corridor_stops(
        coords, list(stops), official_total_miles=osrm["distance_miles"]
    )

    try:
        plan = optimize_fuel_plan(osrm["distance_miles"], corridor)
    except FuelRouteGapError as exc:
        return _error(str(exc), 422, gap={
            "gapStartMile": exc.gap_start_mile,
            "gapEndMile": exc.gap_end_mile,
            "gapMiles": exc.gap_miles,
        })

    map_query = urllib.parse.urlencode({
        "engine": "fossgis_osrm_car",
        "route": f"{start['lat']},{start['lon']};{finish['lat']},{finish['lon']}",
    })
    duration = osrm["duration_seconds"]
    return JsonResponse({
        "start": start,
        "finish": finish,
        "distanceMiles": round(osrm["distance_miles"], 2),
        "durationSeconds": round(duration),
        "durationHours": round(duration / 3600, 2),
        "geometry": osrm["geometry"],
        "mapUrl": f"https://www.openstreetmap.org/directions?{map_query}",
        "fuelPlan": plan,
        "routingMeta": {
            "osrmCalls": 1,
            "nominatimCalls": start_calls + finish_calls,
            "corridorStopsConsidered": plan["corridorStopsCount"],
            "responseTimeMs": round((time.monotonic() - started) * 1000),
        },
    })



@csrf_exempt
@require_POST
def upload_prices(request):
    """Update fuel prices from an uploaded OPIS-format CSV file.

    Protected by the PRICE_UPLOAD_TOKEN environment variable: the caller
    sends it in the X-Upload-Token header. When the variable is not set
    the endpoint is disabled. Prices update automatically for every
    matching truckstop ID; unknown IDs are reported, not created, so a
    wrong file cannot invent stops.
    """
    expected = os.environ.get("PRICE_UPLOAD_TOKEN")
    if not expected:
        return _error("Price upload is disabled on this server.", 503)
    if request.headers.get("X-Upload-Token") != expected:
        return _error("Invalid upload token.", 403)
    uploaded = request.FILES.get("file")
    if uploaded is None:
        return _error("Attach the price CSV as form field 'file'.", 400)
    try:
        text = uploaded.read().decode("utf-8-sig")
        raw_rows = list(csv.DictReader(io.StringIO(text)))
    except (UnicodeDecodeError, csv.Error) as exc:
        return _error(f"Could not read the CSV file: {exc}", 400)
    records, stats = clean_rows(raw_rows)
    existing = {stop.truckstop_id: stop for stop in FuelStop.objects.all()}
    changed, unchanged, not_found = [], 0, 0
    for record in records:
        stop = existing.get(record["truckstop_id"])
        if stop is None:
            not_found += 1
        elif stop.price_per_gallon != record["price_per_gallon"]:
            stop.price_per_gallon = record["price_per_gallon"]
            changed.append(stop)
        else:
            unchanged += 1
    if changed:
        FuelStop.objects.bulk_update(changed, ["price_per_gallon"])
    return JsonResponse({
        "status": "ok",
        "rowsInFile": len(raw_rows),
        "pricesUpdated": len(changed),
        "pricesUnchanged": unchanged,
        "stopsNotFound": not_found,
        "canadaExcluded": stats["canada_excluded"],
        "duplicatesMerged": stats["duplicates_merged"],
        "fuelStopsLoaded": FuelStop.objects.count(),
    })

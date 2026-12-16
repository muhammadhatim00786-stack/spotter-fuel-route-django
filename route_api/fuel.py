"""Optimal fuel planning: pure computation, no external calls.

Lookahead greedy, ported faithfully from the tested TypeScript prototype:
at each stop, look ahead within one tank's range for the first cheaper
stop. If one exists, buy only enough to reach it. If the destination is
reachable and nothing cheaper is ahead, buy exactly enough to finish.
Otherwise fill the tank. This is the classic minimum-cost strategy for
this problem shape.

Assumption, stated in every response: the vehicle starts with a full
tank. totalFuelCost is what is purchased en route; consumed gallons and
an estimated consumed-fuel cost are reported separately so the numbers
can be audited either way.
"""

MAX_RANGE_MILES = 500.0
MPG = 10.0
TANK_CAPACITY_GALLONS = MAX_RANGE_MILES / MPG  # 50
CORRIDOR_MAX_DISTANCE_MILES = 25.0
FALLBACK_BENCHMARK_PRICE = 3.45


class FuelRouteGapError(Exception):
    def __init__(self, gap_start_mile, gap_end_mile):
        self.gap_start_mile = gap_start_mile
        self.gap_end_mile = gap_end_mile
        self.gap_miles = round(gap_end_mile - gap_start_mile, 1)
        super().__init__(
            f"No fuel stops available within {int(MAX_RANGE_MILES)}-mile "
            f"vehicle range between mile {gap_start_mile:.1f} and mile "
            f"{gap_end_mile:.1f} ({self.gap_miles} mi gap)."
        )


def _round2(v):
    return round(v + 1e-9, 2)


def _round3(v):
    return round(v + 1e-9, 3)


def optimize_fuel_plan(total_miles, corridor_stops):
    if not total_miles or total_miles <= 0:
        raise ValueError("Route distance must be greater than 0 miles.")

    candidates = sorted(
        (s for s in corridor_stops
         if 0.05 < s.mile_marker < total_miles - 0.05),
        key=lambda s: (s.mile_marker, s.price_per_gallon),
    )
    total_gallons_consumed = _round2(total_miles / MPG)
    avg_price = (
        sum(s.price_per_gallon for s in candidates) / len(candidates)
        if candidates else FALLBACK_BENCHMARK_PRICE
    )
    max_price = max((s.price_per_gallon for s in candidates), default=avg_price)

    assumptions = {
        "maxRangeMiles": MAX_RANGE_MILES,
        "mpg": MPG,
        "tankCapacityGallons": TANK_CAPACITY_GALLONS,
        "maxCorridorDetourMiles": CORRIDOR_MAX_DISTANCE_MILES,
        "startsWithFullTank": True,
        "coordinatePrecisionNote": (
            "Stop coordinates are city-center level (GeoNames / OpenStreetMap "
            "geocoding) and may sit several miles from the actual highway "
            "exit; distanceFromRouteMiles is reported per stop."
        ),
    }

    # Short route: one tank is enough, nothing to buy en route.
    if total_miles <= MAX_RANGE_MILES:
        estimated = _round2(total_gallons_consumed * avg_price)
        return {
            "stops": [],
            "corridorStopsCount": len(candidates),
            "totalGallonsConsumed": total_gallons_consumed,
            "totalGallonsPurchased": 0,
            "totalFuelCost": 0,
            "estimatedConsumedFuelCost": estimated,
            "averageCorridorPricePerGallon": _round3(avg_price),
            "effectiveCostPerMile": _round3(estimated / total_miles),
            "savingsVsWorstCorridorPrice": 0,
            "assumptions": assumptions,
            "summaryNote": (
                f"Route is {_round2(total_miles)} miles, within the "
                f"{int(MAX_RANGE_MILES)}-mile single-tank range. No refueling "
                f"stops required; estimated cost of {total_gallons_consumed} "
                f"consumed gallons at corridor average "
                f"(${avg_price:.2f}/gal) is ${estimated:.2f}."
            ),
        }

    # Gap check: every leg must be reachable on one tank.
    if not candidates:
        raise FuelRouteGapError(0, total_miles)
    if candidates[0].mile_marker > MAX_RANGE_MILES:
        raise FuelRouteGapError(0, candidates[0].mile_marker)
    for prev, nxt in zip(candidates, candidates[1:]):
        if nxt.mile_marker - prev.mile_marker > MAX_RANGE_MILES:
            raise FuelRouteGapError(prev.mile_marker, nxt.mile_marker)
    if total_miles - candidates[-1].mile_marker > MAX_RANGE_MILES:
        raise FuelRouteGapError(candidates[-1].mile_marker, total_miles)

    current_mile = 0.0
    tank_gallons = TANK_CAPACITY_GALLONS
    selected = []

    for i, stop in enumerate(candidates):
        tank_gallons -= (stop.mile_marker - current_mile) / MPG
        current_mile = stop.mile_marker
        if -1e-6 < tank_gallons < 0:
            tank_gallons = 0.0
        remaining = total_miles - current_mile

        next_cheaper = None
        for ahead in candidates[i + 1:]:
            if ahead.mile_marker - current_mile > MAX_RANGE_MILES:
                break
            if ahead.price_per_gallon < stop.price_per_gallon:
                next_cheaper = ahead
                break

        if next_cheaper is not None:
            target = (next_cheaper.mile_marker - current_mile) / MPG
        elif remaining <= MAX_RANGE_MILES:
            target = remaining / MPG
        else:
            target = TANK_CAPACITY_GALLONS

        needed = max(0.0, target - tank_gallons)
        if needed > 0.01:
            tank_before = _round2(tank_gallons)
            gallons = _round2(needed)
            cost = _round2(gallons * stop.price_per_gallon)
            tank_gallons += gallons
            selected.append({
                "stopNumber": len(selected) + 1,
                "id": stop.id,
                "name": stop.name,
                "city": stop.city,
                "state": stop.state,
                "address": stop.address,
                "pricePerGallon": _round3(stop.price_per_gallon),
                "mileMarker": _round2(stop.mile_marker),
                "distanceFromRouteMiles": _round2(stop.distance_from_route_miles),
                "gallonsPurchased": gallons,
                "cost": cost,
                "tankBeforeGallons": tank_before,
                "tankAfterGallons": _round2(tank_gallons),
                "lat": stop.lat,
                "lon": stop.lon,
                "geocodeSource": stop.geocode_source,
            })

    total_purchased = _round2(sum(s["gallonsPurchased"] for s in selected))
    total_cost = _round2(sum(s["cost"] for s in selected))
    estimated_consumed = _round2(total_cost + TANK_CAPACITY_GALLONS * avg_price)
    savings = _round2(max(0.0, _round2(total_purchased * max_price) - total_cost))

    return {
        "stops": selected,
        "corridorStopsCount": len(candidates),
        "totalGallonsConsumed": total_gallons_consumed,
        "totalGallonsPurchased": total_purchased,
        "totalFuelCost": total_cost,
        "estimatedConsumedFuelCost": estimated_consumed,
        "averageCorridorPricePerGallon": _round3(avg_price),
        "effectiveCostPerMile": _round3(total_cost / total_miles),
        "savingsVsWorstCorridorPrice": savings,
        "assumptions": assumptions,
        "summaryNote": (
            f"Started with a full {int(TANK_CAPACITY_GALLONS)}-gallon tank "
            f"({int(MAX_RANGE_MILES)} mi). Route consumed "
            f"{total_gallons_consumed} gal total and purchased "
            f"{total_purchased} gal across {len(selected)} optimal "
            f"stop{'s' if len(selected) != 1 else ''} for ${total_cost:.2f}."
        ),
    }

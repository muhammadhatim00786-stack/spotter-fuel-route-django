from django.test import SimpleTestCase

from route_api.fuel import FuelRouteGapError, optimize_fuel_plan
from route_api.geo import CorridorStop


def make_stop(stop_id, mile_marker, price, distance=1.5):
    return CorridorStop(
        id=stop_id, name=f"Stop {stop_id}", address="100 Highway Blvd",
        city="Testville", state="TX", price_per_gallon=price,
        lat=35.0, lon=-100.0, geocode_source="geonames",
        mile_marker=mile_marker, distance_from_route_miles=distance,
    )


class OptimizeFuelPlanTests(SimpleTestCase):
    def test_short_route_no_stops(self):
        plan = optimize_fuel_plan(
            380, [make_stop("A", 150, 3.5), make_stop("B", 300, 3.2)])
        self.assertEqual(plan["stops"], [])
        self.assertEqual(plan["totalGallonsConsumed"], 38)
        self.assertEqual(plan["totalGallonsPurchased"], 0)
        self.assertEqual(plan["totalFuelCost"], 0)
        self.assertGreater(plan["estimatedConsumedFuelCost"], 0)

    def test_skips_expensive_stop_when_cheaper_within_range(self):
        # 800 mi: A mile 150 ($4.50) skipped, B mile 400 ($3.00) buys
        # exactly 30 gal to finish, C mile 650 ($3.40) not needed.
        plan = optimize_fuel_plan(800, [
            make_stop("A", 150, 4.5),
            make_stop("B", 400, 3.0),
            make_stop("C", 650, 3.4),
        ])
        self.assertEqual(len(plan["stops"]), 1)
        self.assertEqual(plan["stops"][0]["id"], "B")
        self.assertEqual(plan["stops"][0]["gallonsPurchased"], 30)
        self.assertEqual(plan["stops"][0]["cost"], 90)
        self.assertEqual(plan["totalGallonsConsumed"], 80)
        self.assertEqual(plan["totalGallonsPurchased"], 30)
        self.assertEqual(plan["totalFuelCost"], 90)

    def test_fill_when_cheapest_partial_when_cheaper_ahead(self):
        # 1200 mi: A mile 150 ($3.00) fills (+15), B mile 450 ($4.50)
        # buys only enough to reach C (+15), C mile 800 ($3.50) buys 40.
        plan = optimize_fuel_plan(1200, [
            make_stop("A", 150, 3.0),
            make_stop("B", 450, 4.5),
            make_stop("C", 800, 3.5),
        ])
        self.assertEqual([s["id"] for s in plan["stops"]], ["A", "B", "C"])
        self.assertEqual([s["gallonsPurchased"] for s in plan["stops"]],
                         [15, 15, 40])
        self.assertEqual(plan["totalGallonsPurchased"], 70)
        self.assertEqual(plan["totalGallonsConsumed"], 120)
        self.assertEqual(plan["totalFuelCost"], 252.5)

    def test_gap_over_range_raises(self):
        with self.assertRaises(FuelRouteGapError) as ctx:
            optimize_fuel_plan(900, [make_stop("A", 200, 3.2),
                                     make_stop("B", 750, 3.1)])
        self.assertEqual(ctx.exception.gap_start_mile, 200)
        self.assertEqual(ctx.exception.gap_end_mile, 750)

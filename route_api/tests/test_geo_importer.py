from django.test import SimpleTestCase

from route_api.geo import (
    is_point_in_contiguous_us,
    normalize_city_name,
    select_corridor_stops,
)
from route_api.importer import attach_coordinates, clean_rows


class GeoTests(SimpleTestCase):
    def test_normalize_city_name(self):
        self.assertEqual(normalize_city_name("St. Louis"), "saint louis")
        self.assertEqual(normalize_city_name("Saint Louis"), "saint louis")
        self.assertEqual(normalize_city_name("Ft. Stockton"), "fort stockton")
        self.assertEqual(normalize_city_name("  Needles "), "needles")

    def test_contiguous_us_bounds(self):
        self.assertTrue(is_point_in_contiguous_us(34.0522, -118.2437))  # LA
        self.assertFalse(is_point_in_contiguous_us(53.5461, -113.4938))  # Edmonton
        self.assertFalse(is_point_in_contiguous_us(51.5074, -0.1278))  # London

    def test_corridor_filters_and_sorts(self):
        coords = [[-102, 35], [-99, 35], [-96, 35]]  # straight east ~338 mi

        def stop(stop_id, lat, lon, price):
            return {
                "id": stop_id, "name": stop_id, "address": "", "city": stop_id,
                "state": "OK", "price_per_gallon": price, "lat": lat,
                "lon": lon, "geocode_source": "geonames",
            }

        selected = select_corridor_stops(coords, [
            stop("far", 36.0, -99, 2.5),    # ~69 mi north: excluded
            stop("east", 35.05, -97, 3.1),
            stop("west", 35.02, -101, 3.0),
        ], max_distance_miles=25)
        self.assertEqual([s.id for s in selected], ["west", "east"])
        self.assertLess(selected[0].mile_marker, selected[1].mile_marker)
        self.assertLess(selected[0].distance_from_route_miles, 5)


class ImporterTests(SimpleTestCase):
    def test_canada_excluded_dedupe_lowest_price_and_sources(self):
        raw = [
            {"OPIS Truckstop ID": "1", "Truckstop Name": "Pilot",
             "Address": "1 Main", "City": "London", "State": "ON",
             "Rack ID": "1", "Retail Price": "4.9"},
            {"OPIS Truckstop ID": "2", "Truckstop Name": "Loves",
             "Address": "2 Hwy", "City": "Amarillo", "State": "TX",
             "Rack ID": "2", "Retail Price": "3.2"},
            {"OPIS Truckstop ID": "2", "Truckstop Name": "Loves",
             "Address": "2 Hwy", "City": "Amarillo", "State": "TX",
             "Rack ID": "3", "Retail Price": "2.95"},
            {"OPIS Truckstop ID": "4", "Truckstop Name": "Plaza",
             "Address": "3 Hwy", "City": "Van Horn", "State": "TX",
             "Rack ID": "4", "Retail Price": "3.12"},
            {"OPIS Truckstop ID": "5", "Truckstop Name": "Ghost",
             "Address": "4 Hwy", "City": "Nowhere", "State": "TX",
             "Rack ID": "5", "Retail Price": "3.0"},
        ]
        records, stats = clean_rows(raw)
        self.assertEqual(stats["canada_excluded"], 1)
        self.assertEqual(stats["duplicates_merged"], 1)
        self.assertEqual(len(records), 3)

        coords = {
            ("amarillo", "TX"): {"city": "Amarillo", "state": "TX",
                                 "lat": 35.222, "lon": -101.8313,
                                 "source": "geonames"},
            ("van horn", "TX"): {"city": "Van Horn", "state": "TX",
                                 "lat": 31.0399, "lon": -104.8308,
                                 "source": "nominatim"},
        }
        stops, unmatched, matched = attach_coordinates(records, coords)
        self.assertEqual(matched, {"geonames": 1, "nominatim": 1})
        self.assertEqual(len(unmatched), 1)
        self.assertEqual(len(stops), 2)
        amarillo = next(s for s in stops if s["city"] == "Amarillo")
        self.assertEqual(amarillo["price_per_gallon"], 2.95)

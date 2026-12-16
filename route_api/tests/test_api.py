import json
from unittest.mock import patch

from django.test import Client, TestCase

from route_api.models import FuelStop


def fake_location(label, lat, lon):
    return {"input": label, "label": label, "lat": lat, "lon": lon,
            "source": "local_gazetteer"}, 0


class ApiTests(TestCase):
    def setUp(self):
        self.client = Client()
        # Stops along a straight-east test route at lat 35.
        for i, (lon, price) in enumerate(
                [(-101, 3.0), (-98, 3.2), (-95, 3.1), (-92, 3.3)]):
            FuelStop.objects.create(
                truckstop_id=str(i), name=f"Stop {i}", address="1 Hwy",
                city="Testville", state="TX", rack_id="1",
                price_per_gallon=price, lat=35.02, lon=lon,
                geocode_source="geonames")

    def post_route(self, payload):
        return self.client.post(
            "/api/route/", data=json.dumps(payload),
            content_type="application/json")

    def test_health(self):
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["fuelStopsLoaded"], 4)

    def test_invalid_input_is_400(self):
        response = self.post_route({"start": "", "finish": "Chicago, IL"})
        self.assertEqual(response.status_code, 400)
        response = self.post_route({"start": "Nowhere, ZZ",
                                    "finish": "Chicago, IL"})
        self.assertEqual(response.status_code, 400)
        response = self.client.post(
            "/api/route/", data="not json", content_type="application/json")
        self.assertEqual(response.status_code, 400)

    @patch("route_api.views.fetch_route")
    @patch("route_api.views.resolve_location")
    def test_short_route_no_stops(self, mock_resolve, mock_fetch):
        mock_resolve.side_effect = [
            fake_location("San Francisco, CA", 37.77, -122.42),
            fake_location("Los Angeles, CA", 34.05, -118.24),
        ]
        mock_fetch.return_value = {
            "distance_miles": 380.0, "duration_seconds": 21600,
            "geometry": {"type": "LineString",
                         "coordinates": [[-122.42, 37.77], [-118.24, 34.05]]},
        }
        response = self.post_route(
            {"start": "San Francisco, CA", "finish": "Los Angeles, CA"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["fuelPlan"]["stops"], [])
        self.assertEqual(data["fuelPlan"]["totalGallonsConsumed"], 38)
        self.assertEqual(data["routingMeta"]["osrmCalls"], 1)
        self.assertIn("openstreetmap.org", data["mapUrl"])

    @patch("route_api.views.fetch_route")
    @patch("route_api.views.resolve_location")
    def test_long_route_buys_fuel(self, mock_resolve, mock_fetch):
        mock_resolve.side_effect = [
            fake_location("West, TX", 35.0, -102.0),
            fake_location("East, TX", 35.0, -90.0),
        ]
        mock_fetch.return_value = {
            "distance_miles": 680.0, "duration_seconds": 36000,
            "geometry": {"type": "LineString",
                         "coordinates": [[-102, 35], [-96, 35], [-90, 35]]},
        }
        response = self.post_route({"start": "West, TX", "finish": "East, TX"})
        self.assertEqual(response.status_code, 200)
        plan = response.json()["fuelPlan"]
        self.assertGreater(plan["totalGallonsPurchased"], 0)
        self.assertGreater(plan["totalFuelCost"], 0)
        self.assertGreaterEqual(plan["corridorStopsCount"], 1)

    @patch("route_api.views.fetch_route")
    @patch("route_api.views.resolve_location")
    def test_gap_is_422(self, mock_resolve, mock_fetch):
        FuelStop.objects.all().delete()
        mock_resolve.side_effect = [
            fake_location("West, TX", 35.0, -102.0),
            fake_location("East, TX", 35.0, -90.0),
        ]
        mock_fetch.return_value = {
            "distance_miles": 900.0, "duration_seconds": 48000,
            "geometry": {"type": "LineString",
                         "coordinates": [[-102, 35], [-90, 35]]},
        }
        response = self.post_route({"start": "West, TX", "finish": "East, TX"})
        self.assertEqual(response.status_code, 422)
        self.assertIn("gap", response.json())

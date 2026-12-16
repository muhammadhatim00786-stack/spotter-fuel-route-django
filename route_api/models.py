from django.db import models


class FuelStop(models.Model):
    """One truck stop from the assessment CSV, geocoded to its city center.

    Coordinates are city-level (GeoNames populated place or Nominatim
    city lookup), not the exact highway exit. That limitation is reported
    in every API response instead of being hidden.
    """

    truckstop_id = models.CharField(max_length=32, unique=True, db_index=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=128)
    state = models.CharField(max_length=2, db_index=True)
    rack_id = models.CharField(max_length=32, blank=True)
    price_per_gallon = models.FloatField()
    lat = models.FloatField()
    lon = models.FloatField()
    geocode_source = models.CharField(max_length=32)  # geonames | nominatim

    class Meta:
        ordering = ["state", "city", "name"]
        indexes = [models.Index(fields=["lat", "lon"])]

    def __str__(self):
        return f"{self.name} ({self.city}, {self.state})"

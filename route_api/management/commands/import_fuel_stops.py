"""Load the assessment fuel CSV into the database.

Offline by default: coordinates come from data/city_coordinates.csv
(built once by scripts/build_city_coordinates.py). Re-running replaces
the table contents, so the command is safe to run repeatedly.
"""

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from route_api.importer import run_import
from route_api.models import FuelStop


class Command(BaseCommand):
    help = "Import fuel stops from the assessment CSV (offline, idempotent)."

    def add_arguments(self, parser):
        parser.add_argument("--csv", default=str(settings.FUEL_CSV_PATH))
        parser.add_argument(
            "--coordinates", default=str(settings.CITY_COORDINATES_PATH))

    def handle(self, *args, **options):
        from pathlib import Path

        stops, unmatched, stats = run_import(
            Path(options["csv"]), Path(options["coordinates"])
        )
        with transaction.atomic():
            FuelStop.objects.all().delete()
            FuelStop.objects.bulk_create(
                [FuelStop(**stop) for stop in stops], batch_size=1000
            )

        coverage = (
            100 * stats["active_stops"] / stats["unique_us_stops"]
            if stats["unique_us_stops"] else 0
        )
        self.stdout.write("Fuel stop import complete:")
        self.stdout.write(f"  raw CSV rows:              {stats['raw_rows']}")
        self.stdout.write(f"  Canada/non-US excluded:    {stats['canada_excluded']}")
        self.stdout.write(f"  duplicate IDs merged:      {stats['duplicates_merged']}"
                          " (lowest price kept)")
        self.stdout.write(f"  unique US stops:           {stats['unique_us_stops']}")
        self.stdout.write(f"  geocoded via GeoNames:     {stats['matched_geonames']}")
        self.stdout.write(f"  geocoded via Nominatim:    {stats['matched_nominatim']}")
        self.stdout.write(f"  unmatched stops:           {stats['unmatched_stops']}"
                          f" ({stats['unmatched_city_state_combos']} city/state combos)")
        self.stdout.write(f"  active stops in database:  {stats['active_stops']}"
                          f" ({coverage:.1f}% of unique US stops)")
        if unmatched:
            names = ", ".join(f"{c}, {s}" for c, s in list(unmatched.values())[:20])
            self.stdout.write(f"  unmatched examples: {names}")

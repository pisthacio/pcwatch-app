"""
Fetch new prices and fire price alerts.

    python manage.py update_prices                 # every active seller
    python manage.py update_prices --only-tracked  # only parts someone tracks, plus featured parts
    python manage.py update_prices --seller "Store Alpha"

Run it on a schedule (cron / Task Scheduler / PythonAnywhere task), e.g. every 6 hours.
Web requests never fetch prices themselves; they only read what this command saved.
"""
from django.core.management.base import BaseCommand

from tracker.services import run_update


class Command(BaseCommand):
    help = "Fetch the latest prices from every active seller, save them, and fire price alerts."

    def add_arguments(self, parser):
        parser.add_argument("--only-tracked", action="store_true", help="Update only tracked or featured components.")
        parser.add_argument("--seller", help="Update just this seller (by name).")

    def handle(self, *args, **options):
        summary = run_update(only_tracked=options["only_tracked"], seller_name=options["seller"])
        self.stdout.write(
            self.style.SUCCESS(
                f"{summary['updated']} prices saved from {summary['sellers']} sellers; "
                f"{summary['alerts_fired']} alerts fired."
            )
        )
        for error in summary["errors"]:
            self.stderr.write(self.style.WARNING(f"Skipped {error}"))

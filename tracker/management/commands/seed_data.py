"""
Load SYNTHETIC demo data: categories, brands, parts, sellers, 30 days of price
history, two roles' worth of users, and a few alerts.

All sellers are fictional ("Store Alpha" ...) and all prices are made up, so no
real or confidential data is used. Run it once after `migrate`:

    python manage.py seed_data            # only if the tables are empty
    python manage.py seed_data --reset    # wipe app data first (users included)

Demo logins (development only, change them before any real deployment):
    admin / Admin@12345      (Admin role)
    demo_user / Demo@12345   (User role)
"""
import random
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from tracker.models import (
    Brand, Category, Component, Listing, Notification, PriceAlert, PriceHistory, Seller,
)

CATEGORIES = [
    ("Processors", "CPU", "Desktop CPUs for gaming and work."),
    ("Graphics Cards", "GPU", "Compare cards across every seller."),
    ("Motherboards", "MB", "AM5, LGA1700 and more."),
    ("Memory", "RAM", "DDR4 and DDR5 kits."),
    ("Storage", "SSD", "NVMe, SATA and hard drives."),
    ("Power Supplies", "PSU", "Efficient, certified units."),
    ("Cabinets", "CAB", "Airflow-focused cases."),
    ("Coolers", "FAN", "Air and liquid cooling."),
]

SELLERS = [
    ("Store Alpha", "https://alpha.example.com"),
    ("Store Beta", "https://beta.example.com"),
    ("Store Gamma", "https://gamma.example.com"),
    ("Store Delta", "https://delta.example.com"),
    ("Store Epsilon", "https://epsilon.example.com"),
]

# (category, brand, model, base price in rupees, specs, featured)
PARTS = [
    ("Processors", "AMD", "Ryzen 5 7600X", 21499, "Cores: 6\nThreads: 12\nSocket: AM5", True),
    ("Processors", "AMD", "Ryzen 7 7700X", 31999, "Cores: 8\nThreads: 16\nSocket: AM5", False),
    ("Processors", "AMD", "Ryzen 9 7900X", 41999, "Cores: 12\nThreads: 24\nSocket: AM5", False),
    ("Processors", "Intel", "Core i5-13400F", 17999, "Cores: 10\nThreads: 16\nSocket: LGA1700", False),
    ("Processors", "Intel", "Core i7-13700K", 36999, "Cores: 16\nThreads: 24\nSocket: LGA1700", False),
    ("Graphics Cards", "NVIDIA", "GeForce RTX 4060 8GB", 28990, "Memory: 8GB GDDR6\nInterface: PCIe 4.0 x8", True),
    ("Graphics Cards", "NVIDIA", "GeForce RTX 4070 12GB", 52750, "Memory: 12GB GDDR6X\nInterface: PCIe 4.0 x16", False),
    ("Graphics Cards", "AMD", "Radeon RX 7600 8GB", 25499, "Memory: 8GB GDDR6\nInterface: PCIe 4.0 x8", False),
    ("Graphics Cards", "AMD", "Radeon RX 7800 XT 16GB", 48999, "Memory: 16GB GDDR6\nInterface: PCIe 4.0 x16", False),
    ("Graphics Cards", "Intel", "Arc A580 8GB", 14990, "Memory: 8GB GDDR6\nInterface: PCIe 4.0 x16", False),
    ("Motherboards", "ASUS", "TUF Gaming B650-PLUS", 19499, "Socket: AM5\nForm factor: ATX\nMemory: DDR5", False),
    ("Motherboards", "MSI", "PRO B760M-A", 11999, "Socket: LGA1700\nForm factor: mATX\nMemory: DDR4", False),
    ("Motherboards", "Gigabyte", "B550 AORUS Elite", 12499, "Socket: AM4\nForm factor: ATX\nMemory: DDR4", False),
    ("Memory", "Corsair", "Vengeance DDR5 32GB 6000", 9250, "Capacity: 32GB (2x16)\nType: DDR5\nSpeed: 6000 MHz", True),
    ("Memory", "Kingston", "Fury Beast DDR4 16GB 3200", 3299, "Capacity: 16GB (2x8)\nType: DDR4\nSpeed: 3200 MHz", False),
    ("Memory", "Crucial", "DDR5 16GB 5200", 4499, "Capacity: 16GB\nType: DDR5\nSpeed: 5200 MHz", False),
    ("Storage", "Samsung", "980 NVMe SSD 1TB", 5799, "Capacity: 1TB\nInterface: NVMe PCIe 3.0", True),
    ("Storage", "Western Digital", "Blue SN580 1TB", 5199, "Capacity: 1TB\nInterface: NVMe PCIe 4.0", False),
    ("Storage", "Crucial", "P3 Plus 2TB", 9499, "Capacity: 2TB\nInterface: NVMe PCIe 4.0", False),
    ("Power Supplies", "Corsair", "CV650 650W", 4299, "Power: 650W\nRating: 80+ Bronze", False),
    ("Power Supplies", "Seasonic", "Focus GX-750", 9999, "Power: 750W\nRating: 80+ Gold", False),
    ("Power Supplies", "Cooler Master", "MWE 550 Bronze", 3399, "Power: 550W\nRating: 80+ Bronze", False),
    ("Cabinets", "NZXT", "H510 Flow", 6999, "Type: Mid tower\nSide panel: Tempered glass", False),
    ("Cabinets", "Deepcool", "CC560", 4199, "Type: Mid tower\nSide panel: Tempered glass", False),
    ("Coolers", "Deepcool", "AK400", 2099, "Type: Air tower\nFan: 120mm", False),
    ("Coolers", "Cooler Master", "Hyper 212", 2299, "Type: Air tower\nFan: 120mm", False),
    ("Coolers", "Corsair", "H100i 240mm AIO", 10999, "Type: Liquid\nRadiator: 240mm", False),
]


class Command(BaseCommand):
    help = "Load synthetic demo data (fictional sellers, made-up prices)."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete existing app data and users first.")

    @transaction.atomic
    def handle(self, *args, **options):
        if options["reset"]:
            for model in (Notification, PriceAlert, PriceHistory, Listing, Component, Seller, Brand, Category):
                model.objects.all().delete()
            User.objects.all().delete()
        elif Component.objects.exists():
            self.stdout.write("Data already present. Use --reset to start over.")
            return

        rng = random.Random(42)  # fixed seed: same demo data every time
        now = timezone.now()

        admin_group, _ = Group.objects.get_or_create(name="Admin")
        user_group, _ = Group.objects.get_or_create(name="User")

        categories = {
            name: Category.objects.create(name=name, slug=slugify(name), short_code=code, description=desc)
            for name, code, desc in CATEGORIES
        }
        sellers = [Seller.objects.create(name=n, website=w) for n, w in SELLERS]  # fetch_method defaults to simulated

        brands = {}
        components = []
        for cat, brand, model, base, specs, featured in PARTS:
            brands.setdefault(brand, Brand.objects.get_or_create(name=brand)[0])
            components.append(
                (
                    Component.objects.create(
                        category=categories[cat], brand=brands[brand], model_name=model,
                        specs=specs, is_featured=featured,
                    ),
                    base,
                )
            )

        for component, base in components:
            handle = slugify(f"{component.brand.name} {component.model_name}")
            for seller in rng.sample(sellers, rng.choice([3, 4, 4, 5])):
                final_price = round(base * rng.uniform(0.96, 1.08))
                listing = Listing.objects.create(
                    component=component, seller=seller, product_handle=handle,
                    url=f"{seller.website}/products/{handle}", current_price=final_price,
                    in_stock=rng.random() > 0.08,
                )
                self._make_history(listing, final_price, now, rng)

        # --- users and roles
        admin = User.objects.create_superuser("admin", "admin@example.com", "Admin@12345")
        admin.groups.add(admin_group)
        users = {}
        for name, email in [("demo_user", "demo@example.com"), ("priya", "priya@example.com"), ("rahul", "rahul@example.com")]:
            users[name] = User.objects.create_user(name, email, "Demo@12345")
            users[name].groups.add(user_group)

        def lowest(model_name):
            c = Component.objects.get(model_name=model_name)
            return c, min(l.current_price for l in c.listings.filter(in_stock=True))

        # --- alerts: some waiting, some already triggered
        c, p = lowest("GeForce RTX 4060 8GB")
        PriceAlert.objects.create(user=users["demo_user"], component=c, target_price=round(p * 0.93))
        c, p = lowest("Ryzen 5 7600X")
        done = PriceAlert.objects.create(
            user=users["demo_user"], component=c, target_price=p + 200,
            status=PriceAlert.TRIGGERED, triggered_at=now - timedelta(hours=2),
        )
        Notification.objects.create(
            user=users["demo_user"], alert=done, created_at=now - timedelta(hours=2),
            message=f"{c} is now ₹{p:,} (your target was ₹{p + 200:,})",
        )
        c, p = lowest("980 NVMe SSD 1TB")
        PriceAlert.objects.create(user=users["demo_user"], component=c, target_price=round(p * 0.9))
        c, p = lowest("Vengeance DDR5 32GB 6000")
        PriceAlert.objects.create(user=users["priya"], component=c, target_price=round(p * 0.92))
        c, p = lowest("Radeon RX 7800 XT 16GB")
        PriceAlert.objects.create(user=users["rahul"], component=c, target_price=round(p * 0.95))

        self.stdout.write(self.style.SUCCESS(
            f"Seeded {Category.objects.count()} categories, {Component.objects.count()} components, "
            f"{Seller.objects.count()} sellers, {Listing.objects.count()} listings, "
            f"{PriceHistory.objects.count()} price records, {User.objects.count()} users."
        ))

    @staticmethod
    def _make_history(listing, final_price, now, rng, days=30):
        """30 daily prices: a gentle random walk with occasional sales, scaled to end at final_price."""
        walk = [1.0]
        for _ in range(days - 1):
            step = rng.uniform(-0.015, 0.015)
            if rng.random() < 0.06:
                step -= 0.05  # a sale
            walk.append(walk[-1] * (1 + step))
        scale = final_price / walk[-1]
        rows = []
        for i, factor in enumerate(walk):
            if i == days - 1:
                when = now - timedelta(minutes=30)
            else:
                when = now - timedelta(days=days - 1 - i, hours=rng.uniform(0.5, 3))
            rows.append(PriceHistory(listing=listing, price=max(100, round(factor * scale)), checked_at=when))
        PriceHistory.objects.bulk_create(rows)
        listing.last_checked = rows[-1].checked_at
        listing.save(update_fields=["last_checked"])

"""
PCWATCH data model: 8 application tables.

    Category ─┐
              ├─< Component >─< Listing >─ Seller          (Component <-> Seller is many-to-many via Listing)
    Brand ────┘        │            │
                       │            └─< PriceHistory
                       └─< PriceAlert >─ User               (User <-> Component is many-to-many via PriceAlert)
                                 │
                                 └─< Notification

Constraint summary (what the DB itself enforces, not just the forms):
    PRIMARY KEY  every table (Django adds `id`)
    FOREIGN KEY  every ForeignKey below
    UNIQUE       Category.name/slug, Brand.name, Seller.name,
                 Component(brand, model_name), Listing(component, seller),
                 PriceAlert(user, component)
    NOT NULL     every field without null=True
    DEFAULT      Component.is_featured=False, Seller.fetch_method='simulated',
                 Listing.in_stock=True, PriceAlert.status='ACTIVE',
                 Notification.is_read=False, timestamps default to now
    CHECK        price > 0 (Listing, PriceHistory), target_price > 0 (PriceAlert),
                 status in ('ACTIVE','TRIGGERED'), fetch_method in allowed values
"""
from django.conf import settings
from django.db import models
from django.db.models import CheckConstraint, Q, UniqueConstraint
from django.db.models.functions import Now
from django.utils import timezone


class Category(models.Model):
    name = models.CharField(max_length=60, unique=True)
    slug = models.SlugField(max_length=60, unique=True)
    short_code = models.CharField(max_length=4, help_text="Shown in the icon box, e.g. GPU")
    description = models.CharField(max_length=160, blank=True)

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Brand(models.Model):
    name = models.CharField(max_length=60, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Seller(models.Model):
    """A trusted online store whose prices we track."""

    SIMULATED = "simulated"
    JSON = "json"
    FETCH_METHODS = [
        (SIMULATED, "Simulated (demo data)"),
        (JSON, "Store JSON (products.json)"),
    ]

    name = models.CharField(max_length=80, unique=True)
    website = models.URLField()
    fetch_method = models.CharField(max_length=12, choices=FETCH_METHODS, default=SIMULATED, db_default=SIMULATED)
    json_url = models.URLField(
        blank=True,
        help_text="Catalog JSON address, e.g. https://store.example/products.json (only for the JSON method)",
    )
    is_active = models.BooleanField(default=True, db_default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            CheckConstraint(
                condition=Q(fetch_method__in=["simulated", "json"]),
                name="seller_fetch_method_valid",
            ),
        ]

    def __str__(self):
        return self.name


class Component(models.Model):
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="components")
    brand = models.ForeignKey(Brand, on_delete=models.PROTECT, related_name="components")
    model_name = models.CharField(max_length=100)
    specs = models.TextField(blank=True, help_text="One spec per line, written as Label: value")
    is_featured = models.BooleanField(default=False, db_default=False)
    created_at = models.DateTimeField(default=timezone.now, db_default=Now())
    image = models.ImageField(upload_to="components/", blank=True)
    # Many-to-many with Seller, using Listing as the junction table.
    sellers = models.ManyToManyField(Seller, through="Listing", related_name="components")

    class Meta:
        ordering = ["category__name", "brand__name", "model_name"]
        constraints = [
            UniqueConstraint(fields=["brand", "model_name"], name="component_brand_model_unique"),
        ]

    def __str__(self):
        return f"{self.brand.name} {self.model_name}"

    def spec_pairs(self):
        """Turn the specs text into (label, value) pairs for the template."""
        pairs = []
        for line in self.specs.splitlines():
            if ":" in line:
                label, value = line.split(":", 1)
                pairs.append((label.strip(), value.strip()))
        return pairs


class Listing(models.Model):
    """
    Junction table: one Component sold by one Seller.
    It carries its own data (url, current price, stock), which is why it is an
    explicit model and not a plain ManyToManyField.
    """

    component = models.ForeignKey(Component, on_delete=models.CASCADE, related_name="listings")
    seller = models.ForeignKey(Seller, on_delete=models.CASCADE, related_name="listings")
    product_handle = models.CharField(
        max_length=200, blank=True,
        help_text="The product's handle in the store's JSON (used to match it when fetching)",
    )
    url = models.URLField(blank=True)
    current_price = models.PositiveIntegerField(help_text="In rupees")
    in_stock = models.BooleanField(default=True, db_default=True)
    last_checked = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["current_price"]
        constraints = [
            UniqueConstraint(fields=["component", "seller"], name="listing_component_seller_unique"),
            CheckConstraint(condition=Q(current_price__gt=0), name="listing_price_positive"),
        ]

    def __str__(self):
        return f"{self.component} @ {self.seller}"


class PriceHistory(models.Model):
    """One row per price check. Rows are only ever added, never overwritten."""

    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name="history")
    price = models.PositiveIntegerField()
    checked_at = models.DateTimeField(default=timezone.now, db_default=Now())

    class Meta:
        ordering = ["-checked_at"]
        verbose_name_plural = "price history"
        indexes = [models.Index(fields=["listing", "-checked_at"], name="history_listing_time_idx")]
        constraints = [
            CheckConstraint(condition=Q(price__gt=0), name="history_price_positive"),
        ]

    def __str__(self):
        return f"{self.listing} = {self.price} on {self.checked_at:%Y-%m-%d %H:%M}"


class PriceAlert(models.Model):
    """
    Junction table between User and Component: "tell me when this part
    is at or below my target price".
    """

    ACTIVE = "ACTIVE"
    TRIGGERED = "TRIGGERED"
    STATUSES = [(ACTIVE, "Active"), (TRIGGERED, "Triggered")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alerts")
    component = models.ForeignKey(Component, on_delete=models.CASCADE, related_name="alerts")
    target_price = models.PositiveIntegerField(help_text="In rupees")
    status = models.CharField(max_length=10, choices=STATUSES, default=ACTIVE, db_default=ACTIVE)
    created_at = models.DateTimeField(default=timezone.now, db_default=Now())
    triggered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            UniqueConstraint(fields=["user", "component"], name="alert_user_component_unique"),
            CheckConstraint(condition=Q(target_price__gt=0), name="alert_target_positive"),
            CheckConstraint(condition=Q(status__in=["ACTIVE", "TRIGGERED"]), name="alert_status_valid"),
        ]

    def __str__(self):
        return f"{self.user} wants {self.component} <= {self.target_price}"


class Notification(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    alert = models.ForeignKey(PriceAlert, on_delete=models.CASCADE, related_name="notifications")
    message = models.CharField(max_length=255)
    is_read = models.BooleanField(default=False, db_default=False)
    created_at = models.DateTimeField(default=timezone.now, db_default=Now())

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.message

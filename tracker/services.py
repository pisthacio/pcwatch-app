"""
Business logic kept out of the views: saving prices, firing alerts, running updates.
"""
from datetime import timedelta

from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Min, Q
from django.utils import timezone

from .fetchers import FetchError, get_fetcher
from .models import Listing, Notification, PriceAlert, PriceHistory, Seller


def lowest_in_stock_price(component):
    """Cheapest price among sellers that have it in stock (None if nobody does)."""
    return component.listings.filter(in_stock=True).aggregate(p=Min("current_price"))["p"]


def change_pct_24h(component):
    """
    % change of the cheapest in-stock price.
    Baseline for each listing: its newest price from at least 24 hours ago; if the listing
    is newer than that, its first recorded price. A listing with a single price record has
    nothing to compare with and is skipped.
    Negative = price dropped. Returns None when there is nothing to compare.
    """
    cutoff = timezone.now() - timedelta(hours=24)
    now_prices, before_prices = [], []
    for listing in component.listings.filter(in_stock=True):
        base = listing.history.filter(checked_at__lte=cutoff).first()  # newest row older than 24h
        if base is None and listing.history.count() >= 2:
            base = listing.history.order_by("checked_at").first()  # newer listing: first recorded price
        if base is None:
            continue  # only one price record so far
        now_prices.append(listing.current_price)
        before_prices.append(base.price)
    if not now_prices:
        return None
    now, before = min(now_prices), min(before_prices)
    return round((now - before) / before * 100, 1)


@transaction.atomic
def record_price(listing, price, in_stock, when=None):
    """Append a PriceHistory row (never overwrite) and refresh the listing."""
    when = when or timezone.now()
    PriceHistory.objects.create(listing=listing, price=price, checked_at=when)
    listing.current_price = price
    listing.in_stock = in_stock
    listing.last_checked = when
    listing.save(update_fields=["current_price", "in_stock", "last_checked"])


def check_alerts(component):
    """
    Fire every ACTIVE alert on this component whose target has been reached.
    Each alert fires once: it becomes TRIGGERED so the user is not spammed.
    """
    best = lowest_in_stock_price(component)
    if best is None:
        return []
    fired = []
    due = PriceAlert.objects.filter(
        component=component, status=PriceAlert.ACTIVE, target_price__gte=best
    ).select_related("user")
    for alert in due:
        with transaction.atomic():
            alert.status = PriceAlert.TRIGGERED
            alert.triggered_at = timezone.now()
            alert.save(update_fields=["status", "triggered_at"])
            message = f"{component} is now ₹{best:,} (your target was ₹{alert.target_price:,})"
            Notification.objects.create(user=alert.user, alert=alert, message=message)
        if alert.user.email:
            send_mail(
                subject=f"Price alert: {component}",
                message=message + "\n\nOpen PCWATCH to see which seller has it.",
                from_email=None,  # uses DEFAULT_FROM_EMAIL
                recipient_list=[alert.user.email],
                fail_silently=True,
            )
        fired.append(alert)
    return fired


def run_update(only_tracked=False, seller_name=None, fetcher_factory=get_fetcher):
    """
    Fetch new prices for every active seller and save them.

    only_tracked: update only parts someone is tracking or that are featured
                  (fewer requests; the "demand-driven" mode).
    Returns a summary dict that the command and the admin button both display.
    """
    summary = {"sellers": 0, "updated": 0, "alerts_fired": 0, "errors": []}
    sellers = Seller.objects.filter(is_active=True)
    if seller_name:
        sellers = sellers.filter(name__iexact=seller_name)

    touched = {}
    for seller in sellers:
        listings = Listing.objects.filter(seller=seller).select_related("component")
        if only_tracked:
            listings = listings.filter(
                Q(component__is_featured=True) | Q(component__alerts__status=PriceAlert.ACTIVE)
            ).distinct()
        listings = list(listings)
        if not listings:
            continue
        summary["sellers"] += 1
        try:
            results = fetcher_factory(seller).fetch(seller, listings)
        except FetchError as exc:
            summary["errors"].append(f"{seller.name}: {exc}")  # keep old prices, carry on
            continue
        by_id = {l.id: l for l in listings}
        for listing_id, (price, in_stock) in results.items():
            listing = by_id[listing_id]
            record_price(listing, price, in_stock)
            touched[listing.component_id] = listing.component
            summary["updated"] += 1

    for component in touched.values():
        summary["alerts_fired"] += len(check_alerts(component))
    return summary

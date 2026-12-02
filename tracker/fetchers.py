"""
Price fetchers: the ONLY place that knows where prices come from.

The website never calls these. A background job (`manage.py update_prices`)
does, then saves results to the database; web pages only read the database.

Each Seller has a `fetch_method`:
    simulated -> SimulatedFetcher : realistic random price moves (demo data)
    json      -> ShopifyJsonFetcher : reads the store's public products.json

Both fetchers have the same shape, so adding a new source never touches the
database design or the views:

    fetcher.fetch(seller, listings)  ->  {listing_id: (price_in_rupees, in_stock)}
"""
import random
import time

import requests
from django.conf import settings


class FetchError(Exception):
    """Raised when a seller's prices could not be fetched. The old prices are kept."""


class SimulatedFetcher:
    """Moves each price a little up or down. Clearly demo data, not real prices."""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()

    def fetch(self, seller, listings):
        results = {}
        for listing in listings:
            change = self.rng.uniform(-0.04, 0.03)  # between -4% and +3% per check
            price = max(100, round(listing.current_price * (1 + change)))
            if listing.in_stock:
                in_stock = self.rng.random() > 0.04   # small chance it goes out of stock
            else:
                in_stock = self.rng.random() > 0.5    # decent chance it comes back
            results[listing.id] = (price, in_stock)
        return results


class ShopifyJsonFetcher:
    """
    Reads a store's public catalog JSON, e.g. https://store.example/products.json

    Expected shape (this is how Shopify stores publish it):
        {"products": [{"handle": "rtx-4060", "variants": [{"price": "28990.00", "available": true}]}]}

    Listing.product_handle is matched against each product's "handle".
    Always check the site's robots.txt and terms before pointing this at a real store.
    """

    PAGE_SIZE = 250
    MAX_PAGES = 10

    def __init__(self, session=None, sleep=time.sleep):
        self.session = session or requests.Session()
        self.sleep = sleep

    def _download_all(self, url):
        headers = {"User-Agent": settings.FETCH_USER_AGENT, "Accept": "application/json"}
        products = []
        for page in range(1, self.MAX_PAGES + 1):
            try:
                response = self.session.get(
                    url, params={"limit": self.PAGE_SIZE, "page": page}, headers=headers, timeout=15
                )
                response.raise_for_status()
                data = response.json()
            except (requests.RequestException, ValueError) as exc:
                raise FetchError(f"could not read {url}: {exc}") from exc
            batch = data.get("products") if isinstance(data, dict) else None
            if not batch:
                break
            products.extend(batch)
            if len(batch) < self.PAGE_SIZE:
                break
            self.sleep(settings.FETCH_DELAY_SECONDS)  # be polite between pages
        return products

    @staticmethod
    def _best_variant(product):
        """Lowest available price; if nothing is available, lowest price marked out of stock."""
        available, everything = [], []
        for variant in product.get("variants") or []:
            try:
                price = round(float(variant["price"]))
            except (KeyError, TypeError, ValueError):
                continue
            if price <= 0:
                continue
            everything.append(price)
            if variant.get("available", True):
                available.append(price)
        if available:
            return min(available), True
        if everything:
            return min(everything), False
        return None

    def fetch(self, seller, listings):
        if not seller.json_url:
            raise FetchError(f"{seller.name} has no JSON address set")
        wanted = {l.product_handle: l for l in listings if l.product_handle}
        results = {}
        for product in self._download_all(seller.json_url):
            listing = wanted.get(product.get("handle"))
            if listing is None:
                continue
            best = self._best_variant(product)
            if best:
                results[listing.id] = best
        return results


def get_fetcher(seller):
    if seller.fetch_method == "json":
        return ShopifyJsonFetcher()
    return SimulatedFetcher()

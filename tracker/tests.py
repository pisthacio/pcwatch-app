"""
Automated tests. Run with:  python manage.py test

They cover the things a viva examiner is likely to poke at:
database constraints, role-based access, CSRF/AJAX behaviour, the alert
engine and the JSON fetcher (with a fake HTTP session, so no internet needed).
"""
import json
from datetime import timedelta

import requests
from django.contrib.auth.models import Group, User
from django.core import mail
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .fetchers import FetchError, ShopifyJsonFetcher
from .models import (
    Brand, Category, Component, Listing, Notification, PriceAlert, PriceHistory, Seller,
)
from .services import change_pct_24h, check_alerts, record_price, run_update


class BaseData(TestCase):
    """Small data set shared by the tests."""

    @classmethod
    def setUpTestData(cls):
        cls.admin_group, _ = Group.objects.get_or_create(name="Admin")
        cls.user_group, _ = Group.objects.get_or_create(name="User")
        cls.cat = Category.objects.create(name="Graphics Cards", slug="graphics-cards", short_code="GPU")
        cls.nvidia = Brand.objects.create(name="NVIDIA")
        cls.amd = Brand.objects.create(name="AMD")
        cls.comp = Component.objects.create(category=cls.cat, brand=cls.nvidia, model_name="RTX 4060")
        cls.comp2 = Component.objects.create(category=cls.cat, brand=cls.amd, model_name="RX 7600")
        cls.alpha = Seller.objects.create(name="Alpha", website="https://alpha.example.com")
        cls.beta = Seller.objects.create(name="Beta", website="https://beta.example.com")
        cls.l1 = Listing.objects.create(component=cls.comp, seller=cls.alpha, current_price=30000, product_handle="rtx-4060")
        cls.l2 = Listing.objects.create(component=cls.comp, seller=cls.beta, current_price=31000, product_handle="rtx-4060")
        cls.l3 = Listing.objects.create(component=cls.comp2, seller=cls.alpha, current_price=25000)
        cls.admin = User.objects.create_user("boss", "boss@example.com", "pw-Admin-123")
        cls.admin.groups.add(cls.admin_group)
        cls.alice = User.objects.create_user("alice", "alice@example.com", "pw-Alice-123")
        cls.alice.groups.add(cls.user_group)
        cls.bob = User.objects.create_user("bob", "bob@example.com", "pw-Bob-12345")
        cls.bob.groups.add(cls.user_group)

    def login(self, username, password):
        client = Client()
        self.assertTrue(client.login(username=username, password=password))
        return client


# --------------------------------------------------------------- database ---

class ConstraintTests(BaseData):
    def assertRejected(self, func):
        with self.assertRaises(IntegrityError), transaction.atomic():
            func()

    def test_check_price_must_be_positive(self):
        self.assertRejected(lambda: Listing.objects.create(component=self.comp2, seller=self.beta, current_price=0))
        self.assertRejected(lambda: PriceHistory.objects.create(listing=self.l1, price=0))
        self.assertRejected(lambda: PriceAlert.objects.create(user=self.alice, component=self.comp, target_price=0))

    def test_check_alert_status_values(self):
        self.assertRejected(
            lambda: PriceAlert.objects.create(user=self.alice, component=self.comp, target_price=100, status="BOGUS")
        )

    def test_unique_listing_per_component_and_seller(self):
        self.assertRejected(lambda: Listing.objects.create(component=self.comp, seller=self.alpha, current_price=1))

    def test_unique_brand_and_model(self):
        self.assertRejected(lambda: Component.objects.create(category=self.cat, brand=self.nvidia, model_name="RTX 4060"))

    def test_unique_alert_per_user_and_component(self):
        PriceAlert.objects.create(user=self.alice, component=self.comp, target_price=100)
        self.assertRejected(lambda: PriceAlert.objects.create(user=self.alice, component=self.comp, target_price=200))

    def test_database_level_defaults(self):
        """A raw INSERT that leaves out the defaulted columns still gets the DEFAULT values."""
        with connection.cursor() as cur:
            cur.execute("INSERT INTO tracker_seller (name, website, json_url) VALUES ('Raw', 'https://raw.example.com', '')")
            cur.execute("SELECT fetch_method, is_active FROM tracker_seller WHERE name='Raw'")
            self.assertEqual(cur.fetchone(), ("simulated", 1))

    def test_foreign_key_protect(self):
        with self.assertRaises(ProtectedError):
            self.cat.delete()  # components still use this category

    def test_many_to_many_through_listing(self):
        self.assertEqual(set(self.comp.sellers.all()), {self.alpha, self.beta})


# ------------------------------------------------------------------- roles ---

class RoleAccessTests(BaseData):
    def test_anonymous_is_redirected_to_login(self):
        for url in ("/manage/", "/manage/components/", "/alerts/"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn("/login/", response["Location"])

    def test_user_role_cannot_use_admin_pages(self):
        client = self.login("alice", "pw-Alice-123")
        for url in ("/manage/", "/manage/components/", "/manage/components/add/", "/manage/sellers/"):
            self.assertEqual(client.get(url).status_code, 403, url)

    def test_user_role_cannot_post_admin_actions(self):
        client = self.login("alice", "pw-Alice-123")
        before = Component.objects.count()
        response = client.post("/manage/components/add/", {"category": self.cat.pk, "brand": self.amd.pk, "model_name": "Hack"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Component.objects.count(), before)
        self.assertEqual(client.post("/manage/update-prices/").status_code, 403)

    def test_admin_role_can_do_crud(self):
        client = self.login("boss", "pw-Admin-123")
        self.assertEqual(client.get("/manage/").status_code, 200)
        # create
        client.post("/manage/components/add/", {"category": self.cat.pk, "brand": self.amd.pk, "model_name": "RX 7800 XT", "specs": ""})
        comp = Component.objects.get(model_name="RX 7800 XT")
        # update
        client.post(f"/manage/components/{comp.pk}/edit/", {"category": self.cat.pk, "brand": self.amd.pk, "model_name": "RX 7800 XT 16GB", "specs": ""})
        comp.refresh_from_db()
        self.assertEqual(comp.model_name, "RX 7800 XT 16GB")
        # delete
        client.post(f"/manage/components/{comp.pk}/delete/")
        self.assertFalse(Component.objects.filter(pk=comp.pk).exists())

    def test_admin_form_validation_rejects_duplicates(self):
        client = self.login("boss", "pw-Admin-123")
        response = client.post("/manage/components/add/", {"category": self.cat.pk, "brand": self.nvidia.pk, "model_name": "RTX 4060"})
        self.assertEqual(response.status_code, 200)  # form shown again with an error, nothing saved
        self.assertEqual(Component.objects.filter(model_name="RTX 4060").count(), 1)

    def test_signup_assigns_user_role_and_logs_in(self):
        response = self.client.post(
            "/signup/",
            {"username": "newbie", "email": "newbie@example.com", "password1": "Str0ng-pass-99", "password2": "Str0ng-pass-99"},
        )
        self.assertRedirects(response, "/")
        user = User.objects.get(username="newbie")
        self.assertTrue(user.groups.filter(name="User").exists())
        self.assertEqual(self.client.get("/manage/").status_code, 403)

    def test_signup_rejects_duplicate_email(self):
        response = self.client.post(
            "/signup/",
            {"username": "another", "email": "ALICE@example.com", "password1": "Str0ng-pass-99", "password2": "Str0ng-pass-99"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="another").exists())

    def test_login_logout(self):
        response = self.client.post("/login/", {"username": "alice", "password": "pw-Alice-123"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/alerts/").status_code, 200)
        self.assertEqual(self.client.get("/logout/").status_code, 405)  # logout must be a POST
        self.client.post("/logout/")
        self.assertEqual(self.client.get("/alerts/").status_code, 302)

    def test_bad_login_shows_error(self):
        response = self.client.post("/login/", {"username": "alice", "password": "wrong"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please enter a correct")


# --------------------------------------------------------------- AJAX / API ---

class AjaxTests(BaseData):
    def post_alert(self, client, **data):
        return client.post(reverse("api_alert_create"), json.dumps(data), content_type="application/json")

    def test_anonymous_gets_401_json(self):
        response = self.post_alert(self.client, component=self.comp.pk, target_price=100)
        self.assertEqual(response.status_code, 401)
        self.assertFalse(response.json()["ok"])
        self.assertEqual(PriceAlert.objects.count(), 0)

    def test_create_then_update_alert(self):
        client = self.login("alice", "pw-Alice-123")
        first = self.post_alert(client, component=self.comp.pk, target_price=27000)
        self.assertEqual(first.status_code, 201)
        second = self.post_alert(client, component=self.comp.pk, target_price=26000)
        self.assertEqual(second.status_code, 200)
        alert = PriceAlert.objects.get(user=self.alice, component=self.comp)
        self.assertEqual(alert.target_price, 26000)
        self.assertEqual(PriceAlert.objects.count(), 1)

    def test_validation_errors_return_400(self):
        client = self.login("alice", "pw-Alice-123")
        for bad in (0, -5, "abc", None, 99_999_999):
            response = self.post_alert(client, component=self.comp.pk, target_price=bad)
            self.assertEqual(response.status_code, 400, bad)
        self.assertEqual(self.post_alert(client, component=9999, target_price=100).status_code, 400)

    def test_csrf_is_enforced(self):
        client = Client(enforce_csrf_checks=True)
        client.login(username="alice", password="pw-Alice-123")
        response = client.post(reverse("api_alert_create"), json.dumps({"component": self.comp.pk, "target_price": 100}), content_type="application/json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(PriceAlert.objects.count(), 0)

    def test_user_cannot_delete_someone_elses_alert(self):
        alert = PriceAlert.objects.create(user=self.alice, component=self.comp, target_price=100)
        bob = self.login("bob", "pw-Bob-12345")
        self.assertEqual(bob.post(reverse("api_alert_delete", args=[alert.pk])).status_code, 404)
        self.assertTrue(PriceAlert.objects.filter(pk=alert.pk).exists())
        alice = self.login("alice", "pw-Alice-123")
        self.assertEqual(alice.post(reverse("api_alert_delete", args=[alert.pk])).status_code, 200)
        self.assertFalse(PriceAlert.objects.filter(pk=alert.pk).exists())

    def test_dashboard_shows_only_own_alerts(self):
        PriceAlert.objects.create(user=self.alice, component=self.comp, target_price=111)
        PriceAlert.objects.create(user=self.bob, component=self.comp2, target_price=222)
        response = self.login("alice", "pw-Alice-123").get("/alerts/")
        self.assertContains(response, "RTX 4060")
        self.assertNotContains(response, "RX 7600")

    def test_search_api(self):
        data = self.client.get("/api/search/", {"q": "rtx 4060"}).json()
        self.assertEqual([r["name"] for r in data["results"]], ["NVIDIA RTX 4060"])
        self.assertEqual(data["results"][0]["price"], 30000)
        self.assertEqual(self.client.get("/api/search/", {"q": "r"}).json()["results"], [])


# ------------------------------------------------------------- alert engine ---

class AlertEngineTests(BaseData):
    def test_alert_fires_once_and_notifies(self):
        alert = PriceAlert.objects.create(user=self.alice, component=self.comp, target_price=29000)
        self.assertEqual(check_alerts(self.comp), [])  # best price 30000 is above target
        record_price(self.l1, 28500, True)
        fired = check_alerts(self.comp)
        self.assertEqual(fired, [alert])
        alert.refresh_from_db()
        self.assertEqual(alert.status, "TRIGGERED")
        self.assertIsNotNone(alert.triggered_at)
        self.assertEqual(Notification.objects.filter(user=self.alice).count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["alice@example.com"])
        self.assertEqual(check_alerts(self.comp), [])  # already triggered: no repeat
        self.assertEqual(Notification.objects.count(), 1)

    def test_out_of_stock_price_does_not_trigger(self):
        PriceAlert.objects.create(user=self.alice, component=self.comp, target_price=29000)
        record_price(self.l1, 20000, False)  # cheap but out of stock
        self.assertEqual(check_alerts(self.comp), [])

    def test_record_price_appends_history(self):
        before = PriceHistory.objects.filter(listing=self.l1).count()
        record_price(self.l1, 29999, True)
        self.assertEqual(PriceHistory.objects.filter(listing=self.l1).count(), before + 1)
        self.l1.refresh_from_db()
        self.assertEqual(self.l1.current_price, 29999)
        self.assertIsNotNone(self.l1.last_checked)

    def test_change_pct_24h(self):
        old = timezone.now() - timedelta(hours=30)
        PriceHistory.objects.create(listing=self.l1, price=40000, checked_at=old)
        PriceHistory.objects.create(listing=self.l2, price=41000, checked_at=old)
        # now cheapest = 30000, a day ago cheapest = 40000 -> -25%
        self.assertEqual(change_pct_24h(self.comp), -25.0)
        self.assertIsNone(change_pct_24h(self.comp2))  # no history older than 24h


class UpdateJobTests(BaseData):
    def test_run_update_saves_prices_and_fires_alerts(self):
        PriceAlert.objects.create(user=self.alice, component=self.comp, target_price=999_999)  # always reached
        summary = run_update()
        self.assertEqual(summary["updated"], 3)
        self.assertEqual(summary["alerts_fired"], 1)
        self.assertEqual(PriceHistory.objects.count(), 3)

    def test_only_tracked_skips_untracked_parts(self):
        PriceAlert.objects.create(user=self.alice, component=self.comp, target_price=1000)
        summary = run_update(only_tracked=True)
        self.assertEqual(summary["updated"], 2)  # only the two RTX 4060 listings

    def test_failed_seller_keeps_old_prices(self):
        class Broken:
            def fetch(self, seller, listings):
                raise FetchError("site down")

        summary = run_update(fetcher_factory=lambda seller: Broken())
        self.assertEqual(summary["updated"], 0)
        self.assertEqual(len(summary["errors"]), 2)
        self.l1.refresh_from_db()
        self.assertEqual(self.l1.current_price, 30000)


# ------------------------------------------------------------- JSON fetcher ---

class FakeResponse:
    def __init__(self, payload=None, status=200):
        self.payload, self.status = payload, status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(f"{self.status}")

    def json(self):
        if self.payload is None:
            raise ValueError("not json")
        return self.payload


class FakeSession:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params))
        return self.responses.pop(0)


class JsonFetcherTests(BaseData):
    def setUp(self):
        self.seller = Seller.objects.create(
            name="Live", website="https://live.example.com", fetch_method="json",
            json_url="https://live.example.com/products.json",
        )
        self.listing = Listing.objects.create(component=self.comp2, seller=self.seller, current_price=26000, product_handle="rx-7600")

    def test_reads_price_and_stock_from_json(self):
        payload = {"products": [
            {"handle": "rx-7600", "variants": [{"price": "24999.00", "available": True}, {"price": "23000.00", "available": False}]},
            {"handle": "something-else", "variants": [{"price": "1.00", "available": True}]},
        ]}
        fetcher = ShopifyJsonFetcher(session=FakeSession(FakeResponse(payload)), sleep=lambda s: None)
        result = fetcher.fetch(self.seller, [self.listing])
        self.assertEqual(result, {self.listing.id: (24999, True)})  # cheapest AVAILABLE variant

    def test_all_variants_unavailable_means_out_of_stock(self):
        payload = {"products": [{"handle": "rx-7600", "variants": [{"price": "24999.00", "available": False}]}]}
        fetcher = ShopifyJsonFetcher(session=FakeSession(FakeResponse(payload)), sleep=lambda s: None)
        self.assertEqual(fetcher.fetch(self.seller, [self.listing]), {self.listing.id: (24999, False)})

    def test_follows_pages_until_a_short_page(self):
        full_page = {"products": [{"handle": f"p{i}", "variants": []} for i in range(250)]}
        last = {"products": [{"handle": "rx-7600", "variants": [{"price": "100", "available": True}]}]}
        session = FakeSession(FakeResponse(full_page), FakeResponse(last))
        fetcher = ShopifyJsonFetcher(session=session, sleep=lambda s: None)
        self.assertEqual(fetcher.fetch(self.seller, [self.listing]), {self.listing.id: (100, True)})
        self.assertEqual([c[1]["page"] for c in session.calls], [1, 2])

    def test_http_error_and_bad_json_raise_fetch_error(self):
        for response in (FakeResponse(status=503), FakeResponse(payload=None)):
            fetcher = ShopifyJsonFetcher(session=FakeSession(response), sleep=lambda s: None)
            with self.assertRaises(FetchError):
                fetcher.fetch(self.seller, [self.listing])

    def test_missing_url_is_an_error(self):
        self.seller.json_url = ""
        with self.assertRaises(FetchError):
            ShopifyJsonFetcher(session=FakeSession()).fetch(self.seller, [self.listing])


# ------------------------------------------------------------------- pages ---

class PageTests(BaseData):
    def test_public_pages_render(self):
        for url in ("/", f"/category/{self.cat.slug}/", f"/component/{self.comp.pk}/", "/search/?q=rtx", "/login/", "/signup/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_category_filters(self):
        base = f"/category/{self.cat.slug}/"
        names = lambda r: [c.model_name for c in r.context["components"]]
        self.assertEqual(names(self.client.get(base, {"brand": self.amd.pk})), ["RX 7600"])
        self.assertEqual(names(self.client.get(base, {"max": 26000})), ["RX 7600"])
        self.assertEqual(names(self.client.get(base, {"seller": self.beta.pk})), ["RTX 4060"])
        self.assertEqual(names(self.client.get(base, {"sort": "price_desc"})), ["RTX 4060", "RX 7600"])

    def test_component_page_chart_needs_two_days_of_history(self):
        self.assertIsNone(self.client.get(f"/component/{self.comp.pk}/").context["chart"])
        now = timezone.now()
        for days_ago, price in ((3, 32000), (2, 31000), (1, 30500)):
            PriceHistory.objects.create(listing=self.l1, price=price, checked_at=now - timedelta(days=days_ago))
        chart = self.client.get(f"/component/{self.comp.pk}/").context["chart"]
        self.assertEqual((chart["high"], chart["low"]), (32000, 30500))

    def test_nonexistent_component_is_404(self):
        self.assertEqual(self.client.get("/component/99999/").status_code, 404)
        self.assertEqual(self.client.get("/category/nope/").status_code, 404)

"""
Views. Visitors and users only READ prices from the database; fetching new
prices is the job of `manage.py update_prices` (see services.run_update).
"""
import json
from collections import defaultdict
from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import Group
from django.db.models import Count, Exists, F, Max, Min, OuterRef, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from .forms import ComponentForm, ListingForm, PriceAlertForm, SellerForm, SignupForm
from .models import Brand, Category, Component, Listing, Notification, PriceAlert, PriceHistory, Seller
from .roles import ADMIN_ROLE, USER_ROLE, AdminRequiredMixin, admin_required
from .services import change_pct_24h, lowest_in_stock_price, record_price, run_update


# ---------------------------------------------------------------- helpers ---

def _last_updated():
    return Listing.objects.aggregate(t=Max("last_checked"))["t"]


def _chart_for(component, days=30):
    """
    Build the SVG price chart for one component: for each day, the lowest
    price seen on that day across all sellers. Returns None if too little data.
    """
    since = timezone.now() - timedelta(days=days)
    rows = PriceHistory.objects.filter(listing__component=component, checked_at__gte=since).values_list(
        "price", "checked_at"
    )
    per_day = defaultdict(list)
    for price, when in rows:
        per_day[timezone.localtime(when).date()].append(price)
    if len(per_day) < 2:
        return None
    ordered = sorted(per_day.items())
    values = [min(prices) for _, prices in ordered]
    low, high = min(values), max(values)
    span = (high - low) or 1
    width, height, pad = 600, 200, 24
    points = []
    for i, value in enumerate(values):
        x = round(i * width / (len(values) - 1), 1)
        y = round(height - pad - (value - low) / span * (height - 2 * pad), 1)
        points.append((x, y))
    line = " ".join(f"{x},{y}" for x, y in points)
    return {
        "line": line,
        "area": f"0,{height} {line} {width},{height}",
        "last_x": points[-1][0],
        "last_y": points[-1][1],
        "high": high,
        "low": low,
        "average": round(sum(values) / len(values)),
        "days": len(values),
    }


def json_login_required(view):
    """For AJAX views: answer 401 JSON instead of redirecting to the login page."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse(
                {"ok": False, "error": "Please log in first.", "login_url": reverse("login")}, status=401
            )
        return view(request, *args, **kwargs)

    return wrapper


# ---------------------------------------------------------- public pages ---

def home(request):
    categories = Category.objects.annotate(product_count=Count("components"))
    # Biggest 24h price drops (computed in Python: the data set is small).
    drops = []
    for component in Component.objects.select_related("brand", "category").prefetch_related("listings__seller"):
        pct = change_pct_24h(component)
        if pct is not None and pct < 0:
            cheapest = min(component.listings.all(), key=lambda l: l.current_price, default=None)
            drops.append((pct, component, cheapest))
    drops.sort(key=lambda item: item[0])
    context = {
        "categories": categories,
        "drops": [{"component": c, "listing": l, "pct": abs(p)} for p, c, l in drops[:3]],
        "seller_names": Seller.objects.filter(is_active=True),
        "stats": {
            "categories": categories.count(),
            "sellers": Seller.objects.filter(is_active=True).count(),
            "components": Component.objects.count(),
        },
    }
    return render(request, "home.html", context)


def category_detail(request, slug):
    category = get_object_or_404(Category, slug=slug)

    brand_ids = [int(b) for b in request.GET.getlist("brand") if b.isdigit()]
    seller_ids = [int(s) for s in request.GET.getlist("seller") if s.isdigit()]
    min_price = request.GET.get("min", "")
    max_price = request.GET.get("max", "")
    sort = request.GET.get("sort", "price_asc")

    seller_q = Q(listings__seller__in=seller_ids) if seller_ids else Q()
    components = (
        Component.objects.filter(category=category)
        .select_related("brand")
        .annotate(
            lowest=Min("listings__current_price", filter=seller_q or None),
            seller_count=Count("listings", filter=seller_q or None),
        )
    )
    if brand_ids:
        components = components.filter(brand__in=brand_ids)
    if seller_ids:
        components = components.filter(
            Exists(Listing.objects.filter(component=OuterRef("pk"), seller__in=seller_ids))
        )
    if min_price.isdigit():
        components = components.filter(lowest__gte=int(min_price))
    if max_price.isdigit():
        components = components.filter(lowest__lte=int(max_price))

    order = {
        "price_asc": F("lowest").asc(nulls_last=True),
        "price_desc": F("lowest").desc(nulls_last=True),
        "name": F("model_name").asc(),
    }.get(sort, F("lowest").asc(nulls_last=True))
    components = list(components.order_by(order))

    for component in components:
        component.change = change_pct_24h(component)
    if sort == "drop":
        components.sort(key=lambda c: (c.change is None, c.change or 0))

    context = {
        "category": category,
        "components": components,
        "brands": Brand.objects.filter(components__category=category).distinct(),
        "sellers": Seller.objects.filter(is_active=True),
        "selected_brands": brand_ids,
        "selected_sellers": seller_ids,
        "min_price": min_price,
        "max_price": max_price,
        "sort": sort,
        "last_updated": _last_updated(),
    }
    return render(request, "category.html", context)


def search_results(request):
    """Plain (no-JavaScript) search page; the live suggestions use api_search."""
    query = request.GET.get("q", "").strip()
    components = []
    if query:
        qs = Component.objects.select_related("brand", "category")
        for token in query.split()[:5]:
            qs = qs.filter(Q(model_name__icontains=token) | Q(brand__name__icontains=token))
        components = list(qs.annotate(lowest=Min("listings__current_price"), seller_count=Count("listings")))
        for component in components:
            component.change = change_pct_24h(component)
    return render(request, "search.html", {"query": query, "components": components})


def component_detail(request, pk):
    component = get_object_or_404(Component.objects.select_related("brand", "category"), pk=pk)
    listings = list(component.listings.select_related("seller").order_by("current_price"))
    best = next((l for l in listings if l.in_stock), None)
    user_alert = None
    if request.user.is_authenticated:
        user_alert = PriceAlert.objects.filter(user=request.user, component=component).first()
    context = {
        "component": component,
        "listings": listings,
        "best": best,
        "change": change_pct_24h(component),
        "chart": _chart_for(component),
        "user_alert": user_alert,
        "last_updated": _last_updated(),
    }
    return render(request, "component.html", context)


# ------------------------------------------------------- authentication ---

def signup(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        group, _ = Group.objects.get_or_create(name=USER_ROLE)  # every signup gets the User role
        user.groups.add(group)
        login(request, user)
        messages.success(request, "Account created. Welcome to PCWATCH!")
        return redirect("home")
    return render(request, "signup.html", {"form": form})


def user_login(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        messages.success(request, f"Welcome back, {form.get_user().username}.")
        next_url = request.GET.get("next") or request.POST.get("next")
        if next_url and next_url.startswith("/") and not next_url.startswith("//"):
            return redirect(next_url)
        return redirect("home")
    return render(request, "login.html", {"form": form, "next": request.GET.get("next", "")})


@require_POST  # logging out changes state, so it must be a POST (with CSRF token)
def user_logout(request):
    logout(request)
    messages.info(request, "You have been logged out.")
    return redirect("home")


# --------------------------------------------------------- user dashboard ---

@login_required
def alerts_dashboard(request):
    alerts = (
        PriceAlert.objects.filter(user=request.user)  # a user only ever sees their OWN alerts
        .select_related("component__brand")
        .annotate(lowest=Min("component__listings__current_price"))
    )
    notifications = Notification.objects.filter(user=request.user)[:15]
    context = {
        "alerts": alerts,
        "notifications": notifications,
        "stats": {
            "tracked": alerts.count(),
            "active": alerts.filter(status=PriceAlert.ACTIVE).count(),
            "triggered": alerts.filter(status=PriceAlert.TRIGGERED).count(),
            "unread": Notification.objects.filter(user=request.user, is_read=False).count(),
        },
    }
    return render(request, "alerts.html", context)


@login_required
@require_POST
def notifications_mark_read(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    messages.success(request, "All notifications marked as read.")
    return redirect("alerts")


# ----------------------------------------------------- AJAX / JSON views ---

@require_GET
def api_search(request):
    """Live search suggestions for the home page search box (public, read-only)."""
    query = request.GET.get("q", "").strip()
    if len(query) < 2:
        return JsonResponse({"results": []})
    components = Component.objects.select_related("brand", "category")
    for token in query.split()[:5]:  # every word must match the brand or the model name
        components = components.filter(Q(model_name__icontains=token) | Q(brand__name__icontains=token))
    results = []
    for component in components.annotate(lowest=Min("listings__current_price"))[:8]:
        results.append(
            {
                "name": str(component),
                "category": component.category.name,
                "price": component.lowest,
                "url": reverse("component", args=[component.pk]),
            }
        )
    return JsonResponse({"results": results})


@require_POST
@json_login_required
def api_alert_create(request):
    """Create (or update) the logged-in user's alert for a component."""
    try:
        payload = json.loads(request.body) if request.body else {}
    except ValueError:
        return JsonResponse({"ok": False, "error": "Invalid request."}, status=400)
    form = PriceAlertForm({"component": payload.get("component"), "target_price": payload.get("target_price")})
    if not form.is_valid():
        errors = {field: msgs[0] for field, msgs in form.errors.items()}
        return JsonResponse({"ok": False, "errors": errors, "error": next(iter(errors.values()))}, status=400)
    component = form.cleaned_data["component"]
    alert, created = PriceAlert.objects.update_or_create(
        user=request.user,  # taken from the session, never from the client
        component=component,
        defaults={
            "target_price": form.cleaned_data["target_price"],
            "status": PriceAlert.ACTIVE,
            "triggered_at": None,
        },
    )
    return JsonResponse(
        {
            "ok": True,
            "created": created,
            "alert": {"id": alert.pk, "target_price": alert.target_price, "status": alert.status},
            "message": f"Tracking {component} at ₹{alert.target_price:,} or lower.",
        },
        status=201 if created else 200,
    )


@require_POST
@json_login_required
def api_alert_delete(request, pk):
    # Filtering by user means someone else's alert id gives 404, not a leak.
    alert = get_object_or_404(PriceAlert, pk=pk, user=request.user)
    alert.delete()
    return JsonResponse({"ok": True, "message": "Alert removed."})


# --------------------------------------------------- Admin role: CRUD pages ---

@admin_required
def manage_home(request):
    context = {
        "counts": {
            "Components": Component.objects.count(),
            "Sellers": Seller.objects.count(),
            "Listings": Listing.objects.count(),
            "Price records": PriceHistory.objects.count(),
            "Active alerts": PriceAlert.objects.filter(status=PriceAlert.ACTIVE).count(),
        },
        "last_updated": _last_updated(),
    }
    return render(request, "manage/home.html", context)


@admin_required
@require_POST
def manage_update_prices(request):
    summary = run_update(only_tracked=request.POST.get("only_tracked") == "1")
    messages.success(
        request,
        f"Updated {summary['updated']} prices from {summary['sellers']} sellers; "
        f"{summary['alerts_fired']} alerts fired.",
    )
    for error in summary["errors"]:
        messages.error(request, f"Could not fetch {error}")
    return redirect("manage_home")


class ManageListView(AdminRequiredMixin, ListView):
    """Shared list page. Subclasses say which model, columns and add-URL to use."""

    template_name = "manage/list.html"
    title = ""
    headers = []
    add_url = ""
    edit_url = ""
    delete_url = ""
    paginate_by = 25
    search_fields = []          # e.g. ["model_name", "brand__name"]; empty = no search box
    suggest_kind = ""           # "components", "listings" or "sellers"; used by the dropdown

    def get_queryset(self):
        qs = super().get_queryset()
        q = self.request.GET.get("q", "").strip()
        if q and self.search_fields:
            # Every word must match at least one of the fields, so "nvidia 4060" works.
            for word in q.split():
                cond = Q()
                for field in self.search_fields:
                    cond |= Q(**{f"{field}__icontains": word})
                qs = qs.filter(cond)
        return qs

    def row(self, obj):
        raise NotImplementedError

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(
            title=self.title,
            headers=self.headers,
            add_url=self.add_url,
            edit_url=self.edit_url,
            delete_url=self.delete_url,
            rows=[(obj, self.row(obj)) for obj in ctx["object_list"]],
            q=self.request.GET.get("q", "").strip(),
            searchable=bool(self.search_fields),
            suggest_kind=self.suggest_kind,
        )
        return ctx

class ManageFormMixin(AdminRequiredMixin):
    template_name = "manage/form.html"
    title = ""
    success_text = "Saved."

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["title"] = self.title
        ctx["cancel_url"] = self.success_url
        return ctx

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, self.success_text)
        return response


class ManageDeleteMixin(AdminRequiredMixin):
    template_name = "manage/confirm_delete.html"
    warning = ""

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(warning=self.warning, cancel_url=self.success_url)
        return ctx

    def form_valid(self, form):
        name = str(self.object)
        response = super().form_valid(form)
        messages.success(self.request, f"Deleted {name}.")
        return response


# -- Components
class ComponentList(ManageListView):
    queryset = Component.objects.select_related("category", "brand")
    title = "Components"
    search_fields = ["model_name", "brand__name", "category__name"]
    suggest_kind = "components"
    headers = ["Component", "Category", "Featured"]
    add_url, edit_url, delete_url = "component_add", "component_edit", "component_delete"

    def row(self, c):
        return [str(c), c.category.name, "Yes" if c.is_featured else "No"]


class ComponentCreate(ManageFormMixin, CreateView):
    model = Component
    form_class = ComponentForm
    title = "Add component"
    success_text = "Component added."
    success_url = reverse_lazy("component_list")


class ComponentUpdate(ManageFormMixin, UpdateView):
    model = Component
    form_class = ComponentForm
    title = "Edit component"
    success_text = "Component updated."
    success_url = reverse_lazy("component_list")   # still used by the Cancel button

    def get_success_url(self):
        return reverse("component_edit", args=[self.object.pk])

class ComponentDelete(ManageDeleteMixin, DeleteView):
    model = Component
    success_url = reverse_lazy("component_list")
    warning = "This also deletes its listings, price history and every user's alerts for it."


# -- Sellers
class SellerList(ManageListView):
    queryset = Seller.objects.annotate(listing_count=Count("listings")).order_by("name")
    title = "Sellers"
    search_fields = ["name", "website"]
    suggest_kind = "sellers"
    headers = ["Seller", "Fetch method", "Listings", "Active"]
    add_url, edit_url, delete_url = "seller_add", "seller_edit", "seller_delete"

    def row(self, s):
        return [s.name, s.get_fetch_method_display(), s.listing_count, "Yes" if s.is_active else "No"]


class SellerCreate(ManageFormMixin, CreateView):
    model = Seller
    form_class = SellerForm
    title = "Add seller"
    success_text = "Seller added."
    success_url = reverse_lazy("seller_list")


class SellerUpdate(ManageFormMixin, UpdateView):
    model = Seller
    form_class = SellerForm
    title = "Edit seller"
    success_text = "Seller updated."
    success_url = reverse_lazy("seller_list")


class SellerDelete(ManageDeleteMixin, DeleteView):
    model = Seller
    success_url = reverse_lazy("seller_list")
    warning = "This also deletes all of this seller's listings and their price history."


# -- Listings (the Component <-> Seller junction table)
class ListingList(ManageListView):
    queryset = Listing.objects.select_related("component__brand", "seller")
    title = "Listings"
    search_fields = ["component__model_name", "component__brand__name", "seller__name"]
    suggest_kind = "listings"
    headers = ["Component", "Seller", "Price", "In stock"]
    add_url, edit_url, delete_url = "listing_add", "listing_edit", "listing_delete"

    def row(self, l):
        return [str(l.component), l.seller.name, f"₹{l.current_price:,}", "Yes" if l.in_stock else "No"]


class ListingCreate(ManageFormMixin, CreateView):
    model = Listing
    form_class = ListingForm
    title = "Add listing"
    success_text = "Listing added."
    success_url = reverse_lazy("listing_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        # First price goes into the history too, so the chart has a starting point.
        record_price(self.object, self.object.current_price, self.object.in_stock)
        return response


class ListingUpdate(ManageFormMixin, UpdateView):
    model = Listing
    form_class = ListingForm
    title = "Edit listing"
    success_text = "Listing updated."
    success_url = reverse_lazy("listing_list")


class ListingDelete(ManageDeleteMixin, DeleteView):
    model = Listing
    success_url = reverse_lazy("listing_list")
    warning = "This also deletes the price history of this listing."
@require_GET
@admin_required
def manage_suggest(request, kind):
    """Live suggestions for the search boxes on the Manage pages (admin only)."""
    sources = {
        "components": (ComponentList, lambda c: (str(c), c.category.name)),
        "listings": (ListingList, lambda l: (str(l.component), f"{l.seller.name} · ₹{l.current_price:,}")),
        "sellers": (SellerList, lambda s: (s.name, s.get_fetch_method_display())),
    }
    query = request.GET.get("q", "").strip()
    if kind not in sources or len(query) < 2:
        return JsonResponse({"results": []})
    view, describe = sources[kind]
    qs = view.queryset
    for word in query.split()[:5]:  # every word must match one of the search fields
        cond = Q()
        for field in view.search_fields:
            cond |= Q(**{f"{field}__icontains": word})
        qs = qs.filter(cond)
    results = []
    for obj in qs[:8]:
        name, detail = describe(obj)
        results.append({"name": name, "category": detail, "price": None,
                        "url": reverse(view.edit_url, args=[obj.pk])})
    return JsonResponse({"results": results})
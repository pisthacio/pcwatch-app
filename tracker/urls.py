from django.urls import path

from . import views

urlpatterns = [
    # Public pages
    path("", views.home, name="home"),
    path("category/<slug:slug>/", views.category_detail, name="category"),
    path("component/<int:pk>/", views.component_detail, name="component"),
    path("search/", views.search_results, name="search"),

    # Authentication
    path("signup/", views.signup, name="signup"),
    path("login/", views.user_login, name="login"),
    path("logout/", views.user_logout, name="logout"),

    # Logged-in user
    path("alerts/", views.alerts_dashboard, name="alerts"),
    path("notifications/read/", views.notifications_mark_read, name="notifications_read"),

    # AJAX / JSON endpoints (called with fetch())
    path("api/search/", views.api_search, name="api_search"),
    path("api/alerts/", views.api_alert_create, name="api_alert_create"),
    path("api/alerts/<int:pk>/delete/", views.api_alert_delete, name="api_alert_delete"),

    # Admin role: CRUD
    path("manage/", views.manage_home, name="manage_home"),
    path("manage/update-prices/", views.manage_update_prices, name="manage_update_prices"),
    path("manage/components/", views.ComponentList.as_view(), name="component_list"),
    path("manage/components/add/", views.ComponentCreate.as_view(), name="component_add"),
    path("manage/components/<int:pk>/edit/", views.ComponentUpdate.as_view(), name="component_edit"),
    path("manage/components/<int:pk>/delete/", views.ComponentDelete.as_view(), name="component_delete"),
    path("manage/sellers/", views.SellerList.as_view(), name="seller_list"),
    path("manage/sellers/add/", views.SellerCreate.as_view(), name="seller_add"),
    path("manage/sellers/<int:pk>/edit/", views.SellerUpdate.as_view(), name="seller_edit"),
    path("manage/sellers/<int:pk>/delete/", views.SellerDelete.as_view(), name="seller_delete"),
    path("manage/listings/", views.ListingList.as_view(), name="listing_list"),
    path("manage/listings/add/", views.ListingCreate.as_view(), name="listing_add"),
    path("manage/listings/<int:pk>/edit/", views.ListingUpdate.as_view(), name="listing_edit"),
    path("manage/listings/<int:pk>/delete/", views.ListingDelete.as_view(), name="listing_delete"),
    path("manage/suggest/<str:kind>/", views.manage_suggest, name="manage_suggest"),
]

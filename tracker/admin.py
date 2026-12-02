from django.contrib import admin

from .models import Brand, Category, Component, Listing, Notification, PriceAlert, PriceHistory, Seller

admin.site.register([Category, Brand, Seller, Component, Listing, PriceHistory, PriceAlert, Notification])

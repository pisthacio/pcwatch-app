"""
Role-based access control.

Two roles, stored as Django auth Groups:
    "Admin" - manages components, sellers, listings, runs price updates
    "User"  - browses prices, creates alerts, sees own notifications
Superusers count as Admin. Every check happens on the server, so hiding a
button in the template is only cosmetic; the view still refuses.
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import render

ADMIN_ROLE = "Admin"
USER_ROLE = "User"


def is_admin_role(user):
    return user.is_authenticated and (
        user.is_superuser or user.groups.filter(name=ADMIN_ROLE).exists()
    )


def admin_required(view_func):
    """Function-view decorator: must be logged in AND have the Admin role."""

    @wraps(view_func)
    @login_required
    def wrapper(request, *args, **kwargs):
        if is_admin_role(request.user):
            return view_func(request, *args, **kwargs)
        return render(request, "access_denied.html", status=403)

    return wrapper


class AdminRequiredMixin(LoginRequiredMixin):
    """Class-view version of admin_required."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not is_admin_role(request.user):
            return render(request, "access_denied.html", status=403)
        return super().dispatch(request, *args, **kwargs)

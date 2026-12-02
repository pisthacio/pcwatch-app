"""Values every template needs: nav categories, the user's role, unread count."""
from .models import Category, Notification
from .roles import is_admin_role


def nav(request):
    user = request.user
    ctx = {
        "nav_categories": Category.objects.order_by("id")[:4],  # the main four, in creation order
        "is_admin_role": False,
        "unread_count": 0,
    }
    if user.is_authenticated:
        ctx["is_admin_role"] = is_admin_role(user)
        ctx["unread_count"] = Notification.objects.filter(user=user, is_read=False).count()
    return ctx

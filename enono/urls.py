from django.contrib import admin
from django.db import connection
from django.http import JsonResponse
from django.urls import path, register_converter

from people import views as people
from sales import day_views as days
from sales import views as sales

register_converter(days.DateConverter, "date")


def health(request):
    connection.ensure_connection()
    return JsonResponse({"ok": True, "database": connection.display_name})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health", health),
    path("api/sign-in", people.sign_in),
    path("api/sign-out", people.sign_out),
    path("api/devices", people.devices),
    path("api/device", people.device),
    path("api/device/sign-in", people.device_sign_in),
    path("api/device/help", people.device_help),
    path("api/start", sales.start),
    path("api/shifts", sales.open_shift),
    path("api/shifts/<uuid:pk>/close", sales.close_shift),
    path("api/shifts/<uuid:pk>/before", sales.loose_ends),
    path("api/shifts/<uuid:pk>/check", sales.check_count),
    path("api/shifts/<uuid:pk>/receive", sales.receive_cash),
    path("api/shifts/<uuid:pk>/review", sales.review_shift),
    path("api/orders", sales.orders),
    path("api/orders/<uuid:pk>/status", sales.move_order),
    path("api/orders/<uuid:pk>/cancel", sales.cancel_order),
    path("api/orders/<uuid:pk>/reference", sales.add_reference),
    path("api/days", days.totals),
    path("api/days/<date:date>", days.sheet),
    path("api/days/<date:date>/expenses", days.add_expense),
    path("api/days/<date:date>/comments", days.add_comment),
    path("api/days/<date:date>/corrections", days.add_correction),
    path("api/days/<date:date>/close", days.close),
    path("api/days/<date:date>/reopen", days.reopen),
    path("api/expenses/<uuid:pk>/void", days.void_expense),
    path("api/momo/check", sales.check_reference),
    path("api/momo/approve", sales.approve_momo),
]

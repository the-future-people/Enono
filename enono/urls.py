from django.contrib import admin
from django.db import connection
from django.http import JsonResponse
from django.urls import path


def health(request):
    connection.ensure_connection()
    return JsonResponse({"ok": True, "database": connection.display_name})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health", health),
]

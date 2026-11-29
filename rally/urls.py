from django.contrib import admin
from django.urls import include, path

from pages import views

urlpatterns = [
    path("", views.home, name="home"),
    path("admin/", admin.site.urls),
    path("api/", include("pages.api")),
    # Each section adds its own routes without editing this file.
    path("", include("pages.sections.live")),
    path("", include("pages.sections.finder")),
    path("", include("pages.sections.waitlist")),
]

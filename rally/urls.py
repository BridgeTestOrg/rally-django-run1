from django.contrib import admin
from django.urls import include, path

from pages import views

urlpatterns = [
    path("", views.home, name="home"),
    path("admin/", admin.site.urls),
    # Each section adds its own routes without editing this file.
    path("", include("pages.sections.live")),
    path("", include("pages.sections.finder")),
    path("", include("pages.sections.waitlist")),
]

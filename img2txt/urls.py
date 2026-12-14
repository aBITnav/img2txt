"""URL configuration for img2txt (Code on Paper)."""

from django.contrib import admin
from django.urls import path

from img2txt import views

urlpatterns = [
    path("", views.index, name="index"),
    path("api/ocr/", views.ocr_api, name="ocr_api"),
    path("start/", views.home, name="home"),
    path("health/", views.health, name="health"),
    path("admin/", admin.site.urls),
]

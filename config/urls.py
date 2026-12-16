from django.urls import path

from route_api import views

urlpatterns = [
    path("", views.index, name="index"),
    path("api/health/", views.health, name="health"),
    path("api/places/", views.places, name="places"),
    path("api/route/", views.route, name="route"),
    path("api/prices/upload/", views.upload_prices, name="upload-prices"),
]

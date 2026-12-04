from django.urls import include, path
from rest_framework.routers import SimpleRouter

from . import views

app_name = "api"
router = SimpleRouter()
router.register("invoices", views.Invoices, basename="invoices")
router.register("customers", views.Customers, basename="customers")
router.register("items", views.Items, basename="items")

urlpatterns = [
    path("", views.index, name="index"),
    path("businesses/<int:business_id>/", include(router.urls)),
]

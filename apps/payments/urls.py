from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    path("", views.payment_list, name="list"),
    path("new/", views.payment_create, name="create"),
    path("transfer/", views.transfer_create, name="transfer"),
    path("<int:pk>/", views.payment_detail, name="detail"),
    path("<int:pk>/void/", views.payment_void, name="void"),
]

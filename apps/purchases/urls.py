from django.urls import path

from . import views

app_name = "purchases"

urlpatterns = [
    path("", views.bill_list, name="list"),
    path("new/", views.document_edit, name="create"),
    path("<int:pk>/", views.bill_detail, name="detail"),
    path("<int:pk>/edit/", views.document_edit, name="edit"),
    path("<int:pk>/finalize/", views.bill_finalize, name="finalize"),
    path("<int:pk>/void/", views.bill_void, name="void"),
    path("<int:pk>/delete/", views.bill_delete, name="delete"),
    path("<int:pk>/convert/", views.order_convert, name="convert"),
    path("<int:pk>/payment/", views.bill_payment, name="payment"),
]

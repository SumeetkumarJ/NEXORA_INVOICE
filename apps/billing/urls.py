from django.urls import path

from . import views

app_name = "billing"

urlpatterns = [
    path("", views.invoice_list, name="list"),
    path("new/", views.document_edit, name="create"),
    path("row/", views.line_row, name="row"),
    path("party-info/", views.party_info, name="party_info"),
    path("<int:pk>/", views.invoice_detail, name="detail"),
    path("<int:pk>/edit/", views.document_edit, name="edit"),
    path("<int:pk>/finalize/", views.invoice_finalize, name="finalize"),
    path("<int:pk>/void/", views.invoice_void, name="void"),
    path("<int:pk>/delete/", views.invoice_delete, name="delete"),
    path("<int:pk>/convert/", views.quotation_convert, name="convert"),
    path("<int:pk>/payment/", views.invoice_payment, name="payment"),
    path("<int:pk>/print/", views.invoice_print, name="print"),
    path("<int:pk>/pdf/", views.invoice_pdf, name="pdf"),
]

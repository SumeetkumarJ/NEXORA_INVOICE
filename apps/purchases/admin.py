from django.contrib import admin

from apps.core.admin import TenantAdmin

from .models import PurchaseBill


@admin.register(PurchaseBill)
class PurchaseBillAdmin(TenantAdmin):
    list_display = ("number", "doc_type", "party", "date", "grand_total", "status", "business")
    list_filter = ("doc_type", "status")
    search_fields = ("number", "supplier_invoice_no", "party__name")

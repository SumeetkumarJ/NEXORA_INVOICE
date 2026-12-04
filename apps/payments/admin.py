from django.contrib import admin

from apps.core.admin import TenantAdmin

from .models import Payment


@admin.register(Payment)
class PaymentAdmin(TenantAdmin):
    list_display = ("number", "direction", "party", "date", "amount", "status", "business")
    list_filter = ("direction", "status")
    search_fields = ("number", "party__name", "reference")

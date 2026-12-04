from django.contrib import admin

from apps.core.admin import TenantAdmin

from .models import Party


@admin.register(Party)
class PartyAdmin(TenantAdmin):
    list_display = ("name", "party_type", "phone", "gstin", "business", "is_active")
    search_fields = ("name", "phone", "gstin")
    list_filter = ("party_type", "is_active")

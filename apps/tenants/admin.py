from django.contrib import admin

from apps.core.admin import ReadOnlyTenantAdmin

from .models import Business, Membership, NumberSeries


@admin.register(Business)
class BusinessAdmin(admin.ModelAdmin):
    list_display = ("name", "gstin", "state", "plan", "is_active", "created_at")
    search_fields = ("name", "gstin")
    list_filter = ("plan", "is_active")


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "business", "role", "is_active")
    list_filter = ("role", "is_active")


@admin.register(NumberSeries)
class NumberSeriesAdmin(ReadOnlyTenantAdmin):
    list_display = ("business", "doc_type", "fy_label", "current_value")

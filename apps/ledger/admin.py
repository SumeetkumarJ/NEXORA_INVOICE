from django.contrib import admin

from apps.core.admin import ReadOnlyTenantAdmin, TenantAdmin

from .models import Account, JournalEntry, JournalLine


@admin.register(Account)
class AccountAdmin(TenantAdmin):
    list_display = ("code", "name", "account_type", "business", "is_system", "is_active")
    list_filter = ("account_type", "is_system")
    search_fields = ("code", "name")


@admin.register(JournalEntry)
class JournalEntryAdmin(ReadOnlyTenantAdmin):
    list_display = ("id", "date", "reference", "narration", "business")
    search_fields = ("reference", "narration")


@admin.register(JournalLine)
class JournalLineAdmin(ReadOnlyTenantAdmin):
    list_display = ("entry", "account", "debit", "credit", "business")

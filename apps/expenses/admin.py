from django.contrib import admin

from apps.core.admin import TenantAdmin

from .models import Expense


@admin.register(Expense)
class ExpenseAdmin(TenantAdmin):
    list_display = ("number", "date", "category", "amount", "status", "business")
    search_fields = ("number", "payee")

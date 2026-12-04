from django.contrib import admin

from apps.core.admin import ReadOnlyTenantAdmin, TenantAdmin

from .models import Category, Item, StockLedger, StockLevel, Unit, Warehouse


@admin.register(Item)
class ItemAdmin(TenantAdmin):
    list_display = ("name", "sku", "business", "current_stock", "selling_price", "is_active")
    search_fields = ("name", "sku")


@admin.register(StockLedger)
class StockLedgerAdmin(ReadOnlyTenantAdmin):
    list_display = ("date", "item", "movement_type", "quantity", "unit_cost", "balance_after", "business")


@admin.register(StockLevel)
class StockLevelAdmin(ReadOnlyTenantAdmin):
    list_display = ("item", "warehouse", "quantity", "business")


admin.site.register(Unit, TenantAdmin)
admin.site.register(Category, TenantAdmin)
admin.site.register(Warehouse, TenantAdmin)

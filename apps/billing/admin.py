from django.contrib import admin

from apps.core.admin import TenantAdmin

from .models import Invoice, InvoiceItem


class InvoiceItemInline(admin.TabularInline):
    model = InvoiceItem
    extra = 0
    fields = ("description", "quantity", "rate", "tax_rate", "line_total")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return InvoiceItem.all_objects.all()


@admin.register(Invoice)
class InvoiceAdmin(TenantAdmin):
    list_display = ("number", "doc_type", "party", "date", "grand_total", "status", "business")
    list_filter = ("doc_type", "status")
    search_fields = ("number", "party__name")
    inlines = [InvoiceItemInline]
    readonly_fields = ("journal_entry",)

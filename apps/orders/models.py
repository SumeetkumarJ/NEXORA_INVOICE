import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class SalesOrder(models.Model):
    """Customer Sales Order."""

    class Status(models.TextChoices):
        DRAFT = 'draft', _('Draft')
        CONFIRMED = 'confirmed', _('Confirmed')
        PARTIALLY_DELIVERED = 'partially_delivered', _('Partially Delivered')
        DELIVERED = 'delivered', _('Delivered')
        INVOICED = 'invoiced', _('Invoiced')
        CANCELLED = 'cancelled', _('Cancelled')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business = models.ForeignKey('tenants.Business', on_delete=models.PROTECT, related_name='sales_orders')
    customer = models.ForeignKey('parties.Party', on_delete=models.PROTECT, related_name='sales_orders')
    order_number = models.CharField(max_length=50, blank=True, default='')
    order_date = models.DateField()
    delivery_date = models.DateField(null=True, blank=True)
    grand_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True, default='')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'orders_sales_order'
        ordering = ['-order_date']

    def __str__(self):
        return f'{self.order_number or "SO-DRAFT"} - {self.customer}'


class SalesOrderItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey('inventory.Item', on_delete=models.SET_NULL, null=True, blank=True)
    description = models.CharField(max_length=500, blank=True, default='')
    quantity = models.DecimalField(max_digits=10, decimal_places=4, default=1)
    delivered_quantity = models.DecimalField(max_digits=10, decimal_places=4, default=0)
    unit_price = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    line_total = models.DecimalField(max_digits=20, decimal_places=2, default=0)

    class Meta:
        db_table = 'orders_sales_order_item'


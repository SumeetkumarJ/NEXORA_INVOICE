import uuid

from django.conf import settings
from django.db import models


class POSRegister(models.Model):
    """POS cash register / shift tracking."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business = models.ForeignKey('tenants.Business', on_delete=models.CASCADE, related_name='pos_registers')
    branch = models.ForeignKey('tenants.Branch', on_delete=models.SET_NULL, null=True, blank=True)
    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    opened_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    opening_cash = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    closing_cash = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    is_open = models.BooleanField(default=True)

    class Meta:
        db_table = 'pos_register'
        ordering = ['-opened_at']

    def __str__(self):
        return f'POS Register - {self.cashier.email} ({self.opened_at:%Y-%m-%d})'


import uuid

from django.db import models


class IntegrationConfig(models.Model):
    """External API settings (e.g. Razorpay, GST Portal, WhatsApp)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business = models.ForeignKey('tenants.Business', on_delete=models.CASCADE, related_name='integrations')
    provider = models.CharField(max_length=50)
    is_enabled = models.BooleanField(default=False)
    credentials = models.JSONField(default=dict, blank=True)
    webhook_secret = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'integrations_config'
        unique_together = [('business', 'provider')]

    def __str__(self):
        return f'{self.provider} ({self.business.name})'


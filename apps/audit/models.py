import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class AuditLog(models.Model):
    """Immutable audit trail for all sensitive business actions."""

    class Action(models.TextChoices):
        CREATE = 'create', _('Create')
        UPDATE = 'update', _('Update')
        DELETE = 'delete', _('Delete')
        VIEW = 'view', _('View')
        LOGIN = 'login', _('Login')
        LOGOUT = 'logout', _('Logout')
        APPROVE = 'approve', _('Approve')
        CANCEL = 'cancel', _('Cancel')
        FINALIZE = 'finalize', _('Finalize')
        REVERSE = 'reverse', _('Reverse')
        EXPORT = 'export', _('Export')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business = models.ForeignKey(
        'tenants.Business', on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_logs',
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=15, choices=Action.choices)
    object_type = models.CharField(max_length=100)
    object_id = models.CharField(max_length=100)
    object_repr = models.CharField(max_length=255, blank=True, default='')
    changes = models.JSONField(null=True, blank=True, help_text=_('Before/after diff'))
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, default='')
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    extra_data = models.JSONField(null=True, blank=True)

    class Meta:
        db_table = 'audit_log'
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['business', 'timestamp'], name='idx_audit_biz_time'),
            models.Index(fields=['user', 'timestamp'], name='idx_audit_user_time'),
            models.Index(fields=['object_type', 'object_id'], name='idx_audit_object'),
        ]

    def __str__(self):
        return f'{self.action} {self.object_type}#{self.object_id} by {self.user}'


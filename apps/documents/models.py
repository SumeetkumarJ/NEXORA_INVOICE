import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models


def document_storage():
    return FileSystemStorage(location=settings.PRIVATE_DOCUMENT_ROOT)


class Document(models.Model):
    """File attachment or generated document (e.g., PDF invoice, receipts)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business = models.ForeignKey('tenants.Business', on_delete=models.CASCADE, related_name='documents')
    title = models.CharField(max_length=255)
    file = models.FileField(storage=document_storage, upload_to='documents/%Y/%m/')
    document_type = models.CharField(max_length=50, blank=True, default='other')
    related_model = models.CharField(max_length=100, blank=True, default='')
    related_id = models.UUIDField(null=True, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'documents_document'
        ordering = ['-created_at']

    def __str__(self):
        return self.title


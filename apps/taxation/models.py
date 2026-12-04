import uuid

from django.db import models
from django.utils.translation import gettext_lazy as _


class TaxRate(models.Model):
    """Individual tax rate (e.g. GST 18%, GST 5%)."""

    class TaxType(models.TextChoices):
        GST = 'gst', _('GST')
        IGST = 'igst', _('IGST')
        CESS = 'cess', _('Cess')
        EXEMPT = 'exempt', _('Exempt')
        ZERO_RATED = 'zero_rated', _('Zero Rated')
        NIL_RATED = 'nil_rated', _('Nil Rated')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business = models.ForeignKey(
        'tenants.Business', on_delete=models.CASCADE,
        related_name='tax_rates', null=True, blank=True,
    )
    name = models.CharField(_('name'), max_length=100)
    rate = models.DecimalField(_('rate %'), max_digits=5, decimal_places=2)
    tax_type = models.CharField(_('tax type'), max_length=15, choices=TaxType.choices, default=TaxType.GST)
    is_compound = models.BooleanField(_('compound tax'), default=False)
    is_system = models.BooleanField(_('system defined'), default=False)
    is_active = models.BooleanField(_('active'), default=True)
    description = models.TextField(_('description'), blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'taxation_tax_rate'
        ordering = ['rate']

    def __str__(self):
        return f'{self.name} ({self.rate}%)'


class HSNCode(models.Model):
    """Harmonized System of Nomenclature code for goods."""
    code = models.CharField(_('HSN code'), max_length=8, primary_key=True)
    description = models.CharField(_('description'), max_length=500)
    gst_rate = models.DecimalField(_('GST rate %'), max_digits=5, decimal_places=2, default=0)
    chapter = models.CharField(_('chapter'), max_length=10, blank=True, default='')
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'taxation_hsn_code'
        ordering = ['code']
        verbose_name = 'HSN Code'

    def __str__(self):
        return f'{self.code} — {self.description[:60]}'


class SACCode(models.Model):
    """Service Accounting Code for services."""
    code = models.CharField(_('SAC code'), max_length=6, primary_key=True)
    description = models.CharField(_('description'), max_length=500)
    gst_rate = models.DecimalField(_('GST rate %'), max_digits=5, decimal_places=2, default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'taxation_sac_code'
        ordering = ['code']
        verbose_name = 'SAC Code'

    def __str__(self):
        return f'{self.code} — {self.description[:60]}'


class GSTConfiguration(models.Model):
    """Per-business GST registration and configuration."""

    class RegistrationType(models.TextChoices):
        REGULAR = 'regular', _('Regular')
        COMPOSITION = 'composition', _('Composition')
        UNREGISTERED = 'unregistered', _('Unregistered')
        CONSUMER = 'consumer', _('Consumer')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business = models.OneToOneField(
        'tenants.Business', on_delete=models.CASCADE, related_name='gst_config',
    )
    registration_type = models.CharField(
        _('registration type'), max_length=15,
        choices=RegistrationType.choices, default=RegistrationType.REGULAR,
    )
    gstin = models.CharField(_('GSTIN'), max_length=15, blank=True, default='')
    legal_name = models.CharField(_('legal name'), max_length=255, blank=True, default='')
    trade_name = models.CharField(_('trade name'), max_length=255, blank=True, default='')
    state_code = models.CharField(_('state code'), max_length=2, blank=True, default='')
    is_eway_bill_applicable = models.BooleanField(_('e-way bill'), default=False)
    eway_bill_threshold = models.DecimalField(_('e-way bill threshold'), max_digits=20, decimal_places=2, default=50000)
    is_einvoice_applicable = models.BooleanField(_('e-invoice'), default=False)
    einvoice_threshold = models.DecimalField(_('e-invoice threshold'), max_digits=20, decimal_places=2, default=500000)
    composition_rate = models.DecimalField(_('composition rate'), max_digits=5, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'taxation_gst_config'
        verbose_name = 'GST Configuration'

    def __str__(self):
        return f'GST Config — {self.business}'


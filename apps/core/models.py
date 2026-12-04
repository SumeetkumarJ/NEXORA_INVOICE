"""Abstract building blocks shared by every tenant-owned model.

Tenant isolation
----------------
``TenantOwnedModel.objects`` is a :class:`TenantManager` that **fails closed**:
it only returns rows for the business in the current context, and returns an
empty queryset when no business is active. ``all_objects`` is the explicit,
unfiltered escape hatch for admin, system tasks and tests.
"""
from __future__ import annotations

from django.conf import settings
from django.db import models

from .exceptions import ImmutableRecord
from .money import MONEY_DECIMAL_PLACES, MONEY_MAX_DIGITS, QTY_DECIMAL_PLACES, QTY_MAX_DIGITS
from .tenancy import get_current_business


class TenantQuerySet(models.QuerySet):
    pass


class TenantManager(models.Manager.from_queryset(TenantQuerySet)):
    def get_queryset(self):
        qs = super().get_queryset()
        business = get_current_business()
        if business is None:
            return qs.none()
        return qs.filter(business_id=business.pk)


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TenantOwnedModel(TimeStampedModel):
    business = models.ForeignKey(
        "tenants.Business", on_delete=models.PROTECT, related_name="+", editable=False
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
    )

    objects = TenantManager()  # first declared => default manager (fail-closed)
    all_objects = models.Manager()  # explicit, unfiltered

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.business_id is None:
            business = get_current_business()
            if business is None:
                raise ValueError(f"{type(self).__name__} requires a business (no active business context).")
            self.business_id = business.pk
        super().save(*args, **kwargs)


class MoneyField(models.DecimalField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", MONEY_MAX_DIGITS)
        kwargs.setdefault("decimal_places", MONEY_DECIMAL_PLACES)
        kwargs.setdefault("default", 0)
        super().__init__(*args, **kwargs)


class QuantityField(models.DecimalField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", QTY_MAX_DIGITS)
        kwargs.setdefault("decimal_places", QTY_DECIMAL_PLACES)
        kwargs.setdefault("default", 0)
        super().__init__(*args, **kwargs)


class RateField(models.DecimalField):
    """Percentage (tax / discount), 0.00 - 999.99."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", 5)
        kwargs.setdefault("decimal_places", 2)
        kwargs.setdefault("default", 0)
        super().__init__(*args, **kwargs)


class ImmutableQuerySet(models.QuerySet):
    """Blocks bulk update/delete on append-only tables (journal, stock ledger)."""

    def update(self, **kwargs):
        raise ImmutableRecord(f"{self.model.__name__} rows are immutable.")

    def delete(self):
        raise ImmutableRecord(f"{self.model.__name__} rows cannot be deleted.")


class ImmutableTenantManager(TenantManager.from_queryset(ImmutableQuerySet)):  # type: ignore[misc]
    pass


class ImmutableAllManager(models.Manager.from_queryset(ImmutableQuerySet)):  # type: ignore[misc]
    pass


class AppendOnlyModel(TenantOwnedModel):
    """Rows can be inserted but never changed or removed."""

    objects = ImmutableTenantManager()
    all_objects = ImmutableAllManager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ImmutableRecord(f"{type(self).__name__} is append-only and cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ImmutableRecord(f"{type(self).__name__} is append-only and cannot be deleted.")

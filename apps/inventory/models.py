from decimal import Decimal

from django.db import models
from django.db.models import Q

from apps.core.models import AppendOnlyModel, MoneyField, QuantityField, RateField, TenantOwnedModel

# Keys must be Decimal so that model full_clean() matches the DB round-trip type.
GST_RATE_CHOICES = [
    (Decimal("0.00"), "0%"), (Decimal("0.25"), "0.25%"), (Decimal("3.00"), "3%"), (Decimal("5.00"), "5%"),
    (Decimal("12.00"), "12%"), (Decimal("18.00"), "18%"), (Decimal("28.00"), "28%"),
]

PRODUCT, SERVICE = "product", "service"
ITEM_TYPES = [(PRODUCT, "Product"), (SERVICE, "Service")]

# Stock movement types
OPENING, PURCHASE, SALE, SALE_RETURN, PURCHASE_RETURN = (
    "opening", "purchase", "sale", "sale_return", "purchase_return",
)
ADJUSTMENT, TRANSFER_IN, TRANSFER_OUT, VOID = "adjustment", "transfer_in", "transfer_out", "void"
MOVEMENT_TYPES = [
    (OPENING, "Opening stock"),
    (PURCHASE, "Purchase"),
    (SALE, "Sale"),
    (SALE_RETURN, "Sale return"),
    (PURCHASE_RETURN, "Purchase return"),
    (ADJUSTMENT, "Adjustment"),
    (TRANSFER_IN, "Transfer in"),
    (TRANSFER_OUT, "Transfer out"),
    (VOID, "Void / reversal"),
]


class Unit(TenantOwnedModel):
    name = models.CharField(max_length=50)
    symbol = models.CharField(max_length=10)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["business", "symbol"], name="uniq_unit_symbol")]

    def __str__(self):
        return self.symbol


class Category(TenantOwnedModel):
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "categories"
        constraints = [models.UniqueConstraint(fields=["business", "name"], name="uniq_category_name")]

    def __str__(self):
        return self.name


class Warehouse(TenantOwnedModel):
    name = models.CharField(max_length=100)
    address = models.CharField(max_length=255, blank=True)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-is_default", "name"]
        constraints = [models.UniqueConstraint(fields=["business", "name"], name="uniq_warehouse_name")]

    def __str__(self):
        return self.name


class Item(TenantOwnedModel):
    name = models.CharField(max_length=200)
    item_type = models.CharField(max_length=10, choices=ITEM_TYPES, default=PRODUCT)
    sku = models.CharField("SKU / Item code", max_length=50, blank=True)
    barcode = models.CharField(max_length=64, blank=True)
    hsn_sac = models.CharField("HSN / SAC", max_length=10, blank=True)
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.PROTECT, related_name="items")
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="items")
    description = models.TextField(blank=True)
    image = models.FileField(upload_to="items/", blank=True)

    purchase_price = MoneyField()
    selling_price = MoneyField()
    mrp = MoneyField()
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, choices=GST_RATE_CHOICES, default=Decimal("0.00"))
    cess_rate = RateField()
    tax_inclusive = models.BooleanField(
        "Prices include tax", default=False, help_text="Selling/purchase price already includes GST."
    )

    track_inventory = models.BooleanField(default=True)
    opening_stock = QuantityField()
    current_stock = QuantityField(editable=False)
    avg_cost = models.DecimalField(max_digits=14, decimal_places=4, default=0, editable=False)
    reorder_level = QuantityField()

    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["business", "name"]), models.Index(fields=["business", "is_active"])]
        constraints = [
            models.UniqueConstraint(fields=["business", "sku"], condition=~Q(sku=""), name="uniq_item_sku"),
            models.UniqueConstraint(fields=["business", "barcode"], condition=~Q(barcode=""), name="uniq_item_barcode"),
            models.CheckConstraint(
                condition=Q(purchase_price__gte=0, selling_price__gte=0, mrp__gte=0), name="item_prices_non_negative"
            ),
            models.CheckConstraint(condition=Q(opening_stock__gte=0), name="item_opening_stock_non_negative"),
        ]

    def __str__(self):
        return self.name

    @property
    def is_low_stock(self) -> bool:
        return self.track_inventory and self.reorder_level > 0 and self.current_stock <= self.reorder_level

    @property
    def stock_value(self):
        return self.current_stock * self.avg_cost


class StockLevel(TenantOwnedModel):
    """Per-warehouse quantity. ``Item.current_stock`` is the sum over warehouses."""

    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="levels")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="levels")
    quantity = QuantityField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["item", "warehouse"], name="uniq_stock_level")]


class StockLedger(AppendOnlyModel):
    """Every quantity movement, never edited. Source of truth for stock."""

    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="ledger")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="ledger")
    date = models.DateField()
    movement_type = models.CharField(max_length=20, choices=MOVEMENT_TYPES)
    quantity = QuantityField(help_text="Signed: + in, - out")
    unit_cost = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    value = MoneyField(help_text="Signed value of the movement")
    balance_after = QuantityField(help_text="Item balance across all warehouses after this movement")
    source_type = models.CharField(max_length=30, blank=True)
    source_id = models.PositiveBigIntegerField(null=True, blank=True)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["date", "id"]
        indexes = [
            models.Index(fields=["business", "item", "date"]),
            models.Index(fields=["business", "source_type", "source_id"]),
        ]
        constraints = [models.CheckConstraint(condition=~Q(quantity=0), name="stock_ledger_nonzero_qty")]


class StockAdjustment(TenantOwnedModel):
    number = models.CharField(max_length=40)
    date = models.DateField()
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="adjustments")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="adjustments")
    quantity_change = QuantityField(help_text="Positive adds stock, negative removes")
    reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["business", "number"], name="uniq_adjustment_number"),
            models.CheckConstraint(condition=~Q(quantity_change=0), name="adjustment_nonzero"),
        ]


class StockTransfer(TenantOwnedModel):
    number = models.CharField(max_length=40)
    date = models.DateField()
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="transfers")
    from_warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="transfers_out")
    to_warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="transfers_in")
    quantity = QuantityField()
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["business", "number"], name="uniq_transfer_number"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="transfer_qty_positive"),
            models.CheckConstraint(condition=~Q(from_warehouse=models.F("to_warehouse")), name="transfer_distinct_wh"),
        ]

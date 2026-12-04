import uuid

from django.db import models


class BankAccount(models.Model):
    """Bank account linked to a GL account."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business = models.ForeignKey('tenants.Business', on_delete=models.PROTECT, related_name='bank_accounts')
    account = models.OneToOneField('ledger.Account', on_delete=models.PROTECT, related_name='bank_detail')
    bank_name = models.CharField(max_length=100)
    account_number = models.CharField(max_length=30)
    ifsc_code = models.CharField(max_length=11, blank=True, default='')
    branch_name = models.CharField(max_length=100, blank=True, default='')
    account_holder_name = models.CharField(max_length=255, blank=True, default='')
    opening_balance = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    current_balance = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'banking_bank_account'

    def __str__(self):
        return f'{self.bank_name} — {self.account_number[-4:]}'


class BankTransaction(models.Model):
    """Imported or manual bank transaction for reconciliation."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bank_account = models.ForeignKey(BankAccount, on_delete=models.CASCADE, related_name='transactions')
    transaction_date = models.DateField()
    description = models.TextField(blank=True, default='')
    debit_amount = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    credit_amount = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    reference_number = models.CharField(max_length=100, blank=True, default='')
    is_reconciled = models.BooleanField(default=False)
    reconciled_with = models.ForeignKey(
        'ledger.JournalEntry', on_delete=models.SET_NULL, null=True, blank=True,
    )
    import_batch = models.CharField(max_length=100, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'banking_transaction'
        ordering = ['-transaction_date']

    def __str__(self):
        amt = self.debit_amount or self.credit_amount
        return f'{self.transaction_date} — ₹{amt}'


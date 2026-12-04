"""Create a demo business with realistic activity: ``python manage.py seed_demo``."""
import secrets
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.billing.models import INVOICE
from apps.billing.services import finalize_invoice, save_draft
from apps.core.doc_pricing import LineData
from apps.core.tenancy import business_context
from apps.expenses.services import record_expense
from apps.inventory.models import Item
from apps.ledger.models import Account
from apps.ledger.services import trial_balance
from apps.parties.models import Party
from apps.payments.services import record_payment
from apps.purchases import services as purchase_services
from apps.tenants.services import create_business


class Command(BaseCommand):
    help = "Create a demo user and business with sample items, parties and transactions."

    def add_arguments(self, parser):
        parser.add_argument("--email", default="demo@nexora.local")
        parser.add_argument("--password", default="")
        parser.add_argument("--name", default="Demo Stationers Pvt Ltd")

    @transaction.atomic
    def handle(self, *args, **opts):
        User = get_user_model()
        email = opts["email"].lower()
        if User.objects.filter(email=email).exists():
            raise CommandError(f"User {email} already exists.")
        password = opts["password"] or secrets.token_urlsafe(12)
        user = User.objects.create_user(email=email, password=password, first_name="Demo", last_name="Owner")
        business = create_business(owner=user, name=opts["name"], state="27", load_sample_data=True)

        with business_context(business):
            today = timezone.localdate()
            supplier = Party.objects.get(name__startswith="Prime Stationers")
            intra = Party.objects.get(name="Sharma Traders")
            inter = Party.objects.get(name__startswith="Delta Enterprises")
            items = {i.sku: i for i in Item.objects.all()}

            def line(sku, qty, rate=None):
                it = items[sku]
                return LineData(
                    item_id=it.pk, description=it.name, quantity=D(qty), rate=rate if rate is not None else it.selling_price,
                    unit=it.unit.symbol, hsn_sac=it.hsn_sac, tax_rate=it.gst_rate,
                )

            bill = purchase_services.save_draft(
                business=business, user=user, party=supplier, date=today - timedelta(days=20),
                lines=[line("NB-A4", 200, D("44")), line("PEN-BL", 1000, D("3.80"))],
                supplier_invoice_no="PS/26/0042", additional_charges=D("150"),
            )
            purchase_services.finalize_bill(business=business, bill_id=bill.pk, user=user)

            inv1 = save_draft(
                business=business, user=user, party=intra, date=today - timedelta(days=12),
                lines=[line("NB-A4", 30), line("PEN-BL", 100, D("9")), line("SRV-INST", 2)], doc_type=INVOICE,
            )
            inv1 = finalize_invoice(business=business, invoice_id=inv1.pk, user=user, received_amount=D("1000"))
            inv2 = save_draft(
                business=business, user=user, party=inter, date=today - timedelta(days=5),
                lines=[line("PAP-A4", 10), line("INK-01", 2)], doc_type=INVOICE,
            )
            finalize_invoice(business=business, invoice_id=inv2.pk, user=user)
            record_payment(
                business=business, party=intra, direction="in", amount=inv1.grand_total - D("1000"),
                mode="upi", allocations=[(inv1, inv1.grand_total - D("1000"))], user=user,
            )
            record_expense(
                business=business, category=Account.objects.get(code="6100"),
                paid_from=Account.objects.get(system_code="CASH"), amount=D("5000"), date=today - timedelta(days=3),
                payee="Landlord", notes="Shop rent", user=user,
            )
            tb = trial_balance(business)
            if not tb["balanced"]:
                raise CommandError("Trial balance does not balance. Aborting.")

        self.stdout.write(self.style.SUCCESS(f"Demo business '{business.name}' ready (id={business.pk})."))
        self.stdout.write(f"  Login: {email}")
        self.stdout.write(f"  Password: {password}")
        self.stdout.write(f"  Trial balance: Dr {tb['total_debit']} = Cr {tb['total_credit']}")

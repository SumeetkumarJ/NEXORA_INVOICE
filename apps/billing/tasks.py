import logging

from django.core.mail import EmailMessage
from django.db.models import F
from django.template.loader import render_to_string
from django.utils import timezone

from apps.core.documents import POSTED
from apps.core.tasking import shared_task
from apps.core.tenancy import business_context

from .models import INVOICE, Invoice, InvoiceItem
from .pdf import build_print_context, render_pdf

logger = logging.getLogger(__name__)


def render_document_html(invoice, items, business, template="billing/print.html", thermal=False) -> str:
    return render_to_string(template, build_print_context(invoice, items, business, thermal=thermal))


@shared_task
def notify_document_posted(business_id: int, invoice_id: int) -> bool:
    """Email the party a copy of a posted invoice (best effort, idempotent)."""
    from apps.tenants.models import Business

    business = Business.objects.get(pk=business_id)
    with business_context(business):
        invoice = Invoice.all_objects.select_related("party").filter(business=business, pk=invoice_id).first()
        if invoice is None or invoice.status != POSTED or not invoice.party.email:
            return False
        items = list(InvoiceItem.all_objects.filter(invoice=invoice).order_by("position", "id"))
        message = EmailMessage(
            subject=f"{invoice.label} {invoice.number} from {business.name}",
            body=(
                f"Dear {invoice.party.name},\n\nPlease find {invoice.label.lower()} {invoice.number} "
                f"for {business.currency_symbol}{invoice.grand_total}.\n\nThank you,\n{business.name}"
            ),
            to=[invoice.party.email],
        )
        pdf = render_pdf(render_document_html(invoice, items, business))
        if pdf:
            message.attach(f"{invoice.number}.pdf", pdf, "application/pdf")
        try:
            message.send(fail_silently=False)
        except Exception:
            logger.exception("Could not email %s", invoice.number)
            return False
        return True


@shared_task
def mark_overdue_notifications() -> int:
    """Nightly: count overdue invoices per business and log them (hook for reminders)."""
    from apps.tenants.models import Business

    today = timezone.localdate()
    total = 0
    for business in Business.objects.filter(is_active=True):
        with business_context(business):
            overdue = Invoice.all_objects.filter(
                business=business, doc_type=INVOICE, status=POSTED, due_date__lt=today
            ).exclude(amount_paid__gte=F("grand_total"))
            count = overdue.count()
            if count:
                logger.info("Business %s has %s overdue invoices", business.pk, count)
            total += count
    return total


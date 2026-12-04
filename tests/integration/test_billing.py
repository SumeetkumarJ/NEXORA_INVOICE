"""Invoice finalization: numbering, stock, double entry, returns, voids."""
from datetime import date
from decimal import Decimal as D

import pytest

from apps.billing.models import CREDIT_NOTE, INVOICE, QUOTATION, Invoice, InvoiceItem
from apps.billing.services import (
    convert_quotation,
    delete_draft,
    finalize_invoice,
    save_draft,
    update_posted_invoice,
    void_document,
)
from apps.core.documents import DRAFT, POSTED, VOID
from apps.core.exceptions import (
    InsufficientStock,
    InvalidStateTransition,
    NexoraError,
    PeriodLocked,
    PlanLimitExceeded,
    TotalsMismatch,
    ValidationFailed,
)
from apps.inventory.models import Item, StockLedger
from apps.inventory.services import reconcile_stock
from apps.ledger.models import JournalLine
from apps.ledger.services import account_ledger, get_account, party_balance, trial_balance
from tests.factories import TODAY, line, make_item, make_party

pytestmark = pytest.mark.django_db


def sale(business, owner, party, lines, **kw):
    inv = save_draft(business=business, user=owner, party=party, date=kw.pop("date", TODAY), lines=lines, **kw)
    return finalize_invoice(business=business, invoice_id=inv.pk, user=owner)


def journal_for(inv):
    rows = JournalLine.all_objects.filter(entry=inv.journal_entry).select_related("account")
    return {(r.account.system_code, "Dr" if r.debit else "Cr"): (r.debit or r.credit) for r in rows}


@pytest.fixture
def setup(business, owner):
    item = make_item(business, "Pen", sell="100", buy="60", gst="18", stock="50", user=owner)
    customer = make_party(business, "Local Customer", state="27", user=owner)
    return item, customer


def test_intra_state_invoice_posts_exact_journal(business, owner, setup):
    item, customer = setup
    inv = sale(business, owner, customer, [line(item, "2")])
    assert inv.number == "INV-2026-27-0001"
    assert inv.status == POSTED
    assert (inv.subtotal, inv.cgst, inv.sgst, inv.igst, inv.grand_total) == (
        D("200.00"), D("18.00"), D("18.00"), D("0.00"), D("236.00"),
    )
    assert journal_for(inv) == {
        ("AR", "Dr"): D("236.00"), ("SALES", "Cr"): D("200.00"),
        ("OUTPUT_CGST", "Cr"): D("18.00"), ("OUTPUT_SGST", "Cr"): D("18.00"),
        ("COGS", "Dr"): D("120.00"), ("INVENTORY", "Cr"): D("120.00"),
    }
    item.refresh_from_db()
    assert item.current_stock == D("48.000")
    assert inv.cost_of_goods == D("120.00")
    assert party_balance(business, customer) == D("236.00")
    assert trial_balance(business)["balanced"]


def test_inter_state_invoice_uses_igst(business, owner, setup):
    item, _ = setup
    far = make_party(business, "Karnataka Buyer", state="29", user=owner)
    inv = sale(business, owner, far, [line(item, "1")])
    assert (inv.cgst, inv.sgst, inv.igst) == (D("0.00"), D("0.00"), D("18.00"))
    assert journal_for(inv)[("OUTPUT_IGST", "Cr")] == D("18.00")
    assert ("OUTPUT_CGST", "Cr") not in journal_for(inv)


def test_round_off_is_posted_and_balanced(business, owner, setup):
    item, customer = setup
    inv = sale(business, owner, customer, [line(item, "1", rate="100.50")])
    assert inv.grand_total == D("119.00") and inv.round_off == D("0.41")
    assert journal_for(inv)[("ROUND_OFF", "Cr")] == D("0.41")
    assert journal_for(inv)[("AR", "Dr")] == D("119.00")
    assert trial_balance(business)["balanced"]


def test_numbers_are_sequential_and_failures_do_not_burn_numbers(business, owner, setup):
    item, customer = setup
    assert sale(business, owner, customer, [line(item, "1")]).number.endswith("0001")
    too_many = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1000")])
    with pytest.raises(InsufficientStock):
        finalize_invoice(business=business, invoice_id=too_many.pk, user=owner)
    Invoice.all_objects.filter(pk=too_many.pk).delete()
    InvoiceItem.all_objects.filter(invoice_id=too_many.pk).delete()
    assert sale(business, owner, customer, [line(item, "1")]).number.endswith("0002")  # no gap


def test_numbering_restarts_each_financial_year(business, owner, setup):
    item, customer = setup
    a = sale(business, owner, customer, [line(item, "1")], date=date(2026, 3, 31))  # FY 2025-26
    b = sale(business, owner, customer, [line(item, "1")], date=date(2026, 4, 1))  # FY 2026-27
    c = sale(business, owner, customer, [line(item, "1")], date=date(2026, 4, 2))
    assert (a.number, b.number, c.number) == ("INV-2025-26-0001", "INV-2026-27-0001", "INV-2026-27-0002")


def test_custom_prefix_and_format(business, owner, setup):
    item, customer = setup
    business.number_prefixes = {"invoice": "TAX"}
    business.number_format = "{prefix}/{fy}/{seq:05d}"
    business.save()
    assert sale(business, owner, customer, [line(item, "1")]).number == "TAX/2026-27/00001"


def test_insufficient_stock_blocks_and_rolls_back_everything(business, owner, setup):
    item, customer = setup
    draft = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "51")])
    with pytest.raises(InsufficientStock) as exc:
        finalize_invoice(business=business, invoice_id=draft.pk, user=owner)
    assert exc.value.available == D("50.000")
    draft.refresh_from_db()
    assert draft.status == DRAFT and draft.number == ""
    assert not JournalLine.all_objects.filter(business=business, entry__source_type="invoice").exists()
    item.refresh_from_db()
    assert item.current_stock == D("50.000")


def test_negative_stock_allowed_when_business_permits(business, owner, setup):
    item, customer = setup
    business.allow_negative_stock = True
    business.save()
    inv = sale(business, owner, customer, [line(item, "60")])
    item.refresh_from_db()
    assert inv.status == POSTED and item.current_stock == D("-10.000")


def test_same_item_on_two_lines_is_checked_in_total(business, owner, setup):
    item, customer = setup
    draft = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "30"), line(item, "30")])
    with pytest.raises(InsufficientStock):
        finalize_invoice(business=business, invoice_id=draft.pk, user=owner)


def test_service_items_do_not_touch_stock(business, owner, setup):
    _, customer = setup
    service = make_item(business, "Consulting", sell="500", gst="18", track=False)
    inv = sale(business, owner, customer, [line(service, "2")])
    assert StockLedger.all_objects.filter(business=business, item=service).count() == 0
    assert ("COGS", "Dr") not in journal_for(inv)
    assert inv.grand_total == D("1180.00")


def test_payment_received_with_the_invoice(business, owner, setup):
    item, customer = setup
    inv = sale(business, owner, customer, [line(item, "2")], )
    # counter payment path
    inv2_draft = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")])
    inv2 = finalize_invoice(business=business, invoice_id=inv2_draft.pk, user=owner, received_amount=D("100"))
    assert inv2.amount_paid == D("100.00") and inv2.balance_due == D("18.00")
    cash = get_account(business, "CASH")
    assert account_ledger(business, cash)["closing"] == D("100.00")
    assert party_balance(business, customer) == inv.grand_total + D("18.00")
    assert trial_balance(business)["balanced"]


def test_received_amount_cannot_exceed_total(business, owner, setup):
    item, customer = setup
    draft = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")])
    with pytest.raises(ValidationFailed):
        finalize_invoice(business=business, invoice_id=draft.pk, user=owner, received_amount=D("500"))
    draft.refresh_from_db()
    assert draft.status == DRAFT


def test_tampered_totals_are_caught_at_posting(business, owner, setup):
    item, customer = setup
    draft = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")])
    Invoice.all_objects.filter(pk=draft.pk).update(grand_total=D("1.00"), amount_paid=D("0.00"))
    with pytest.raises(TotalsMismatch):
        finalize_invoice(business=business, invoice_id=draft.pk, user=owner)


def test_only_drafts_can_be_finalized_or_edited(business, owner, setup):
    item, customer = setup
    inv = sale(business, owner, customer, [line(item, "1")])
    with pytest.raises(InvalidStateTransition):
        finalize_invoice(business=business, invoice_id=inv.pk, user=owner)
    with pytest.raises(InvalidStateTransition):
        save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "5")], invoice=inv)
    with pytest.raises(InvalidStateTransition):
        delete_draft(business=business, invoice_id=inv.pk)


def test_editing_a_draft_replaces_lines_and_recomputes(business, owner, setup):
    item, customer = setup
    draft = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")])
    again = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "3")], invoice=draft)
    assert again.pk == draft.pk and again.grand_total == D("354.00")
    assert InvoiceItem.all_objects.filter(invoice=draft).count() == 1


def test_period_lock_blocks_finalize(business, owner, setup):
    item, customer = setup
    draft = save_draft(business=business, user=owner, party=customer, date=date(2026, 3, 1), lines=[line(item, "1")])
    business.books_locked_until = date(2026, 3, 31)
    business.save()
    with pytest.raises(PeriodLocked):
        finalize_invoice(business=business, invoice_id=draft.pk, user=owner)


def test_plan_quota_is_enforced(business, owner, setup):
    item, customer = setup
    from apps.tenants.plans import PLAN_LIMITS

    original = PLAN_LIMITS["free"]["max_documents_per_month"]
    PLAN_LIMITS["free"]["max_documents_per_month"] = 2
    try:
        sale(business, owner, customer, [line(item, "1")])
        sale(business, owner, customer, [line(item, "1")])
        draft = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")])
        with pytest.raises(PlanLimitExceeded):
            finalize_invoice(business=business, invoice_id=draft.pk, user=owner)
    finally:
        PLAN_LIMITS["free"]["max_documents_per_month"] = original


# ------------------------------------------------------------------- void
def test_void_reverses_accounting_and_stock(business, owner, setup):
    item, customer = setup
    inv = sale(business, owner, customer, [line(item, "5")])
    voided = void_document(business=business, invoice_id=inv.pk, user=owner, reason="Wrong customer")
    assert voided.status == VOID
    item.refresh_from_db()
    assert item.current_stock == D("50.000")
    assert party_balance(business, customer) == 0
    assert trial_balance(business)["balanced"]
    assert reconcile_stock(business) == []
    with pytest.raises(InvalidStateTransition):
        void_document(business=business, invoice_id=inv.pk, user=owner)


def test_cannot_void_invoice_with_payments_or_credit_notes(business, owner, setup):
    item, customer = setup
    draft = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "2")])
    paid = finalize_invoice(business=business, invoice_id=draft.pk, user=owner, received_amount=D("10"))
    with pytest.raises(NexoraError):
        void_document(business=business, invoice_id=paid.pk, user=owner)

    inv = sale(business, owner, customer, [line(item, "2")])
    cn = save_draft(
        business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")],
        doc_type=CREDIT_NOTE, original_invoice=inv,
    )
    finalize_invoice(business=business, invoice_id=cn.pk, user=owner)
    with pytest.raises(NexoraError):
        void_document(business=business, invoice_id=inv.pk, user=owner)


# ----------------------------------------------------------- credit notes
def test_credit_note_mirrors_the_invoice_and_returns_stock(business, owner, setup):
    item, customer = setup
    inv = sale(business, owner, customer, [line(item, "2")])
    cn_draft = save_draft(
        business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")],
        doc_type=CREDIT_NOTE, original_invoice=inv,
    )
    cn = finalize_invoice(business=business, invoice_id=cn_draft.pk, user=owner)
    assert cn.number == "CN-2026-27-0001"
    assert journal_for(cn) == {
        ("AR", "Cr"): D("118.00"), ("SALES_RETURNS", "Dr"): D("100.00"),
        ("OUTPUT_CGST", "Dr"): D("9.00"), ("OUTPUT_SGST", "Dr"): D("9.00"),
        ("COGS", "Cr"): D("60.00"), ("INVENTORY", "Dr"): D("60.00"),
    }
    item.refresh_from_db()
    inv.refresh_from_db()
    assert item.current_stock == D("49.000")
    assert inv.amount_paid == D("118.00") and cn.amount_paid == D("118.00")
    assert party_balance(business, customer) == D("118.00")
    assert trial_balance(business)["balanced"]


def test_credit_note_cannot_exceed_quantity_sold(business, owner, setup):
    item, customer = setup
    inv = sale(business, owner, customer, [line(item, "2")])
    first = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "2")],
                       doc_type=CREDIT_NOTE, original_invoice=inv)
    finalize_invoice(business=business, invoice_id=first.pk, user=owner)
    second = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")],
                        doc_type=CREDIT_NOTE, original_invoice=inv)
    with pytest.raises(ValidationFailed):
        finalize_invoice(business=business, invoice_id=second.pk, user=owner)


def test_credit_note_party_must_match_original(business, owner, setup):
    item, customer = setup
    inv = sale(business, owner, customer, [line(item, "1")])
    stranger = make_party(business, "Stranger")
    with pytest.raises(ValidationFailed):
        save_draft(business=business, user=owner, party=stranger, date=TODAY, lines=[line(item, "1")],
                   doc_type=CREDIT_NOTE, original_invoice=inv)


def test_voiding_a_credit_note_restores_the_invoice_balance(business, owner, setup):
    item, customer = setup
    inv = sale(business, owner, customer, [line(item, "2")])
    cn = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")],
                    doc_type=CREDIT_NOTE, original_invoice=inv)
    cn = finalize_invoice(business=business, invoice_id=cn.pk, user=owner)
    void_document(business=business, invoice_id=cn.pk, user=owner)
    inv.refresh_from_db()
    item.refresh_from_db()
    assert inv.amount_paid == 0 and item.current_stock == D("48.000")
    assert trial_balance(business)["balanced"]


# --------------------------------------------------------------- quotation
def test_quotation_has_no_accounting_effect_and_converts(business, owner, setup):
    item, customer = setup
    q = sale(business, owner, customer, [line(item, "4")], doc_type=QUOTATION)
    assert q.number == "QT-2026-27-0001" and q.journal_entry_id is None
    assert StockLedger.all_objects.filter(business=business, source_type="quotation").count() == 0
    assert party_balance(business, customer) == 0
    invoice = convert_quotation(business=business, quotation_id=q.pk, user=owner)
    q.refresh_from_db()
    assert q.status == "converted" and invoice.doc_type == INVOICE and invoice.status == DRAFT
    assert invoice.grand_total == q.grand_total
    with pytest.raises(InvalidStateTransition):
        convert_quotation(business=business, quotation_id=q.pk, user=owner)


def test_stock_ledger_always_reconciles(business, owner, setup):
    item, customer = setup
    for qty in ("3", "7", "1.5"):
        sale(business, owner, customer, [line(item, qty)])
    assert reconcile_stock(business) == []
    assert Item.all_objects.get(pk=item.pk).current_stock == D("38.500")


def test_update_posted_invoice_multiple_times_and_void_keeps_books_balanced(business, owner, setup):
    item, customer = setup
    inv = sale(business, owner, customer, [line(item, "2")])
    inv = update_posted_invoice(
        business=business, user=owner, invoice=inv, party=customer, date=TODAY, lines=[line(item, "5")],
        number="INV-EDITED-1",
    )
    item.refresh_from_db()
    assert inv.number == "INV-EDITED-1" and item.current_stock == D("45.000")
    assert party_balance(business, customer) == D("590.00")
    assert trial_balance(business)["balanced"]
    assert reconcile_stock(business) == []

    inv = update_posted_invoice(
        business=business, user=owner, invoice=inv, party=customer, date=TODAY, lines=[line(item, "1")],
    )
    item.refresh_from_db()
    assert item.current_stock == D("49.000")
    assert party_balance(business, customer) == D("118.00")
    assert trial_balance(business)["balanced"]
    assert reconcile_stock(business) == []

    void_document(business=business, invoice_id=inv.pk, user=owner, reason="Cancel after edits")
    item.refresh_from_db()
    assert item.current_stock == D("50.000")
    assert party_balance(business, customer) == 0
    assert trial_balance(business)["balanced"]
    assert reconcile_stock(business) == []


def test_update_posted_invoice_preserves_payments_and_guards_total(business, owner, setup):
    item, customer = setup
    draft = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "2")])
    inv = finalize_invoice(business=business, invoice_id=draft.pk, user=owner, received_amount=D("100"))
    updated = update_posted_invoice(
        business=business, user=owner, invoice=inv, party=customer, date=TODAY, lines=[line(item, "3")],
    )
    assert updated.amount_paid == D("100.00") and updated.balance_due == D("254.00")
    assert party_balance(business, customer) == D("254.00")
    assert trial_balance(business)["balanced"]

    with pytest.raises(ValidationFailed):
        update_posted_invoice(
            business=business, user=owner, invoice=updated, party=customer, date=TODAY, lines=[line(item, "0.5")],
        )

"""HTTP-level flows through the real URLconf, templates and middleware."""
from decimal import Decimal as D

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.billing.models import Invoice
from apps.inventory.models import Item, StockLedger
from apps.ledger.models import Account, JournalEntry
from apps.parties.models import Party
from apps.tenants.models import Business, Membership
from tests.factories import PASSWORD, make_item, make_party

pytestmark = pytest.mark.django_db


def row(index=0, item="", qty="1", rate="100", tax="18", description="", **extra):
    data = {
        f"items-{index}-item": item, f"items-{index}-description": description, f"items-{index}-hsn_sac": "",
        f"items-{index}-quantity": qty, f"items-{index}-unit": "", f"items-{index}-rate": rate,
        f"items-{index}-discount_percent": "0", f"items-{index}-discount_amount": "0",
        f"items-{index}-tax_rate": tax, f"items-{index}-cess_rate": "0",
    }
    data.update(extra)
    return data


def invoice_post(party, rows, action="post", **extra):
    data = {
        "party": party.pk, "date": "2026-06-15", "due_date": "", "place_of_supply": "", "additional_charges": "",
        "notes": "", "terms": "", "warehouse": "", "received_amount": "", "payment_mode": "cash",
        "payment_account": "", "payment_reference": "", "action": action,
    }
    for r in rows:
        data.update(r)
    data.update(extra)
    return data


# ------------------------------------------------------------------ auth
def test_signup_creates_user_business_and_seeds(client):
    response = client.post(reverse("accounts:signup"), {
        "full_name": "Priya Nair", "email": "Priya@Example.com", "password": PASSWORD, "business_name": "Priya Stores",
        "state": "29", "gstin": "", "load_sample_data": "on",
    })
    assert response.status_code == 302
    user = get_user_model().objects.get(email="priya@example.com")  # email normalised to lower case
    business = Business.objects.get(name="Priya Stores")
    assert Membership.objects.get(user=user, business=business).role == "owner"
    assert Account.all_objects.filter(business=business).count() > 30
    assert Item.all_objects.filter(business=business).exists() and Party.all_objects.filter(business=business).exists()
    assert client.get(reverse("core:dashboard")).status_code == 200


def test_signup_rejects_duplicate_email_and_bad_gstin(client, owner):
    page = client.post(reverse("accounts:signup"), {
        "full_name": "X", "email": "owner@example.com", "password": PASSWORD, "business_name": "B", "state": "27",
        "gstin": "27AAPFU0939F1ZX",
    })
    assert page.status_code == 200
    body = page.content.decode()
    assert "already exists" in body and "valid 15-character GSTIN" in body


def test_login_logout_and_open_redirect_protection(client, owner, business):
    bad = client.post(reverse("accounts:login"), {"email": "owner@example.com", "password": "wrong"})
    assert bad.status_code == 200 and "Invalid email or password" in bad.content.decode()
    ok = client.post(reverse("accounts:login"), {"email": "OWNER@example.com", "password": PASSWORD, "next": "https://evil.example/"})
    assert ok.status_code == 302 and ok["Location"] == reverse("core:dashboard")
    assert client.post(reverse("accounts:logout")).status_code == 302
    assert client.get(reverse("core:dashboard")).status_code == 302
    assert client.get(reverse("accounts:logout")).status_code == 405  # logout must be POST


def test_health_endpoint_is_public(client):
    response = client.get(reverse("core:health"))
    assert response.status_code == 200 and response.json() == {"status": "ok", "database": True}


# --------------------------------------------------------------- masters
def test_create_party_with_opening_balance_posts_to_ledger(owner_client, business):
    response = owner_client.post(reverse("parties:create"), {
        "name": "Opening Co", "party_type": "customer", "credit_limit": "0", "credit_days": "0", "opening_balance": "750",
        "opening_balance_type": "DR", "is_active": "on", "gstin": "", "state": "27",
    })
    assert response.status_code == 302
    party = Party.all_objects.get(name="Opening Co")
    assert party.business_id == business.pk
    assert JournalEntry.all_objects.filter(business=business, source_type="party_opening", source_id=party.pk).count() == 1
    listing = owner_client.get(reverse("parties:list")).content.decode()
    assert "Opening Co" in listing and "750.00 Dr" in listing


def test_party_form_validates_gstin(owner_client):
    response = owner_client.post(reverse("parties:create"), {
        "name": "Bad GST", "party_type": "customer", "credit_limit": "0", "credit_days": "0", "opening_balance": "0",
        "opening_balance_type": "DR", "gstin": "NOTAGSTIN",
    })
    assert response.status_code == 200 and "valid 15-character GSTIN" in response.content.decode()
    assert not Party.all_objects.filter(name="Bad GST").exists()


def test_create_item_with_opening_stock_and_duplicate_sku(owner_client, business):
    from apps.inventory.models import Unit

    pcs = Unit.all_objects.get(business=business, symbol="PCS")
    payload = {
        "name": "Marker", "item_type": "product", "sku": "MRK-1", "unit": pcs.pk, "purchase_price": "20", "selling_price": "35",
        "mrp": "40", "gst_rate": "12.00", "cess_rate": "0", "track_inventory": "on", "opening_stock": "25",
        "reorder_level": "5", "is_active": "on",
    }
    assert owner_client.post(reverse("inventory:items:create"), payload).status_code == 302
    item = Item.all_objects.get(sku="MRK-1")
    assert item.current_stock == D("25.000")
    assert StockLedger.all_objects.filter(item=item, movement_type="opening").count() == 1
    again = owner_client.post(reverse("inventory:items:create"), payload)
    assert again.status_code == 200 and "already uses this sku" in again.content.decode()


def test_cannot_delete_party_with_history(owner_client, business, owner):
    party = make_party(business, "Has History", opening="100", user=owner)
    response = owner_client.post(reverse("parties:delete", args=[party.pk]), follow=True)
    assert Party.all_objects.filter(pk=party.pk).exists()
    assert "cannot be deleted" in response.content.decode()


def test_htmx_list_returns_partial_only(owner_client, business):
    make_party(business, "Findable")
    full = owner_client.get(reverse("parties:list")).content.decode()
    partial = owner_client.get(reverse("parties:list"), {"q": "Find"}, headers={"HX-Request": "true", "HX-Target": "crud-table"}).content.decode()
    assert "<html" in full and "<html" not in partial and "Findable" in partial


# --------------------------------------------------------------- invoices
@pytest.fixture
def shop(business, owner):
    item = make_item(business, "Pen", sell="100", buy="60", gst="18", stock="50", user=owner)
    customer = make_party(business, "Walk-in", user=owner)
    return item, customer


def test_create_and_post_invoice_via_form(owner_client, business, shop):
    item, customer = shop
    response = owner_client.post(reverse("billing:create"), invoice_post(customer, [row(0, item=item.pk, qty="2")]))
    invoice = Invoice.all_objects.get(business=business)
    assert response.status_code == 302 and response["Location"] == reverse("billing:detail", args=[invoice.pk])
    assert invoice.number == "INV-2026-27-0001" and invoice.grand_total == D("236.00") and invoice.status == "posted"
    detail = owner_client.get(response["Location"]).content.decode()
    assert "INV-2026-27-0001" in detail and "Two Hundred Thirty Six Rupees Only" in detail


def test_form_accepts_gaps_in_row_indexes_and_blank_rows(owner_client, business, shop):
    item, customer = shop
    rows = [row(5, item=item.pk, qty="1"), row(2, item=item.pk, qty="3"), row(9, qty="", rate="", tax="")]
    owner_client.post(reverse("billing:create"), invoice_post(customer, rows, action="draft"))
    invoice = Invoice.all_objects.get(business=business)
    assert invoice.status == "draft" and invoice.items.model.all_objects.filter(invoice=invoice).count() == 2
    assert invoice.grand_total == D("472.00")  # 4 x 100 + 18%


def test_invalid_row_shows_errors_and_creates_nothing(owner_client, business, shop):
    item, customer = shop
    response = owner_client.post(reverse("billing:create"), invoice_post(customer, [row(0, item=item.pk, qty="0")]))
    assert response.status_code == 200
    assert Invoice.all_objects.filter(business=business).count() == 0
    assert "quantity" in response.content.decode().lower()


def test_posting_without_stock_keeps_the_draft(owner_client, business, shop):
    item, customer = shop
    response = owner_client.post(reverse("billing:create"), invoice_post(customer, [row(0, item=item.pk, qty="999")]), follow=True)
    invoice = Invoice.all_objects.get(business=business)
    assert invoice.status == "draft"
    assert "Insufficient stock" in response.content.decode()


def test_free_text_line_and_service_without_item(owner_client, business, shop):
    _, customer = shop
    owner_client.post(reverse("billing:create"), invoice_post(customer, [row(0, description="Delivery charge", qty="1", rate="250", tax="0")]))
    invoice = Invoice.all_objects.get(business=business)
    assert invoice.grand_total == D("250.00") and invoice.status == "posted"


def test_counter_payment_and_follow_up_payment(owner_client, business, shop):
    item, customer = shop
    owner_client.post(reverse("billing:create"), invoice_post(customer, [row(0, item=item.pk, qty="1")], received_amount="50"))
    invoice = Invoice.all_objects.get(business=business)
    assert invoice.amount_paid == D("50.00")
    response = owner_client.post(reverse("billing:payment", args=[invoice.pk]), {
        "amount": "68", "date": "2026-06-16", "mode": "upi", "account": "", "reference": "UPI123",
    })
    assert response.status_code == 302
    invoice.refresh_from_db()
    assert invoice.balance_due == 0


def test_edit_posted_and_void_via_http(owner_client, business, shop):
    item, customer = shop
    owner_client.post(reverse("billing:create"), invoice_post(customer, [row(0, item=item.pk, qty="1")]))
    invoice = Invoice.all_objects.get(business=business)
    detail = owner_client.get(reverse("billing:detail", args=[invoice.pk])).content.decode()
    assert f'href="{reverse("billing:edit", args=[invoice.pk])}"' in detail
    assert f'action="{reverse("billing:finalize", args=[invoice.pk])}"' not in detail

    edit = owner_client.get(reverse("billing:edit", args=[invoice.pk]))
    assert edit.status_code == 200
    update_resp = owner_client.post(
        reverse("billing:edit", args=[invoice.pk]),
        invoice_post(customer, [row(0, item=item.pk, qty="3")], number="0007/26-27"),
    )
    assert update_resp.status_code == 302
    invoice.refresh_from_db()
    item.refresh_from_db()
    assert invoice.number == "0007/26-27" and invoice.grand_total == D("354.00")
    assert item.current_stock == D("47.000")

    assert owner_client.post(reverse("billing:void", args=[invoice.pk]), {"reason": "typo"}).status_code == 302
    invoice.refresh_from_db()
    item.refresh_from_db()
    assert invoice.status == "void" and item.current_stock == D("50.000")
    assert owner_client.get(reverse("billing:edit", args=[invoice.pk])).status_code == 302  # voided is locked


def test_custom_invoice_number_slot_and_duplicate_rejected(owner_client, business, shop):
    item, customer = shop
    resp = owner_client.post(
        reverse("billing:create"),
        invoice_post(customer, [row(0, item=item.pk, qty="1")], number="CUSTOM-001"),
    )
    assert resp.status_code == 302
    assert Invoice.all_objects.get(business=business).number == "CUSTOM-001"
    dup = owner_client.post(
        reverse("billing:create"),
        invoice_post(customer, [row(0, item=item.pk, qty="1")], number="CUSTOM-001"),
    )
    assert dup.status_code == 200 and "already in use" in dup.content.decode()


def test_html_fragments_for_htmx(owner_client, business, shop):
    item, customer = shop
    row_html = owner_client.get(reverse("billing:row"), {"index": "7", "mode": "sale"}).content.decode()
    assert "items-7-quantity" in row_html and "x-data=\"lineRow()\"" in row_html
    results = owner_client.get(reverse("inventory:item_search"), {"q": "pen", "mode": "sale"}).content.decode()
    assert 'data-name="Pen"' in results and 'data-rate="100.00"' in results and 'data-tax="18.00"' in results
    info = owner_client.get(reverse("billing:party_info"), {"party": customer.pk}).content.decode()
    assert "Balance" in info
    assert owner_client.get(reverse("billing:row"), {"index": "abc"}).status_code == 404


def test_print_and_pdf_pages(owner_client, business, shop):
    item, customer = shop
    owner_client.post(reverse("billing:create"), invoice_post(customer, [row(0, item=item.pk, qty="1")]))
    invoice = Invoice.all_objects.get(business=business)
    page = owner_client.get(reverse("billing:print", args=[invoice.pk])).content.decode()
    assert "INV-2026-27-0001" in page and "Amount in words" in page and "CGST" in page
    assert "GST TAX INVOICE" in page and "Net Payable" in page and "Terms and Conditions" in page
    thermal = owner_client.get(reverse("billing:print", args=[invoice.pk]), {"thermal": "1"}).content.decode()
    assert "80mm" in thermal
    pdf = owner_client.get(reverse("billing:pdf", args=[invoice.pk]))
    assert pdf.status_code in (200, 302)


def test_credit_note_form_prefills_from_original(owner_client, business, shop):
    item, customer = shop
    owner_client.post(reverse("billing:create"), invoice_post(customer, [row(0, item=item.pk, qty="2")]))
    invoice = Invoice.all_objects.get(business=business)
    page = owner_client.get(reverse("billing:create"), {"type": "credit_note", "original": invoice.pk})
    html = page.content.decode()
    assert page.status_code == 200 and "Credit note against invoice" in html
    # original lines are pre-filled (JSON inside an HTML attribute, so quotes are escaped)
    assert "&quot;quantity&quot;: &quot;2&quot;" in html


def test_purchase_bill_via_form_updates_stock(owner_client, business, shop):
    item, _ = shop
    supplier = make_party(business, "Vendor", kind="supplier")
    data = {
        "party": supplier.pk, "date": "2026-06-15", "due_date": "", "supplier_invoice_no": "V-1", "supplier_invoice_date": "",
        "place_of_supply": "", "itc_eligible": "on", "additional_charges": "", "notes": "", "warehouse": "", "paid_amount": "",
        "payment_mode": "cash", "payment_account": "", "payment_reference": "", "action": "post",
    }
    data.update(row(0, item=item.pk, qty="10", rate="60"))
    response = owner_client.post(reverse("purchases:create"), data)
    assert response.status_code == 302
    item.refresh_from_db()
    assert item.current_stock == D("60.000")
    assert "PB-2026-27-0001" in owner_client.get(reverse("purchases:list")).content.decode()


def test_expense_and_manual_journal_via_http(owner_client, business):
    rent = Account.all_objects.get(business=business, code="6100")
    cash = Account.all_objects.get(business=business, system_code="CASH")
    assert owner_client.post(reverse("expenses:create"), {
        "date": "2026-06-15", "category": rent.pk, "amount": "1200", "paid_from": cash.pk, "payee": "Landlord",
    }).status_code == 302
    capital = Account.all_objects.get(business=business, system_code="CAPITAL")
    data = {"date": "2026-06-15", "narration": "Seed capital", "lines-0-account": cash.pk, "lines-0-debit": "5000",
            "lines-1-account": capital.pk, "lines-1-credit": "5000"}
    response = owner_client.post(reverse("ledger:journal_create"), data)
    assert response.status_code == 302
    bad = dict(data, **{"lines-1-credit": "4999"})
    page = owner_client.post(reverse("ledger:journal_create"), bad)
    assert page.status_code == 200 and "unbalanced" in page.content.decode()


def test_team_and_settings_management(owner_client, business, owner, django_user_model):
    django_user_model.objects.create_user("clerk@example.com", PASSWORD)
    assert owner_client.post(reverse("tenants:team"), {"email": "clerk@example.com", "role": "biller"}).status_code == 302
    member = Membership.objects.get(user__email="clerk@example.com")
    assert member.role == "biller"
    # the last owner can never be demoted
    own = Membership.objects.get(user=owner, business=business)
    owner_client.post(reverse("tenants:member_update", args=[own.pk]), {"role": "viewer", "active": "1"})
    own.refresh_from_db()
    assert own.role == "owner"
    page = owner_client.get(reverse("tenants:settings"))
    assert page.status_code == 200 and "prefix_invoice" in page.content.decode()


def test_dashboard_and_all_navigation_pages_render(owner_client, business, shop):
    item, customer = shop
    owner_client.post(reverse("billing:create"), invoice_post(customer, [row(0, item=item.pk, qty="1")]))
    names = [
        "core:dashboard", "billing:list", "billing:create", "purchases:list", "purchases:create", "payments:list",
        "payments:create", "payments:transfer", "expenses:list", "expenses:create", "parties:list", "parties:create",
        "inventory:items:list", "inventory:items:create", "inventory:units:list", "inventory:categories:list",
        "inventory:warehouses:list", "inventory:low_stock", "inventory:adjustments", "inventory:adjustment_create",
        "inventory:transfer_create", "ledger:accounts", "ledger:account_create", "ledger:journal_list",
        "ledger:journal_create", "reports:index", "tenants:settings", "tenants:team", "tenants:new", "tenants:select",
    ]
    for name in names:
        assert owner_client.get(reverse(name)).status_code == 200, name
    for doc_type in ("quotation", "credit_note"):
        assert owner_client.get(reverse("billing:list"), {"type": doc_type}).status_code == 200
    for doc_type in ("order", "debit_note"):
        assert owner_client.get(reverse("purchases:list"), {"type": doc_type}).status_code == 200

from datetime import date
from decimal import Decimal as D

import pytest
from django.urls import reverse

from apps.billing.services import finalize_invoice, save_draft
from apps.core.export import _cell
from apps.purchases.services import finalize_bill
from apps.purchases.services import save_draft as save_bill
from apps.reports import services as svc
from apps.reports.services import Total
from tests.factories import TODAY, line, make_item, make_party, make_supplier

pytestmark = pytest.mark.django_db
START, END = date(2026, 4, 1), date(2027, 3, 31)


@pytest.fixture
def world(business, owner):
    item = make_item(business, "Pen", sell="100", buy="60", gst="18", stock="50", user=owner)
    customer = make_party(business, "Local Customer", state="27", user=owner)
    supplier = make_supplier(business, "Paper Mart", user=owner)
    inv = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "2")])
    inv = finalize_invoice(business=business, invoice_id=inv.pk, user=owner)
    return item, customer, supplier, inv


def totals_of(report):
    return {next(cell for cell in r.cells if isinstance(cell, str) and cell): r.cells for r in report.rows if isinstance(r, Total)}


def test_trial_balance_report_balances(business, world):
    report = svc.report_trial_balance(business, END)
    assert report.balanced is True
    total = totals_of(report)["Total"]
    assert total[3] == total[4]


def test_profit_and_loss_figures(business, world):
    report = svc.report_profit_and_loss(business, START, END)
    t = totals_of(report)
    assert t["Total Income"][2] == D("200.00")
    assert t["Total Cost of Goods Sold"][2] == D("120.00")
    assert t["Gross Profit"][2] == D("80.00")
    assert t["Net Profit / (Loss)"][2] == D("80.00")


def test_balance_sheet_balances_and_includes_current_earnings(business, world):
    report = svc.report_balance_sheet(business, END)
    assert report.balanced is True
    t = totals_of(report)
    assert t["Total Assets"][2] == D("3116.00")  # receivable 236 + inventory 2880
    assert t["Total Liabilities + Equity + Earnings"][2] == D("3116.00")


def test_receivables_ageing_buckets(business, world):
    _, customer, _, inv = world
    report = svc.report_aging(business, "receivable", date(2026, 7, 20))  # 35 days past the 15 Jun due date
    row = next(r for r in report.rows if isinstance(r, list) and r[0] == customer.name)
    assert row[3] == inv.grand_total and row[6] == inv.grand_total
    current = svc.report_aging(business, "receivable", date(2026, 6, 15))
    row = next(r for r in current.rows if isinstance(r, list) and r[0] == customer.name)
    assert row[1] == inv.grand_total  # not yet due


def test_party_balances_report(business, world):
    _, customer, supplier, inv = world
    bill = save_bill(business=business, user=None, party=supplier, date=TODAY, lines=[line(world[0], "10", rate="50")])
    finalize_bill(business=business, bill_id=bill.pk)
    report = svc.report_party_balances(business, END)
    t = totals_of(report)["Total"]
    assert t[3] == inv.grand_total and t[4] == D("590.00")


def test_sales_register_and_item_margin(business, owner, world):
    item, customer, _, inv = world
    report = svc.report_sales_register(business, START, END)
    total = totals_of(report)["Net total"]
    assert total[5] == D("200.00") and total[6] == D("36.00") and total[7] == inv.grand_total
    margin = svc.report_item_sales(business, START, END)
    row = next(r for r in margin.rows if isinstance(r, list))
    assert row[:5] == ["Pen", D("2.000"), D("200.00"), D("120.00"), D("80.00")]


def test_stock_summary_valuation(business, world):
    report = svc.report_stock_summary(business)
    assert totals_of(report)["Total"][5] == D("2880.00")


def test_gst_summary_nets_output_against_itc(business, owner, world):
    item, _, supplier, _ = world
    bill = save_bill(business=business, user=owner, party=supplier, date=TODAY, lines=[line(item, "10", rate="50")])
    finalize_bill(business=business, bill_id=bill.pk, user=owner)
    report = svc.report_gst_summary(business, START, END)
    net = totals_of(report)["Net payable / (refundable)"]
    assert net[1:5] == [D("18.00") - D("45.00"), D("18.00") - D("45.00"), D("0.00"), D("0.00")]


def test_gstr1_b2b_lists_only_registered_parties(business, owner):
    from apps.core.gst import gstin_checksum

    base = "27AABCS1234C1Z"
    registered = make_party(business, "Registered Co", gstin=base + gstin_checksum(base), user=owner)
    walkin = make_party(business, "Walk-in", user=owner)
    item = make_item(business, "Pen", stock="20", user=owner)
    for party in (registered, walkin):
        d = save_draft(business=business, user=owner, party=party, date=TODAY, lines=[line(item, "1")])
        finalize_invoice(business=business, invoice_id=d.pk, user=owner)
    b2b = svc.report_gstr1_b2b(business, START, END)
    assert [r[1] for r in b2b.rows] == ["Registered Co"]
    b2c = svc.report_gstr1_b2c(business, START, END)
    assert len(b2c.rows) == 1 and b2c.rows[0][2] == D("100.00")
    hsn = svc.report_hsn_summary(business, START, END)
    assert hsn.rows[0][4] == D("200.00")


def test_dashboard_metrics(business, world):
    m = svc.dashboard_metrics(business, START, END)
    assert m["sales"] == D("200.00") and m["receivable"] == world[3].grand_total
    assert m["chart_labels"] == ["2026-06"]


def test_every_report_page_renders_and_exports(owner_client, business, world):
    from apps.reports.views import REPORTS

    for slug in REPORTS:
        response = owner_client.get(reverse("reports:view", args=[slug]), {"start": "2026-04-01", "end": "2027-03-31"})
        assert response.status_code == 200, slug
        assert "format=json" in response.content.decode(), slug
        csv = owner_client.get(reverse("reports:view", args=[slug]), {"format": "csv", "start": "2026-04-01", "end": "2027-03-31"})
        assert csv.status_code == 200 and csv["Content-Type"].startswith("text/csv"), slug
        js = owner_client.get(reverse("reports:view", args=[slug]), {"format": "json", "start": "2026-04-01", "end": "2027-03-31"})
        assert js.status_code == 200 and js["Content-Type"].startswith("application/json"), slug
        assert js["Content-Disposition"].endswith('.json"'), slug
        payload = js.json()
        assert payload["report"] == slug and "headers" in payload and "rows" in payload, slug
    xlsx = owner_client.get(reverse("reports:view", args=["trial-balance"]), {"format": "xlsx"})
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"  # xlsx is a zip container
    assert owner_client.get(reverse("reports:view", args=["nope"])).status_code == 404


def test_spreadsheet_export_neutralises_formula_injection():
    assert _cell("=HYPERLINK(\"http://evil\")") == "'=HYPERLINK(\"http://evil\")"
    assert _cell("+1+1") == "'+1+1" and _cell("@SUM(A1)") == "'@SUM(A1)"
    assert _cell(D("-5.00")) == D("-5.00")  # real numbers stay numeric
    assert _cell("Normal text") == "Normal text"


def test_export_requires_export_permission(client, business, django_user_model):
    from apps.tenants.models import Membership

    viewer = django_user_model.objects.create_user("v@example.com", "pw-pw-pw-123")
    Membership.objects.create(user=viewer, business=business, role="viewer")
    client.force_login(viewer)
    s = client.session
    s["active_business_id"] = business.pk
    s.save()
    url = reverse("reports:view", args=["trial-balance"])
    assert client.get(url).status_code == 200
    assert client.get(url, {"format": "csv"}).status_code == 403
    assert client.get(url, {"format": "json"}).status_code == 403

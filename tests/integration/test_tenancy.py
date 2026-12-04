"""Tenant isolation: the property that matters most in a shared-schema SaaS."""
import pytest
from django.urls import reverse

from apps.billing.models import Invoice
from apps.billing.services import finalize_invoice, save_draft
from apps.core.exceptions import ValidationFailed
from apps.core.tenancy import business_context
from apps.inventory.models import Item
from apps.ledger.models import Account, JournalEntry
from apps.parties.models import Party
from apps.tenants.models import Membership
from tests.factories import PASSWORD, TODAY, line, make_item, make_party

pytestmark = pytest.mark.django_db


def test_manager_fails_closed_without_a_business(business):
    make_party(business)
    assert Party.objects.count() == 0  # no tenant context -> nothing visible
    assert Party.all_objects.count() == 1


def test_manager_filters_to_current_business(business, other_business):
    make_party(business, "A-cust")
    make_party(other_business, "B-cust")
    with business_context(business):
        assert [p.name for p in Party.objects.all()] == ["A-cust"]
    with business_context(other_business):
        assert [p.name for p in Party.objects.all()] == ["B-cust"]


def test_chart_of_accounts_is_per_business(business, other_business):
    with business_context(business):
        assert Account.objects.filter(system_code="AR").count() == 1
    assert Account.all_objects.filter(system_code="AR").count() == 2


def test_save_without_business_context_is_refused(db):
    with pytest.raises(ValueError):
        Party(name="Nobody").save()


def test_cannot_invoice_another_businesses_party_or_item(business, other_business, owner):
    mine = make_item(business, "Mine")
    theirs_party = make_party(other_business, "Theirs")
    with pytest.raises(ValidationFailed):
        save_draft(business=business, user=owner, party=theirs_party, date=TODAY, lines=[line(mine)])
    my_party = make_party(business, "Mine too")
    foreign_item = make_item(other_business, "Foreign")
    with pytest.raises(ValidationFailed):
        save_draft(business=business, user=owner, party=my_party, date=TODAY, lines=[line(foreign_item)])


def test_http_cannot_open_other_tenants_records(owner_client, business, other_business, other_owner):
    theirs = make_party(other_business, "Secret Co")
    their_item = make_item(other_business, "Secret Item")
    their_invoice = save_draft(
        business=other_business, user=other_owner, party=theirs, date=TODAY, lines=[line(their_item)]
    )
    assert owner_client.get(reverse("parties:edit", args=[theirs.pk])).status_code == 404
    assert owner_client.get(reverse("parties:statement", args=[theirs.pk])).status_code == 404
    assert owner_client.get(reverse("inventory:items:edit", args=[their_item.pk])).status_code == 404
    assert owner_client.get(reverse("inventory:stock_ledger", args=[their_item.pk])).status_code == 404
    assert owner_client.get(reverse("billing:detail", args=[their_invoice.pk])).status_code == 404
    assert owner_client.post(reverse("billing:finalize", args=[their_invoice.pk])).status_code == 404
    assert owner_client.post(reverse("parties:delete", args=[theirs.pk])).status_code == 404
    assert Party.all_objects.filter(pk=theirs.pk).exists()


def test_lists_only_show_own_rows(owner_client, business, other_business):
    make_party(business, "Visible Ltd")
    make_party(other_business, "Hidden Ltd")
    html = owner_client.get(reverse("parties:list")).content.decode()
    assert "Visible Ltd" in html and "Hidden Ltd" not in html


def test_tampered_session_cannot_switch_to_foreign_business(client, owner, business, other_business):
    client.force_login(owner)
    session = client.session
    session["active_business_id"] = other_business.pk  # owner has no membership there
    session.save()
    response = client.get(reverse("core:dashboard"))
    assert response.status_code == 200
    assert response.wsgi_request.business.pk == business.pk


def test_switch_endpoint_requires_membership(owner_client, other_business):
    response = owner_client.post(reverse("tenants:switch", args=[other_business.pk]))
    assert response.status_code == 404


def test_unauthenticated_users_are_sent_to_login(client):
    for name in ("core:dashboard", "billing:list", "parties:list", "reports:index"):
        response = client.get(reverse(name))
        assert response.status_code == 302 and "/accounts/login/" in response["Location"]


def test_viewer_cannot_create_but_can_read(client, business, owner, django_user_model):
    viewer = django_user_model.objects.create_user("viewer@example.com", PASSWORD)
    Membership.objects.create(user=viewer, business=business, role="viewer")
    client.force_login(viewer)
    session = client.session
    session["active_business_id"] = business.pk
    session.save()
    assert client.get(reverse("parties:list")).status_code == 200
    assert client.get(reverse("parties:create")).status_code == 403
    assert client.post(reverse("billing:create"), {}).status_code == 403
    assert client.get(reverse("tenants:settings")).status_code == 403


def test_disabled_member_loses_access(client, business, django_user_model):
    user = django_user_model.objects.create_user("gone@example.com", PASSWORD)
    Membership.objects.create(user=user, business=business, role="admin", is_active=False)
    client.force_login(user)
    response = client.get(reverse("core:dashboard"))
    assert response.status_code == 302  # no active business -> business picker


def test_journal_and_documents_never_cross_tenants(business, other_business, owner, other_owner):
    item, party = make_item(business, "X"), make_party(business, "P")
    inv = save_draft(business=business, user=owner, party=party, date=TODAY, lines=[line(item)])
    finalize_invoice(business=business, invoice_id=inv.pk, user=owner)
    with business_context(other_business):
        assert Invoice.objects.count() == 0
        assert JournalEntry.objects.count() == 0
        assert Item.objects.count() == 0

import pytest
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.billing.models import Invoice
from apps.tenants.models import Membership
from tests.factories import make_item, make_party

pytestmark = pytest.mark.django_db


def endpoint(business, suffix="invoices/"):
    return f"/api/v1/businesses/{business.pk}/{suffix}"


@pytest.fixture
def rest(owner):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Token " + Token.objects.create(user=owner).key)
    return client


def payload(business):
    party = make_party(business, "Retail customer", state="27")
    return {"date": "2026-12-01", "customer_id": party.pk, "notes": "Counter sale",
            "lines": [{"description": "Binding", "quantity": "2", "rate": "100", "tax_rate": "18"}]}


def test_draft_lifecycle(rest, business):
    result = rest.post(endpoint(business), payload(business), format="json")
    assert result.status_code == 201, result.data
    assert result.data["grand_total"] == "236.00" and result.data["cgst"] == "18.00"
    url = endpoint(business, f'invoices/{result.data["id"]}/')
    result = rest.patch(url, {"notes": "Deliver Friday"}, format="json")
    assert result.status_code == 200 and result.data["lines"][0]["quantity"] == "2.000"
    assert rest.get(url).data["notes"] == "Deliver Friday"
    replacement = {"customer_id": result.data["customer_id"], "date": "2026-12-02",
                   "lines": [{"description": "Delivery", "quantity": 1, "rate": 50}]}
    assert rest.put(url, replacement, format="json").data["grand_total"] == "50.00"
    assert rest.delete(url).status_code == 204
    assert rest.get(url).status_code == 404


def test_post_stock_and_reversal(rest, business, owner):
    data = payload(business)
    item = make_item(business, "Pen", stock="10", sell="50", buy="20", gst="18", user=owner)
    data["lines"] = [{"item_id": item.pk, "quantity": "2"}]
    draft = rest.post(endpoint(business), data, format="json")
    assert draft.status_code == 201, draft.data
    url = endpoint(business, f'invoices/{draft.data["id"]}/')
    posted = rest.post(url + "post/", {}, format="json")
    assert posted.status_code == 200 and posted.data["grand_total"] == "118.00"
    item.refresh_from_db()
    assert item.current_stock == 8 and posted.data["number"]
    assert rest.post(url + "post/", {}, format="json").status_code == 409
    assert rest.patch(url, {"notes": "oops"}, format="json").status_code == 409
    assert rest.delete(url).status_code == 409
    assert rest.post(url + "void/", {"reason": "Duplicate sale"}, format="json").data["status"] == "void"
    item.refresh_from_db()
    assert item.current_stock == 10
    assert AuditLog.objects.filter(business=business, object_id=str(draft.data["id"]), action="finalize").count() == 1


def test_business_scoping_and_validation(rest, business, other_business, owner):
    assert rest.get("/api/v1/").data["businesses"][0]["id"] == business.pk
    assert APIClient().get("/api/v1/").status_code == 401
    assert rest.get(endpoint(other_business)).status_code == 404
    foreign = payload(other_business)
    assert rest.post(endpoint(business), foreign, format="json").status_code == 400
    data = payload(business)
    item = make_item(other_business, "Foreign pen")
    data["lines"][0]["item_id"] = item.pk
    assert rest.post(endpoint(business), data, format="json").status_code == 400
    del data["lines"][0]["item_id"]
    data["grand_total"] = "1.00"
    assert rest.post(endpoint(business), data, format="json").status_code == 400
    assert not Invoice.all_objects.filter(business=business).exists()
    Membership.objects.filter(business=business,user=owner).update(role="viewer")
    assert rest.get(endpoint(business,"customers/?search=Retail")).data["count"] == 1
    assert rest.get(endpoint(business,"items/")).data["count"] == 0
    assert rest.post(endpoint(business), data, format="json").status_code == 403


def test_session_csrf(owner, business):
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(owner)
    assert client.get(endpoint(business)).status_code == 200
    assert client.post(endpoint(business), payload(business), format="json").status_code == 403

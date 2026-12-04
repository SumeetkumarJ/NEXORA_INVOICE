import pytest
from django.contrib.auth import get_user_model

from apps.core.tenancy import business_context
from apps.tenants.services import create_business
from tests.factories import PASSWORD


@pytest.fixture
def owner(db):
    return get_user_model().objects.create_user("owner@example.com", PASSWORD, first_name="Olive", last_name="Owner")


@pytest.fixture
def business(owner):
    return create_business(owner=owner, name="Acme Traders", state="27", gstin="")


@pytest.fixture
def ctx(business):
    """Run the test body with ``business`` as the active tenant (what middleware does per request)."""
    with business_context(business):
        yield business


@pytest.fixture
def other_owner(db):
    return get_user_model().objects.create_user("other@example.com", PASSWORD)


@pytest.fixture
def other_business(other_owner):
    return create_business(owner=other_owner, name="Zeta Stores", state="29")


@pytest.fixture
def owner_client(client, owner, business):
    client.force_login(owner)
    session = client.session
    session["active_business_id"] = business.pk
    session.save()
    return client

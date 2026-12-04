"""Resolve the active business for each request and expose it via contextvars."""
from __future__ import annotations

from .tenancy import reset_current_business, set_current_business

SESSION_KEY = "active_business_id"


class ActiveBusinessMiddleware:
    """Sets ``request.business`` / ``request.membership`` and the tenancy context.

    The business is only honoured if the logged-in user has an *active*
    Membership for it. A tampered session value therefore cannot leak data.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.business = None
        request.membership = None
        token = None
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            from apps.tenants.models import Membership

            memberships = Membership.objects.filter(user=user, is_active=True, business__is_active=True)
            membership = None
            business_id = request.session.get(SESSION_KEY)
            if business_id:
                membership = memberships.filter(business_id=business_id).select_related("business").first()
            if membership is None:
                membership = memberships.select_related("business").order_by("created_at").first()
                if membership is not None:
                    request.session[SESSION_KEY] = membership.business_id
                else:
                    request.session.pop(SESSION_KEY, None)
            if membership is not None:
                request.membership = membership
                request.business = membership.business
                token = set_current_business(membership.business)
        try:
            return self.get_response(request)
        finally:
            if token is not None:
                reset_current_business(token)

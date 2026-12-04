from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from apps.core.views import health

handler403 = "apps.core.error_views.permission_denied"

urlpatterns = [
    path("api/v1/", include("apps.api.urls")),
    path("workspace/", include("apps.workspace.urls")),
    path("api/health/", health),
    path("admin/", admin.site.urls),
    path("accounts/", include("apps.accounts.urls")),
    path("business/", include("apps.tenants.urls")),
    path("parties/", include("apps.parties.urls")),
    path("inventory/", include("apps.inventory.urls")),
    path("sales/", include("apps.billing.urls")),
    path("purchases/", include("apps.purchases.urls")),
    path("payments/", include("apps.payments.urls")),
    path("expenses/", include("apps.expenses.urls")),
    path("accounting/", include("apps.ledger.urls")),
    path("reports/", include("apps.reports.urls")),
    path("", include("apps.core.urls")),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

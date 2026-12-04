from django.urls import include, path

from . import views

app_name = "inventory"


def crud_patterns(prefix, bundle, ns):
    return path(
        f"{prefix}/",
        include(
            (
                [
                    path("", bundle["list"], name="list"),
                    path("new/", bundle["create"], name="create"),
                    path("<int:pk>/edit/", bundle["edit"], name="edit"),
                    path("<int:pk>/delete/", bundle["delete"], name="delete"),
                ],
                f"inv_{ns}",
            ),
            namespace=ns,
        ),
    )


urlpatterns = [
    crud_patterns("items", views.item_views, "items"),
    crud_patterns("units", views.unit_views, "units"),
    crud_patterns("categories", views.category_views, "categories"),
    crud_patterns("warehouses", views.warehouse_views, "warehouses"),
    path("items/search/", views.item_search, name="item_search"),
    path("items/<int:pk>/ledger/", views.stock_ledger, name="stock_ledger"),
    path("low-stock/", views.low_stock, name="low_stock"),
    path("adjustments/", views.adjustments, name="adjustments"),
    path("adjustments/new/", views.adjustment_create, name="adjustment_create"),
    path("transfers/new/", views.transfer_create, name="transfer_create"),
]

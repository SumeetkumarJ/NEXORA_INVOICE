from django.urls import include, path

from . import views

app_name = "workspace"
branch_urls = [
    path("", views.branches["list"], name="list"),
    path("new/", views.branches["create"], name="create"),
    path("<int:pk>/edit/", views.branches["edit"], name="edit"),
    path("<int:pk>/delete/", views.branches["delete"], name="delete"),
]
urlpatterns = [
    path("stock-movements/", views.movements, name="movements"),
    path("branches/", include((branch_urls, "branches"))),
    path("documents/", views.documents, name="documents"),
    path("documents/<uuid:pk>/download/", views.download, name="download"),
    path("activity/", views.activity, name="activity"),
    path("profile/", views.profile, name="profile"),
]

from django.urls import path

from . import views

app_name = "parties"

urlpatterns = [
    path("", views.views["list"], name="list"),
    path("new/", views.views["create"], name="create"),
    path("<int:pk>/edit/", views.views["edit"], name="edit"),
    path("<int:pk>/delete/", views.views["delete"], name="delete"),
    path("<int:pk>/statement/", views.statement, name="statement"),
]

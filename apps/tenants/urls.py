from django.urls import path

from . import views

app_name = "tenants"

urlpatterns = [
    path("select/", views.select_business, name="select"),
    path("new/", views.new_business, name="new"),
    path("switch/<int:pk>/", views.switch_business, name="switch"),
    path("settings/", views.business_settings, name="settings"),
    path("team/", views.team, name="team"),
    path("team/<int:pk>/update/", views.member_update, name="member_update"),
]

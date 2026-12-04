from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.exceptions import NexoraError
from apps.core.middleware import SESSION_KEY
from apps.core.permissions import ROLE_CHOICES, require_perm

from .forms import AddMemberForm, BusinessForm, NewBusinessForm
from .models import Business, Membership
from .services import add_member, change_member_role, create_business


@login_required
def select_business(request):
    memberships = request.user.memberships.filter(is_active=True, business__is_active=True).select_related("business")
    return render(request, "tenants/select.html", {"memberships": memberships})


@login_required
@require_POST
def switch_business(request, pk):
    membership = get_object_or_404(Membership, user=request.user, business_id=pk, is_active=True, business__is_active=True)
    request.session[SESSION_KEY] = membership.business_id
    messages.success(request, f"Switched to {membership.business.name}.")
    return redirect("core:dashboard")


@login_required
@require_http_methods(["GET", "POST"])
def new_business(request):
    form = NewBusinessForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            business = create_business(owner=request.user, **form.cleaned_data)
        except NexoraError as exc:
            form.add_error(None, str(exc))
        else:
            request.session[SESSION_KEY] = business.pk
            messages.success(request, f"'{business.name}' created.")
            return redirect("core:dashboard")
    return render(request, "tenants/new.html", {"form": form})


@require_perm("business.manage")
@require_http_methods(["GET", "POST"])
def business_settings(request):
    business = get_object_or_404(Business, pk=request.business.pk)
    form = BusinessForm(request.POST or None, request.FILES or None, instance=business)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Business settings saved.")
        return redirect("tenants:settings")
    prefix_fields = [form[name] for name in form.fields if name.startswith("prefix_")]
    return render(request, "tenants/settings.html", {"form": form, "prefix_fields": prefix_fields})


@require_perm("team.manage")
@require_http_methods(["GET", "POST"])
def team(request):
    business = request.business
    form = AddMemberForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            add_member(business=business, email=form.cleaned_data["email"], role=form.cleaned_data["role"])
        except NexoraError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Team member added.")
            return redirect("tenants:team")
    members = Membership.objects.filter(business=business).select_related("user").order_by("created_at")
    return render(request, "tenants/team.html", {"members": members, "form": form, "roles": ROLE_CHOICES})


@require_POST
@require_perm("team.manage")
def member_update(request, pk):
    membership = get_object_or_404(Membership, pk=pk, business=request.business)
    role = request.POST.get("role", membership.role)
    if role not in dict(ROLE_CHOICES):
        messages.error(request, "Unknown role.")
        return redirect("tenants:team")
    if (role == "owner" or membership.role == "owner") and request.membership.role != "owner":
        messages.error(request, "Only an owner can change owner roles.")
        return redirect("tenants:team")
    active = request.POST.get("active", "1") == "1"
    try:
        change_member_role(business=request.business, membership=membership, role=role, active=active)
    except NexoraError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Team member updated.")
    return redirect("tenants:team")

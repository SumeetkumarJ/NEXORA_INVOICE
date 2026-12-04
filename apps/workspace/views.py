from pathlib import Path

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.core.paginator import Paginator
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.audit.models import AuditLog
from apps.core.crud import Column, CrudConfig, build_crud
from apps.core.forms import TenantModelForm, style_widget
from apps.core.permissions import require_perm
from apps.documents.models import Document
from apps.inventory.models import StockLedger
from apps.tenants.models import Branch


class BranchForm(TenantModelForm):
    class Meta:
        model = Branch
        fields = ["name", "code", "address_line1", "city", "state", "pincode", "phone", "email", "is_main", "is_active"]


branches = build_crud(CrudConfig(
    model=Branch, form_class=BranchForm, title="Branch", plural_title="Branches",
    url_ns="workspace:branches", view_perm="business.manage", manage_perm="business.manage",
    columns=[Column("Name", "name"), Column("Code", "code"), Column("City", "city"),
             Column("Main", "is_main", "bool"), Column("Active", "is_active", "bool")],
    search_fields=["name", "code", "city"],
))


class DocumentForm(TenantModelForm):
    class Meta:
        model = Document
        fields = ["title", "file"]

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file.size > 10 * 1024 * 1024:
            raise forms.ValidationError("Choose a file of 10 MB or less.")
        return file


@require_perm("business.manage")
@require_http_methods(["GET", "POST"])
def documents(request):
    form = DocumentForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        document = form.save(commit=False)
        document.business = request.business
        document.uploaded_by = request.user
        document.save()
        messages.success(request, "Document uploaded.")
        return redirect("workspace:documents")
    records = Document.objects.filter(business=request.business)
    page = Paginator(records, 25).get_page(request.GET.get("page"))
    return render(request, "workspace/documents.html", {"form": form, "page": page})


@require_perm("business.manage")
def download(request, pk):
    document = get_object_or_404(Document, pk=pk, business=request.business)
    response = FileResponse(document.file.open("rb"), as_attachment=True,
                            filename=Path(document.file.name).name, content_type="application/octet-stream")
    response["Cache-Control"] = "private, no-store"
    return response


@require_perm("business.manage")
def activity(request):
    records = AuditLog.objects.filter(business=request.business).select_related("user")
    page = Paginator(records, 30).get_page(request.GET.get("page"))
    return render(request, "workspace/activity.html", {"page": page})


class ProfileForm(forms.ModelForm):
    class Meta:
        model = get_user_model()
        fields = ["first_name", "last_name", "phone"]


@require_perm("dashboard.view")
@require_http_methods(["GET", "POST"])
def profile(request):
    changing_password = request.POST.get("action") == "password"
    form = ProfileForm(request.POST if request.method == "POST" and not changing_password else None,
                       instance=request.user)
    password = PasswordChangeForm(request.user, request.POST if changing_password else None)
    selected = password if changing_password else form
    if request.method == "POST" and selected.is_valid():
        user = selected.save()
        if changing_password:
            update_session_auth_hash(request, user)
        messages.success(request, "Password changed." if changing_password else "Profile updated.")
        return redirect("workspace:profile")
    for field in [*form.fields.values(), *password.fields.values()]:
        style_widget(field)
    return render(request, "workspace/profile.html", {"form": form, "password": password})


@require_perm("items.view")
def movements(request):
    records = StockLedger.all_objects.filter(business=request.business).select_related("item", "warehouse")
    page = Paginator(records.order_by("-date", "-pk"), 50).get_page(request.GET.get("page"))
    return render(request, "workspace/movements.html", {"page": page})

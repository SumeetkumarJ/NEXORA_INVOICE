"""Small generic CRUD factory for tenant-owned master data (parties, items, ...).

Every generated view is permission-checked and queries through
``request.business`` explicitly, in addition to the fail-closed tenant manager.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from .exceptions import NexoraError
from .permissions import require_perm
from .utils import htmx_target


@dataclass
class Column:
    label: str
    accessor: str
    kind: str = "text"  # text | money | qty | bool | badge | link
    align: str = "left"


@dataclass
class CrudConfig:
    model: type
    form_class: type
    title: str
    plural_title: str
    url_ns: str
    view_perm: str
    manage_perm: str
    columns: list[Column]
    search_fields: list[str] = field(default_factory=list)
    filters: dict[str, str] = field(default_factory=dict)  # GET param -> queryset lookup
    select_related: tuple[str, ...] = ()
    ordering: tuple[str, ...] = ()
    after_save: Callable | None = None  # (obj, form, request, created) -> None, runs in the save transaction
    form_template: str = "crud/form.html"
    list_template: str = "crud/list.html"
    can_delete: bool = True
    extra_list_context: Callable | None = None
    page_size: int = 25


def _queryset(config: CrudConfig, request):
    qs = config.model.all_objects.filter(business=request.business)
    if config.select_related:
        qs = qs.select_related(*config.select_related)
    if config.ordering:
        qs = qs.order_by(*config.ordering)
    return qs


def build_crud(config: CrudConfig):
    @require_perm(config.view_perm)
    def list_view(request):
        qs = _queryset(config, request)
        query = request.GET.get("q", "").strip()
        if query and config.search_fields:
            cond = Q()
            for f in config.search_fields:
                cond |= Q(**{f"{f}__icontains": query})
            qs = qs.filter(cond)
        active_filters = {}
        for param, lookup in config.filters.items():
            value = request.GET.get(param, "")
            if value != "":
                active_filters[param] = value
                if value in {"true", "false"}:
                    value = value == "true"
                qs = qs.filter(**{lookup: value})
        page = Paginator(qs, config.page_size).get_page(request.GET.get("page"))
        context = {
            "config": config,
            "page": page,
            "query": query,
            "active_filters": active_filters,
            "columns": config.columns,
        }
        if config.extra_list_context:
            context.update(config.extra_list_context(request, page))
        template = "crud/_table.html" if htmx_target(request) == "crud-table" else config.list_template
        return render(request, template, context)

    @require_perm(config.manage_perm)
    @require_http_methods(["GET", "POST"])
    def create_view(request):
        form = config.form_class(request.POST or None, request.FILES or None, business=request.business)
        if request.method == "POST" and form.is_valid():
            try:
                with transaction.atomic():
                    obj = form.save(commit=False)
                    obj.business = request.business
                    obj.created_by = request.user
                    obj.save()
                    form.save_m2m()
                    if config.after_save:
                        config.after_save(obj, form, request, True)
            except IntegrityError:
                form.add_error(None, "A record with the same unique value already exists.")
            except NexoraError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, f"{config.title} created.")
                return redirect(f"{config.url_ns}:list")
        return render(request, config.form_template, {"config": config, "form": form, "object": None})

    @require_perm(config.manage_perm)
    @require_http_methods(["GET", "POST"])
    def edit_view(request, pk):
        obj = get_object_or_404(_queryset(config, request), pk=pk)
        form = config.form_class(request.POST or None, request.FILES or None, instance=obj, business=request.business)
        if request.method == "POST" and form.is_valid():
            try:
                with transaction.atomic():
                    obj = form.save()
                    if config.after_save:
                        config.after_save(obj, form, request, False)
            except IntegrityError:
                form.add_error(None, "A record with the same unique value already exists.")
            except NexoraError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, f"{config.title} updated.")
                return redirect(f"{config.url_ns}:list")
        return render(request, config.form_template, {"config": config, "form": form, "object": obj})

    @require_perm(config.manage_perm)
    @require_POST
    def delete_view(request, pk):
        if not config.can_delete:
            raise Http404
        obj = get_object_or_404(_queryset(config, request), pk=pk)
        try:
            with transaction.atomic():
                obj.delete()
        except ProtectedError:
            messages.error(
                request,
                f"This {config.title.lower()} is used in transactions and cannot be deleted. Mark it inactive instead.",
            )
        else:
            messages.success(request, f"{config.title} deleted.")
        return redirect(f"{config.url_ns}:list")

    return {"list": list_view, "create": create_view, "edit": edit_view, "delete": delete_view}

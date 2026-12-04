from decimal import DecimalException

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import filters, mixins, serializers, status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.reverse import reverse

from apps.billing.models import INVOICE, Invoice
from apps.billing.services import delete_draft, finalize_invoice, save_draft, void_document
from apps.core.exceptions import InvalidStateTransition, NexoraError, ValidationFailed
from apps.core.permissions import role_allows
from apps.core.tenancy import reset_current_business, set_current_business
from apps.inventory.models import Item
from apps.parties.models import Party
from apps.tenants.models import Membership

from .serializers import CustomerSerializer, DraftInput, InvoiceDetail, InvoiceSummary, ItemSerializer, LineInput


@api_view(["GET"])
def index(request):
    memberships = Membership.objects.filter(user=request.user, is_active=True, business__is_active=True).select_related("business")
    return Response({"businesses": [
        {"id": m.business_id, "name": m.business.name, "role": m.role, **{
            resource: reverse(f"api:{resource}-list", kwargs={"business_id": m.business_id}, request=request)
            for resource, perm in (("invoices", "sales.view"), ("customers", "parties.view"), ("items", "items.view"))
            if role_allows(m.role, perm)
        }} for m in memberships.order_by("business__name")
    ]})


class BusinessResource(viewsets.GenericViewSet):
    filter_backends = [filters.SearchFilter]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        member = get_object_or_404(Membership.objects.select_related("business"), user=request.user,
            business_id=kwargs["business_id"], is_active=True, business__is_active=True)
        perm = self.read_perm if request.method in ("GET", "HEAD", "OPTIONS") else self.write_perm
        if not role_allows(member.role, perm):
            raise PermissionDenied("Your business role does not allow this action.")
        self.business = member.business
        self.context_token = set_current_business(self.business)

    def dispatch(self, *args, **kwargs):
        try:
            return super().dispatch(*args, **kwargs)
        finally:
            if hasattr(self, "context_token"):
                reset_current_business(self.context_token)

    def handle_exception(self, exc):
        if isinstance(exc, Invoice.DoesNotExist):
            return Response({"detail": "Invoice no longer exists."}, status=404)
        if isinstance(exc, (ValidationFailed, DecimalException)):
            return Response({"detail": str(exc) if isinstance(exc, ValidationFailed) else "Amount exceeds supported precision."}, status=400)
        if isinstance(exc, NexoraError):
            return Response({"detail": str(exc)}, status=409)
        return super().handle_exception(exc)


class Customers(mixins.ListModelMixin, mixins.RetrieveModelMixin, BusinessResource):
    read_perm = "parties.view"
    write_perm = "parties.manage"
    serializer_class = CustomerSerializer
    search_fields = ["name", "phone", "gstin"]

    def get_queryset(self):
        return Party.all_objects.filter(business=self.business).exclude(party_type="supplier").order_by("name", "pk")


class Items(mixins.ListModelMixin, mixins.RetrieveModelMixin, BusinessResource):
    read_perm = "items.view"
    write_perm = "items.manage"
    serializer_class = ItemSerializer
    search_fields = ["name", "sku", "barcode"]

    def get_queryset(self):
        return Item.all_objects.filter(business=self.business).order_by("name", "pk")


class Invoices(mixins.ListModelMixin, mixins.RetrieveModelMixin, BusinessResource):
    read_perm = "sales.view"
    write_perm = "sales.manage"
    search_fields = ["number", "party__name"]

    def get_serializer_class(self):
        return InvoiceSummary if self.action == "list" else InvoiceDetail

    def get_queryset(self):
        qs = Invoice.all_objects.filter(business=self.business, doc_type=INVOICE).select_related("party")
        if self.action == "list":
            state = self.request.query_params.get("status")
            if state:
                if state not in {"draft", "posted", "void"}:
                    raise serializers.ValidationError({"status": "Choose draft, posted or void."})
                qs = qs.filter(status=state)
        return qs.order_by("-date", "-pk")

    def save(self, data, invoice=None):
        draft = DraftInput(data=data, context={"business": self.business})
        draft.is_valid(raise_exception=True)
        saved = save_draft(business=self.business, user=self.request.user, invoice=invoice, **draft.validated_data)
        return InvoiceDetail(saved).data

    def create(self, request, **kwargs):
        return Response(self.save(request.data), status=status.HTTP_201_CREATED)

    @transaction.atomic
    def update(self, request, pk=None, **kwargs):
        invoice = get_object_or_404(self.get_queryset().select_for_update(of=("self",)), pk=pk)
        if not invoice.is_editable:
            raise InvalidStateTransition("Only draft invoices can be edited.")
        data = request.data
        if request.method == "PATCH":
            if not isinstance(data, dict):
                raise serializers.ValidationError("Send a JSON object containing the fields to change.")
            previous = InvoiceDetail(invoice).data
            kept = {k: previous[k] for k in DraftInput().fields if k in previous}
            kept["lines"] = [{k: line[k] for k in LineInput().fields} for line in previous["lines"]]
            data = {**kept, **data}
        return Response(self.save(data, invoice))

    partial_update = update

    def destroy(self, request, **kwargs):
        invoice = self.get_object()
        delete_draft(business=self.business, invoice_id=invoice.pk, user=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"], url_path="post")
    def post_invoice(self, request, **kwargs):
        invoice = self.get_object()
        if request.data:
            raise serializers.ValidationError("Posting uses the saved draft. Send an empty object.")
        posted = finalize_invoice(business=self.business, invoice_id=invoice.pk, user=request.user)
        return Response(InvoiceDetail(posted).data)

    @action(detail=True, methods=["post"])
    def void(self, request, **kwargs):
        invoice = self.get_object()
        class Reason(serializers.Serializer):
            reason = serializers.CharField(max_length=255)
        body = Reason(data=request.data)
        body.is_valid(raise_exception=True)
        voided = void_document(business=self.business, invoice_id=invoice.pk, user=request.user, **body.validated_data)
        return Response(InvoiceDetail(voided).data)

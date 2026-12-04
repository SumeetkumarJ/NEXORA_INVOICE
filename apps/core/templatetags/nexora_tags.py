import json
from decimal import Decimal

from django import template

from apps.core.money import ZERO, money, to_decimal
from apps.core.permissions import has_perm

register = template.Library()


@register.filter
def inr(value):
    """Format with Indian digit grouping: 1234567.5 -> 12,34,567.50 (blank stays blank)."""
    if value is None or value == "":
        return ""
    try:
        amount = money(to_decimal(value))
    except (TypeError, ValueError):
        return value
    sign = "-" if amount < 0 else ""
    amount = abs(amount)
    whole, _, frac = f"{amount:.2f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return f"{sign}{whole}.{frac}"


@register.filter
def qty_fmt(value):
    d = to_decimal(value)
    text = f"{d:.3f}".rstrip("0").rstrip(".")
    return text or "0"


@register.filter
def can(perm, request):
    """``{% if 'sales.manage'|can:request %}``"""
    return has_perm(request, perm)


@register.filter
def get_item(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def attr(obj, name):
    value = obj
    for part in str(name).split("."):
        value = getattr(value, part, "")
        if callable(value):
            value = value()
    return value


@register.filter
def abs_val(value):
    d = to_decimal(value)
    return abs(d)


@register.filter
def dr_cr(value):
    d = to_decimal(value)
    if d == ZERO:
        return "0.00"
    return f"{inr(abs(d))} {'Dr' if d > 0 else 'Cr'}"


@register.simple_tag
def zero():
    return Decimal("0")


@register.filter
def to_json(value):
    """Serialise for a data-* attribute (Django autoescapes the quotes)."""
    return json.dumps(value, default=str)


@register.simple_tag(takes_context=True)
def qs_without(context, *names):
    """Current query string minus some keys (for pagination links)."""
    request = context["request"]
    params = request.GET.copy()
    for name in names:
        params.pop(name, None)
    encoded = params.urlencode()
    return f"&{encoded}" if encoded else ""

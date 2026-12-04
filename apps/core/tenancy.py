"""Request-scoped "current business" context.

Uses ``contextvars`` so it is safe under threads and async. The middleware sets
it for every web request; services, Celery tasks and management commands set it
explicitly with :func:`business_context`.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

_current_business: ContextVar = ContextVar("nexora_current_business", default=None)


def get_current_business():
    return _current_business.get()


def get_current_business_id():
    business = _current_business.get()
    return business.pk if business is not None else None


def set_current_business(business):
    """Set the business; returns a token for :func:`reset_current_business`."""
    return _current_business.set(business)


def reset_current_business(token) -> None:
    _current_business.reset(token)


@contextmanager
def business_context(business):
    token = _current_business.set(business)
    try:
        yield business
    finally:
        _current_business.reset(token)

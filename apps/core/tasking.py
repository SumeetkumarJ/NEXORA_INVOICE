"""``shared_task`` that degrades to a synchronous call when Celery is not installed."""
from __future__ import annotations

try:
    from celery import shared_task
except ImportError:  # pragma: no cover - exercised only without celery

    def shared_task(*dargs, **dkwargs):
        def decorator(func):
            func.delay = lambda *a, **kw: func(*a, **kw)
            func.apply_async = lambda args=(), kwargs=None, **_: func(*args, **(kwargs or {}))
            return func

        if len(dargs) == 1 and callable(dargs[0]) and not dkwargs:
            return decorator(dargs[0])
        return decorator

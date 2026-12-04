"""Subscription plan limits. ``None`` means unlimited."""
from apps.core.exceptions import PlanLimitExceeded

PLAN_LIMITS = {
    "free": {"max_users": 2, "max_documents_per_month": 50, "max_businesses": 1},
    "starter": {"max_users": 5, "max_documents_per_month": 1000, "max_businesses": 3},
    "pro": {"max_users": None, "max_documents_per_month": None, "max_businesses": None},
}


def limit(plan: str, key: str):
    return PLAN_LIMITS.get(plan, PLAN_LIMITS["free"])[key]


def check_limit(plan: str, key: str, current_count: int, label: str) -> None:
    """Raise PlanLimitExceeded if adding one more would exceed the plan's limit."""
    cap = limit(plan, key)
    if cap is not None and current_count >= cap:
        raise PlanLimitExceeded(
            f"Your '{plan}' plan allows {cap} {label}. Upgrade your plan to add more."
        )

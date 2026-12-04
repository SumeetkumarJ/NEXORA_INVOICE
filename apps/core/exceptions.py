"""Typed domain exceptions. Views translate these into friendly messages."""


class NexoraError(Exception):
    """Base class for expected, user-facing business-rule failures."""


class InsufficientStock(NexoraError):
    def __init__(self, item, available, requested):
        self.item = item
        self.available = available
        self.requested = requested
        super().__init__(
            f"Insufficient stock for '{item}': available {available}, requested {requested}."
        )


class PeriodLocked(NexoraError):
    def __init__(self, lock_date):
        self.lock_date = lock_date
        super().__init__(f"Books are locked up to {lock_date}. No changes allowed on or before this date.")


class UnbalancedEntry(NexoraError):
    def __init__(self, debit, credit):
        self.debit = debit
        self.credit = credit
        super().__init__(f"Journal entry is unbalanced: debit {debit} != credit {credit}.")


class InvalidStateTransition(NexoraError):
    pass


class PlanLimitExceeded(NexoraError):
    pass


class ImmutableRecord(NexoraError):
    pass


class ValidationFailed(NexoraError):
    pass


class TotalsMismatch(NexoraError):
    pass

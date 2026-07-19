"""Errors shared across application boundaries."""


class LeonDXError(RuntimeError):
    """Base error safe to display without response bodies or secrets."""


class StateStoreError(LeonDXError):
    """Raised for state database failures."""


class SyncError(LeonDXError):
    """Raised when synchronization cannot safely continue."""


class DeletionSafetyError(SyncError):
    """Raised when a deletion request exceeds an explicit safety boundary."""

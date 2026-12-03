"""Octave adapter exception hierarchy.

Wire-layer exceptions (the ``openai`` SDK and below) must never escape an
adapter; they are translated to these types at the adapter boundary.
"""

from collections.abc import Iterable

__all__ = [
    "AdapterAuthError",
    "AdapterConnectionError",
    "AdapterError",
    "AdapterLoadError",
    "AdapterRateLimitError",
    "AdapterRegistrationError",
    "AdapterResponseError",
    "ModelNotFoundError",
    "ModelTagConfigMissing",
    "ModelTagInUse",
    "ModelTagInvalidName",
    "ModelTagNameTaken",
    "ModelTagUndefined",
    "UnknownAdapterError",
]


class AdapterError(Exception):
    """Base class for every inference adapter failure."""


class AdapterConnectionError(AdapterError):
    """The engine could not be reached (connection refused, DNS, timeout)."""


class AdapterAuthError(AdapterError):
    """The engine rejected our credentials."""


class AdapterRateLimitError(AdapterError):
    """The engine rate-limited us."""


class ModelNotFoundError(AdapterError):
    """The requested model does not exist on the engine."""


class AdapterResponseError(AdapterError):
    """The engine returned an unexpected HTTP status."""

    def __init__(self, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class AdapterLoadError(AdapterError):
    """An adapter could not be loaded (bad import string, not a subclass)."""


class AdapterRegistrationError(AdapterError):
    """An adapter name was registered twice (fail fast at import time)."""


class UnknownAdapterError(AdapterError):
    """No adapter matches the requested name."""

    def __init__(self, name: str, known: Iterable[str]) -> None:
        self.name = name
        self.known = sorted(known)
        listed = ", ".join(self.known) if self.known else "no adapters registered"
        super().__init__(f"Unknown adapter {name!r}. Known adapters: {listed}")


class ModelTagInvalidName(AdapterError):
    """A model tag name fails the ``^[a-z][a-z0-9_]{0,63}$`` pattern."""


class ModelTagNameTaken(AdapterError):
    """A model tag definition with this name already exists."""

    def __init__(self, name: str) -> None:
        super().__init__(f"model tag {name!r} is already defined")


class ModelTagUndefined(AdapterError):
    """Assignment references a tag that is not defined."""

    def __init__(self, message: str, *, tags: tuple[str, ...]) -> None:
        super().__init__(message)
        self.tags = tags


class ModelTagInUse(AdapterError):
    """Delete blocked: the tag is assigned on models."""

    def __init__(self, message: str, *, model_ids: tuple[str, ...]) -> None:
        super().__init__(message)
        self.model_ids = model_ids


class ModelTagConfigMissing(AdapterError):
    """Assignment requires a saved inference config (the owner row).

    Auto-creating the singleton would flip ``GET /settings/inference``'s
    source from ``"env"`` to ``"db"`` — a tag write must never masquerade
    as a config save (spec #14 §2)."""
